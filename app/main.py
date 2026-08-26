from contextlib import asynccontextmanager
import re

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if RUNTIME_MODE in ("full", "agent"):
        from app.services.captura.engine import engine

        db = SessionLocal()
        try:
            engine.finalizar_jobs_orfaos(db)
        finally:
            db.close()
    yield


app = FastAPI(
    title="Central Fiscal",
    description="Sistema de captura de notas e relatório de retenções",
    version="1.0.0",
    lifespan=lifespan,
)


class LnaPermissionsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        if RUNTIME_MODE == "cloud":
            response.headers["Permissions-Policy"] = "local-network=*, loopback-network=*"
        return response


class AgentCorsMiddleware(BaseHTTPMiddleware):
    """CORS + Private Network Access para o site na nuvem falar com o conector local."""

    _ORIGIN_RE = re.compile(r"^https://.*\.onrender\.com$")

    def _origem_permitida(self, origin: str) -> bool:
        if not origin:
            return False
        if origin == CLOUD_ORIGIN:
            return True
        return bool(self._ORIGIN_RE.match(origin))

    async def dispatch(self, request: Request, call_next):
        origin = request.headers.get("origin", "")

        if request.method == "OPTIONS" and self._origem_permitida(origin):
            requested = request.headers.get("access-control-request-headers", "")
            allow_headers = requested or "Content-Type, X-Usuario-Id, x-usuario-id"
            response = Response(status_code=204)
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = allow_headers
            response.headers["Access-Control-Max-Age"] = "86400"
            response.headers["Access-Control-Allow-Private-Network"] = "true"
            return response

        response = await call_next(request)

        if self._origem_permitida(origin):
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
            response.headers["Access-Control-Allow-Private-Network"] = "true"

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
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"https://.*\.onrender\.com",
        allow_origins=[
            CLOUD_ORIGIN,
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Por último = roda primeiro: OPTIONS com Private Network Access antes do CORSMiddleware.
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
