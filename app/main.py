from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.database import SessionLocal, init_db
from app.routers import captura, dashboard, pages, relatorios, sistema
from app.services.captura.engine import engine


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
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

app.mount("/static", StaticFiles(directory="app/static"), name="static")
app.include_router(pages.router)
app.include_router(captura.router)
app.include_router(dashboard.router)
app.include_router(relatorios.router)
app.include_router(sistema.router)
