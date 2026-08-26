import asyncio
import json
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.database import SessionLocal, get_db
from app.models.captura import CapturaJob
from app.services.captura.engine import engine
from app.services.captura.job_form import iniciar_captura_de_form

router = APIRouter()


@router.post("/captura/iniciar")
async def iniciar_captura(
    competencia: str = Form(...),
    tipos_nfse: str = Form(""),
    tipos_nfse_panambi: str = Form(""),
    tipos_nfe_nacional: str = Form(""),
    tipos_nfe_rs: str = Form(""),
    tipos_nfe_sc: str = Form(""),
    tipos_cte: str = Form(""),
    empresa_ids: list[int] = Form(default=[]),
    db: Session = Depends(get_db),
):
    try:
        job, avisos = iniciar_captura_de_form(
            db,
            competencia=competencia,
            tipos_nfse=tipos_nfse,
            tipos_nfse_panambi=tipos_nfse_panambi,
            tipos_nfe_nacional=tipos_nfe_nacional,
            tipos_nfe_rs=tipos_nfe_rs,
            tipos_nfe_sc=tipos_nfe_sc,
            tipos_cte=tipos_cte,
            empresa_ids=empresa_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    resposta: dict = {"ok": True, "job_id": job.id}
    if avisos:
        resposta["avisos"] = avisos
    return resposta


@router.post("/captura/pausar")
async def pausar_captura(db: Session = Depends(get_db)):
    if not engine.pausar(db):
        raise HTTPException(status_code=400, detail="Nenhuma captura em execução para pausar.")
    return {"ok": True}


@router.post("/captura/retomar")
async def retomar_captura(db: Session = Depends(get_db)):
    if not engine.retomar(db):
        raise HTTPException(status_code=400, detail="Nenhuma captura pausada para retomar.")
    return {"ok": True}


@router.post("/captura/cancelar")
async def cancelar_captura(db: Session = Depends(get_db)):
    if not engine.cancelar(db):
        raise HTTPException(status_code=400, detail="Nenhuma captura ativa para cancelar.")
    return {"ok": True}


@router.get("/captura/status")
async def status_captura(job_id: int | None = None, db: Session = Depends(get_db)):
    if job_id:
        job = db.query(CapturaJob).filter_by(id=job_id).first()
    else:
        job = engine.obter_job_ativo(db) or (
            db.query(CapturaJob).order_by(CapturaJob.id.desc()).first()
        )
    if not job:
        return {"job": None, "itens": []}
    return engine._status_payload(db, job.id)


@router.get("/captura/eventos")
async def eventos_captura(request: Request):
    queue = engine.subscribe(asyncio.get_running_loop())

    async def gerador():
        try:
            db = SessionLocal()
            try:
                job = engine.obter_job_ativo(db)
                if job:
                    yield f"data: {json.dumps(engine._status_payload(db, job.id), ensure_ascii=False)}\n\n"
            finally:
                db.close()
            while True:
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=15)
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            engine.unsubscribe(queue)

    return StreamingResponse(
        gerador(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
