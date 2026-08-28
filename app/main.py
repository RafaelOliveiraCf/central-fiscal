from contextlib import asynccontextmanager
import asyncio
import logging
import re

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import Response
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.config import CLOUD_ORIGIN, RUNTIME_MODE, SECRET_KEY, SESSION_MAX_AGE
from app.database import SessionLocal, init_db
from app.middleware.auth import RequireAuthMiddleware
from app.middleware.usuario_context import UsuarioContextMiddleware
from app.routers import auth, captura, dashboard, local_agent, pages, relatorios, sistema


logger = logging.getLogger(__name__)


def _startup_sync() -> None:
    init_db()
    if RUNTIME_MODE in ("full", "agent"):
        from app.services.captura.engine import engine

        db = SessionLocal()
        try:
            engine.finalizar_jobs_orfaos(db)
        finally:
            db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    if RUNTIME_MODE == "cloud":

        async def _init_background() -> None:
            try:
                await asyncio.to_thread(_startup_sync)
                logger.info("init_db concluído (cloud)")
            except Exception:
                logger.exception("init_db falhou (cloud)")

        asyncio.create_task(_init_background())
    else:
        await asyncio.to_thread(_startup_sync)
    yield


app = FastAPI(
    title="Central Fiscal",
    description="Sistema de captura de notas e relatório de retenções",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/health")
async def health_check():
    """Health check para Render — sem autenticação e sem dependência de init_db."""
    return {"ok": True, "mode": RUNTIME_MODE}


class LnaPermissionsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        if RUNTIME_MODE == "cloud":
            response.headers["Permissions-Policy"] = "local-network=*, loopback-network=*"
        return response


class AgentCorsMiddleware(BaseHTTPMiddleware):
    """CORS + Private Network Access para o site na nuvem falar com o conector local."""

    _ORIGIN_RE = re.compile(r"^https://[a-z0-9-]+\.onrender\.com$", re.IGNORECASE)

    def _origem_permitida(self, origin: str) -> bool:
        if not origin:
            return False
        if origin.rstrip("/") == CLOUD_ORIGIN.rstrip("/"):
            return True
        return bool(self._ORIGIN_RE.match(origin))

    def _aplicar_cors(self, response: Response, origin: str) -> None:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
        response.headers["Access-Control-Allow-Private-Network"] = "true"

    async def dispatch(self, request: Request, call_next):
        origin = request.headers.get("origin", "")

        if request.method == "OPTIONS":
            if not self._origem_permitida(origin):
                return Response(status_code=403)
            requested = request.headers.get("access-control-request-headers", "")
            allow_headers = requested or "Content-Type, X-Usuario-Id, x-usuario-id"
            response = Response(status_code=204)
            self._aplicar_cors(response, origin)
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = allow_headers
            response.headers["Access-Control-Max-Age"] = "86400"
            return response

        response = await call_next(request)

        if self._origem_permitida(origin):
            self._aplicar_cors(response, origin)

        return response


if RUNTIME_MODE == "cloud":
    app.add_middleware(LnaPermissionsMiddleware)
    app.add_middleware(RequireAuthMiddleware)
    app.add_middleware(UsuarioContextMiddleware)
    app.add_middleware(
        SessionMiddleware,
        secret_key=SECRET_KEY,
        session_cookie="cf_session",
        max_age=SESSION_MAX_AGE,
        same_site="lax",
        https_only=True,
    )
    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts="*")

if RUNTIME_MODE == "agent":
    app.add_middleware(UsuarioContextMiddleware)
    # Único middleware CORS no agente — inclui Private Network Access (Chrome LNA).
    app.add_middleware(AgentCorsMiddleware)

app.mount("/static", StaticFiles(directory="app/static"), name="static")

if RUNTIME_MODE == "cloud":
    app.include_router(auth.router)

if RUNTIME_MODE in ("full", "cloud"):
    app.include_router(pages.router)
    app.include_router(dashboard.router)

if RUNTIME_MODE in ("full", "agent"):
    app.include_router(local_agent.router)

if RUNTIME_MODE == "full":
    app.include_router(captura.router)
    app.include_router(relatorios.router)
    app.include_router(sistema.router)
