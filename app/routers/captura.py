import asyncio
import json
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.database import SessionLocal, get_db
from app.models.captura import CapturaJob, StatusJob, TipoDocumento
from app.services.captura.engine import engine
from app.services.empresas.captura import listar_empresas_elegiveis
from app.services.sistema.validacoes import validar_inicio_captura

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


def _competencia_padrao() -> str:
    agora = datetime.now()
    return f"{agora.month:02d}/{agora.year}"


@router.get("/captura", response_class=HTMLResponse)
async def pagina_captura(request: Request, db: Session = Depends(get_db)):
    empresas_elegiveis = listar_empresas_elegiveis(db)
    job_ativo = engine.obter_job_ativo(db)
    status_inicial = None
    if job_ativo:
        status_inicial = engine._status_payload(db, job_ativo.id)
    com_cert = sum(1 for e in empresas_elegiveis if e["motivo"] == "certificado")
    via_contador = sum(1 for e in empresas_elegiveis if e["motivo"] == "via_contador")

    return templates.TemplateResponse(
        "captura.html",
        {
            "request": request,
            "empresas_elegiveis": empresas_elegiveis,
            "total_elegiveis": len(empresas_elegiveis),
            "empresas_com_certificado": com_cert,
            "empresas_via_contador": via_contador,
            "competencia_padrao": _competencia_padrao(),
            "job_ativo": job_ativo,
            "status_inicial": status_inicial,
            "tipos": TipoDocumento,
        },
    )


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
    tipos = []
    if tipos_nfse:
        tipos.append(TipoDocumento.NFSE.value)
    if tipos_nfse_panambi:
        tipos.append(TipoDocumento.NFSE_PANAMBI.value)
    if tipos_nfe_nacional:
        tipos.append(TipoDocumento.NFE_NACIONAL.value)
    if tipos_nfe_rs:
        tipos.append(TipoDocumento.NFE_RS.value)
    if tipos_nfe_sc:
        tipos.append(TipoDocumento.NFE_SC.value)
    if tipos_cte:
        tipos.append(TipoDocumento.CTE.value)

    competencia = competencia.strip()

    erros, avisos = validar_inicio_captura(
        db,
        competencia=competencia,
        tipos=tipos,
        empresa_ids=empresa_ids,
    )
    if erros:
        raise HTTPException(status_code=400, detail="\n".join(erros))

    elegiveis = {e["id"] for e in listar_empresas_elegiveis(db)}
    invalidas = [eid for eid in empresa_ids if eid not in elegiveis]
    if invalidas:
        raise HTTPException(
            status_code=400,
            detail="Uma ou mais empresas selecionadas não são elegíveis para captura.",
        )

    try:
        job = engine.iniciar(db, competencia, tipos, empresa_ids=empresa_ids)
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
