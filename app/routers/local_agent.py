"""API do conector local (RUNTIME_MODE=agent) — certificados, captura e arquivos."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from sqlalchemy.orm import Session

from app.config import DOCUMENTOS_FISCAIS_DIR
from app.database import SessionLocal, get_db
from app.models.captura import CapturaJob
from app.models.empresa import Empresa
from app.services.auth.scope import empresas_query
from app.services.captura.engine import engine
from app.services.captura.job_form import iniciar_captura_de_form
from app.services.certificados.display import (
    contar_certificados_vencidos,
    preparar_certificados_exibicao,
)
from app.services.certificados.windows import (
    invalidar_cache_certificados,
    listar_certificados,
    listar_certificados_do_cache,
    marcar_como_contador,
    desmarcar_contador,
    obter_certificados_contador,
    stats_vinculo_empresas,
    vincular_certificados_empresas,
)
from app.services.configuracao.panambi import obter_configuracao_panambi, panambi_configurado, salvar_credenciais_panambi
from app.services.empresas.captura import listar_empresas_elegiveis
from app.services.relatorios.retencoes import gerar_relatorio_retencoes_excel
from app.services.sistema.validacoes import obter_diagnostico

router = APIRouter(prefix="/local", tags=["local-agent"])


def _serializar_certificado(cert) -> dict:
    return {
        "thumbprint": cert.thumbprint,
        "nome": cert.nome,
        "documento": cert.documento,
        "tipo": cert.tipo,
        "papel": cert.papel,
        "e_contador": cert.e_contador,
        "valido_ate": cert.valido_ate.strftime("%d/%m/%Y") if cert.valido_ate else None,
        "vencido": cert.vencido,
    }


def _serializar_empresa(empresa: Empresa) -> dict:
    return {
        "razao_social": empresa.razao_social,
        "cnpj_formatado": empresa.cnpj_formatado,
        "status_certificado_label": empresa.status_certificado_label,
        "status_certificado_classe": empresa.status_certificado_classe,
    }


def _montar_payload_certificados(db: Session, todos: bool = False, *, inventario: bool = False) -> dict:
    if inventario:
        invalidar_cache_certificados()
        stats = vincular_certificados_empresas(db, force_refresh=True)
        certs = listar_certificados()
        inventario_pendente = False
    else:
        stats = stats_vinculo_empresas(db)
        certs = listar_certificados_do_cache(db)
        inventario_pendente = len(certs) == 0
    stats["vencidos"] = contar_certificados_vencidos(certs)
    certificados = preparar_certificados_exibicao(certs, db, mostrar_todos=todos)
    contadores = obter_certificados_contador(db)
    panambi = obter_configuracao_panambi(db)
    empresas = empresas_query(db).order_by(Empresa.razao_social).all()
    return {
        "stats": stats,
        "certificados": [_serializar_certificado(c) for c in certificados],
        "contadores": [{"thumbprint": c.thumbprint, "subject": c.subject} for c in contadores],
        "panambi_ok": panambi_configurado(db),
        "panambi": {
            "username": panambi.username if panambi else "",
            "cadastro": panambi.cadastro if panambi else "",
            "serie": panambi.serie if panambi and panambi.serie else "1",
            "atualizado_em": (
                panambi.atualizado_em.strftime("%d/%m/%Y %H:%M")
                if panambi and panambi.atualizado_em
                else None
            ),
        }
        if panambi
        else None,
        "total_windows": len(certs),
        "mostrar_todos": todos,
        "inventario_pendente": inventario_pendente,
        "empresas": [_serializar_empresa(e) for e in empresas],
    }


def _caminho_arquivo_seguro(caminho_relativo: str) -> Path:
    base = DOCUMENTOS_FISCAIS_DIR.resolve()
    destino = (base / caminho_relativo).resolve()
    if base not in destino.parents and destino != base:
        raise HTTPException(status_code=404, detail="Arquivo não encontrado.")
    if not destino.is_file():
        raise HTTPException(status_code=404, detail="Arquivo não encontrado.")
    return destino


@router.get("/health")
async def health():
    return {"ok": True, "mode": "agent", "timestamp": datetime.utcnow().isoformat()}


@router.get("/certificados")
async def api_certificados(todos: bool = True, db: Session = Depends(get_db)):
    """Retorna inventário já persistido — sem varrer o repositório Windows."""
    return _montar_payload_certificados(db, todos=todos, inventario=False)


@router.post("/certificados/atualizar")
async def api_atualizar_certificados(todos: bool = True, db: Session = Depends(get_db)):
    """Varre o Windows uma vez, sincroniza cache e devolve o inventário completo."""
    return _montar_payload_certificados(db, todos=todos, inventario=True)


@router.post("/certificados/{thumbprint}/marcar-contador")
async def api_marcar_contador(thumbprint: str, todos: bool = True, db: Session = Depends(get_db)):
    """Marca certificado no cache (requer inventário prévio via POST /certificados/atualizar)."""
    ok, mensagem = marcar_como_contador(db, thumbprint)
    if not ok:
        raise HTTPException(status_code=400, detail=mensagem)
    return {"ok": True, "mensagem": mensagem, **_montar_payload_certificados(db, todos=todos, inventario=False)}


@router.post("/certificados/{thumbprint}/desmarcar-contador")
async def api_desmarcar_contador(thumbprint: str, todos: bool = True, db: Session = Depends(get_db)):
    ok, mensagem = desmarcar_contador(db, thumbprint)
    if not ok:
        raise HTTPException(status_code=400, detail=mensagem)
    return {"ok": True, "mensagem": mensagem, **_montar_payload_certificados(db, todos=todos, inventario=False)}


@router.post("/certificados/panambi")
async def api_salvar_panambi(
    db: Session = Depends(get_db),
    panambi_username: str = Form(""),
    panambi_password: str = Form(""),
    panambi_cadastro: str = Form(""),
    panambi_serie: str = Form("1"),
):
    contadores = obter_certificados_contador(db)
    if not contadores:
        raise HTTPException(
            status_code=400,
            detail="Marque um certificado como contador antes de configurar o Panambi.",
        )
    if not panambi_username.strip():
        raise HTTPException(status_code=400, detail="Informe o usuário do Atende.Net.")
    registro = obter_configuracao_panambi(db)
    if not panambi_password.strip() and not (registro and registro.password):
        raise HTTPException(status_code=400, detail="Informe a senha do Atende.Net.")
    salvar_credenciais_panambi(
        db,
        username=panambi_username,
        password=panambi_password,
        cadastro=panambi_cadastro,
        serie=panambi_serie,
    )
    return {
        "ok": True,
        "mensagem": "Credenciais Panambi salvas com sucesso.",
        **_montar_payload_certificados(db, todos=True),
    }


@router.get("/captura/elegiveis")
async def api_elegiveis(db: Session = Depends(get_db)):
    return {"empresas": listar_empresas_elegiveis(db)}


@router.post("/captura/iniciar")
async def api_iniciar_captura(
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
async def api_pausar_captura(db: Session = Depends(get_db)):
    if not engine.pausar(db):
        raise HTTPException(status_code=400, detail="Nenhuma captura em execução para pausar.")
    return {"ok": True}


@router.post("/captura/retomar")
async def api_retomar_captura(db: Session = Depends(get_db)):
    if not engine.retomar(db):
        raise HTTPException(status_code=400, detail="Nenhuma captura pausada para retomar.")
    return {"ok": True}


@router.post("/captura/cancelar")
async def api_cancelar_captura(db: Session = Depends(get_db)):
    if not engine.cancelar(db):
        raise HTTPException(status_code=400, detail="Nenhuma captura ativa para cancelar.")
    return {"ok": True}


@router.get("/captura/status")
async def api_status_captura(job_id: int | None = None, db: Session = Depends(get_db)):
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
async def api_eventos_captura(request: Request):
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


@router.get("/diagnostico")
async def api_diagnostico(db: Session = Depends(get_db)):
    return obter_diagnostico(db).para_dict()


@router.post("/diagnostico/atualizar")
async def api_atualizar_diagnostico(
    db: Session = Depends(get_db),
    inventario: bool = False,
):
    """Atualiza diagnóstico; inventário Windows só com inventario=true."""
    if inventario:
        invalidar_cache_certificados()
        vincular_certificados_empresas(db, force_refresh=True)
    return obter_diagnostico(db).para_dict()


@router.get("/arquivos/{caminho:path}")
async def api_arquivo(caminho: str):
    arquivo = _caminho_arquivo_seguro(caminho)
    return FileResponse(arquivo)


@router.get("/relatorios/retencoes")
async def api_relatorio_retencoes(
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
