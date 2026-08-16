from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.relatorios.retencoes import gerar_relatorio_retencoes_excel

router = APIRouter(prefix="/api/relatorios", tags=["relatorios"])


@router.get("/retencoes")
async def api_exportar_retencoes(
    empresa_id: int | None = Query(default=None),
    competencia: str | None = Query(default=None),
    ano: int | None = Query(default=None, ge=2000, le=2100),
    db: Session = Depends(get_db),
):
    ano_ref = ano
    if not competencia and ano_ref is None:
        ano_ref = datetime.now().year

    try:
        conteudo, nome = gerar_relatorio_retencoes_excel(
            db,
            empresa_id=empresa_id,
            competencia=competencia,
            ano=ano_ref if not competencia else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return Response(
        content=conteudo,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )
