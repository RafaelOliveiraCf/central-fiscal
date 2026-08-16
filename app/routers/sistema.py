"""Endpoints de diagnóstico e saúde do sistema."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.certificados.windows import (
    invalidar_cache_certificados,
    vincular_certificados_empresas,
)
from app.services.sistema.validacoes import obter_diagnostico

router = APIRouter(prefix="/api/sistema", tags=["sistema"])


@router.get("/diagnostico")
async def diagnostico_sistema(db: Session = Depends(get_db)):
    """Verifica ambiente, certificados, disco e pré-requisitos de captura."""
    return obter_diagnostico(db).para_dict()


@router.post("/diagnostico/atualizar")
async def atualizar_diagnostico(db: Session = Depends(get_db)):
    """Revarre certificados do Windows, atualiza vínculos e retorna diagnóstico."""
    invalidar_cache_certificados()
    vincular_certificados_empresas(db, force_refresh=True)
    return obter_diagnostico(db).para_dict()
