"""Dados agregados para o dashboard (página Início)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session
from sqlalchemy.orm import Session

from app.utils.datetime_utc import utcnow

from app.models.captura import CapturaEmpresaItem, CapturaJob, DocumentoFiscal, StatusJob
from app.models.empresa import (
    Empresa,
    STATUS_CERTIFICADO_VALIDO,
    STATUS_SEM_CERTIFICADO,
    StatusCertificado,
)
from app.services.auth.scope import empresas_query, ids_empresas_usuario
from app.services.certificados.windows import obter_certificados_contador
from app.services.captura.engine import engine
from app.services.dashboard.empresa_analytics import (
    listar_empresas_dashboard,
    ranking_faturamento_empresas,
)
from app.utils.formatadores import (
    extrair_nome_certificado,
    formatar_tipos_documento_csv,
    label_tipo_documento,
)

_LABEL_STATUS_JOB = {
    StatusJob.PENDENTE.value: "Pendente",
    StatusJob.EXECUTANDO.value: "Em execução",
    StatusJob.PAUSADO.value: "Pausada",
    StatusJob.CONCLUIDO.value: "Concluída",
    StatusJob.CANCELADO.value: "Cancelada",
    StatusJob.ERRO.value: "Erro",
}


def montar_resumo_dashboard(db: Session) -> dict:
    empresas_ativas = empresas_query(db)
    total_empresas = empresas_ativas.count()
    vinculados = empresas_ativas.filter(
        Empresa.certificado_status.in_(STATUS_CERTIFICADO_VALIDO)
    ).count()
    sem_certificado = empresas_ativas.filter(
        Empresa.certificado_status.in_(STATUS_SEM_CERTIFICADO)
    ).count()

    agora = utcnow()
    empresas_nfe_nacional = empresas_ativas.filter(
        Empresa.certificado_thumbprint.isnot(None),
        Empresa.certificado_status.in_(STATUS_CERTIFICADO_VALIDO),
    )
    nfe_nacional_aguardando = empresas_nfe_nacional.filter(
        Empresa.nfe_nacional_liberada_em.isnot(None),
        Empresa.nfe_nacional_liberada_em > agora,
    ).count()
    nfe_nacional_liberadas = empresas_nfe_nacional.count() - nfe_nacional_aguardando

    ufs = (
        empresas_query(db)
        .filter(Empresa.uf.isnot(None))
        .with_entities(Empresa.uf, func.count(Empresa.id))
        .group_by(Empresa.uf)
        .order_by(func.count(Empresa.id).desc())
        .limit(6)
        .all()
    )
    empresas_por_uf = [(uf or "—", qtd) for uf, qtd in ufs]

    empresas_ativas_lista = empresas_ativas.all()
    rotas_captura: list[dict[str, str | int]] = []
    rotas_contador = sum(
        1 for e in empresas_ativas_lista if e.usa_rota_contador and not e.eh_panambi
    )
    rotas_panambi = sum(1 for e in empresas_ativas_lista if e.eh_panambi)
    rotas_nfe_nacional = sum(1 for e in empresas_ativas_lista if e.nfe_nacional_aplicavel)
    rotas_portal = sum(
        1
        for e in empresas_ativas_lista
        if not e.eh_panambi and not e.usa_rota_contador
    )
    if rotas_contador:
        rotas_captura.append({"label": "RS / SC (contador)", "total": rotas_contador})
    if rotas_panambi:
        rotas_captura.append({"label": "Panambi (Atende.Net)", "total": rotas_panambi})
    if rotas_nfe_nacional:
        rotas_captura.append({"label": "NFe nacional (e-CNPJ)", "total": rotas_nfe_nacional})
    if rotas_portal:
        rotas_captura.append({"label": "Portal nacional", "total": rotas_portal})

    cert_vencidos = sum(
        1 for e in empresas_ativas_lista
        if e.certificado_status == StatusCertificado.VENCIDO.value
    )
    cert_nao_encontrados = sum(
        1 for e in empresas_ativas_lista
        if e.certificado_status == StatusCertificado.NAO_ENCONTRADO.value
    )
    cert_multiplos = sum(
        1 for e in empresas_ativas_lista
        if e.certificado_status == StatusCertificado.MULTIPLOS.value
    )
    certificados_resumo: list[dict[str, str | int]] = [
        {"label": "Vinculados", "total": vinculados, "classe": "kpi-ok"},
        {"label": "Vencidos", "total": cert_vencidos, "classe": "kpi-alerta"},
        {"label": "Não encontrados", "total": cert_nao_encontrados, "classe": "kpi-erro"},
    ]
    if cert_multiplos:
        certificados_resumo.append(
            {"label": "Múltiplos", "total": cert_multiplos, "classe": "kpi-alerta"}
        )

    empresa_ids = ids_empresas_usuario(db)
    docs_por_tipo_query = db.query(DocumentoFiscal.tipo, func.count(DocumentoFiscal.id))
    if empresa_ids:
        docs_por_tipo_query = docs_por_tipo_query.filter(
            DocumentoFiscal.empresa_id.in_(empresa_ids)
        )
    docs_por_tipo = [
        {
            "tipo": tipo,
            "label": label_tipo_documento(tipo),
            "total": qtd,
        }
        for tipo, qtd in (
            docs_por_tipo_query.group_by(DocumentoFiscal.tipo)
            .order_by(func.count(DocumentoFiscal.id).desc())
            .all()
        )
    ]
    total_documentos = sum(d["total"] for d in docs_por_tipo)

    contadores = obter_certificados_contador(db)
    nomes_contadores = [extrair_nome_certificado(c.subject) for c in contadores]

    jobs_query = db.query(CapturaJob)
    if empresa_ids:
        job_ids_q = (
            db.query(CapturaEmpresaItem.job_id)
            .filter(CapturaEmpresaItem.empresa_id.in_(empresa_ids))
            .distinct()
        )
        jobs_query = jobs_query.filter(CapturaJob.id.in_(job_ids_q))
    else:
        jobs_query = jobs_query.filter(CapturaJob.id < 0)

    ultimos_jobs = jobs_query.order_by(CapturaJob.id.desc()).limit(5).all()
    jobs_recentes = [
        {
            "id": job.id,
            "competencia": job.competencia,
            "status": job.status,
            "status_label": _LABEL_STATUS_JOB.get(job.status, job.status),
            "tipos": formatar_tipos_documento_csv(job.tipos_documento),
            "empresas": f"{job.empresas_concluidas}/{job.total_empresas}",
            "xml": job.total_xml,
            "criado_em": job.criado_em,
        }
        for job in ultimos_jobs
    ]

    job_ativo = engine.obter_job_ativo(db)
    ano_atual = datetime.now().year

    return {
        "empresas_dashboard": listar_empresas_dashboard(db),
        "ano_atual": ano_atual,
        "ranking_faturamento": ranking_faturamento_empresas(db, ano_atual, limite=8),
        "total_empresas": total_empresas,
        "vinculados": vinculados,
        "sem_certificado": sem_certificado,
        "nfe_nacional_aguardando": nfe_nacional_aguardando,
        "nfe_nacional_liberadas": nfe_nacional_liberadas,
        "total_documentos": total_documentos,
        "docs_por_tipo": docs_por_tipo,
        "empresas_por_uf": empresas_por_uf,
        "rotas_captura": rotas_captura,
        "certificados_resumo": certificados_resumo,
        "nomes_contadores": nomes_contadores,
        "certificados_vencidos": cert_vencidos,
        "jobs_recentes": jobs_recentes,
        "job_ativo": job_ativo,
    }
