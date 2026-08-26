from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from app.config import CLOUD_ORIGIN, RUNTIME_MODE
from app.database import SessionLocal, init_db
from app.routers import captura, dashboard, local_agent, pages, relatorios, sistema
from app.services.captura.engine import engine


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if RUNTIME_MODE in ("full", "agent"):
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


if RUNTIME_MODE == "cloud":
    app.add_middleware(LnaPermissionsMiddleware)

if RUNTIME_MODE == "agent":
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"https://.*\.onrender\.com",
        allow_origins=[
            CLOUD_ORIGIN,
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.mount("/static", StaticFiles(directory="app/static"), name="static")

if RUNTIME_MODE in ("full", "cloud"):
    app.include_router(pages.router)
    app.include_router(dashboard.router)

if RUNTIME_MODE in ("full", "agent"):
    app.include_router(local_agent.router)

if RUNTIME_MODE == "full":
    app.include_router(captura.router)
    app.include_router(relatorios.router)
    app.include_router(sistema.router)
