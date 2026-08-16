from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.dashboard.empresa_analytics import analisar_empresa

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/empresa/{empresa_id}")
async def api_dashboard_empresa(
    empresa_id: int,
    ano: int | None = Query(default=None, ge=2000, le=2100),
    db: Session = Depends(get_db),
):
    ano_ref = ano or datetime.now().year
    dados = analisar_empresa(db, empresa_id, ano_ref)
    if dados is None:
        raise HTTPException(status_code=404, detail="Empresa não encontrada.")
    return dados
