"""Motor de captura em lote com workers paralelos e checkpoint."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session, joinedload

from app.config import DOCUMENTOS_FISCAIS_DIR
from app.database import SessionLocal
from app.models.captura import (
    CapturaEmpresaItem,
    CapturaJob,
    DocumentoFiscal,
    StatusEmpresaCaptura,
    StatusJob,
    TipoDocumento,
)
from app.models.empresa import STATUS_CERTIFICADO_VALIDO, Empresa
from app.services.auth.scope import empresas_query, obter_empresa
from app.services.captura import (
    cte_nacional,
    nfce_sc_contador,
    nfe_nacional,
    nfe_rs_contador,
    nfe_sc_contador,
    nfse_nacional,
    nfse_panambi,
)
from app.services.captura.nfse_nacional import AdnRateLimitError, AdnRedeError, eh_rate_limit_adn
from app.services.captura.persistencia import (
    gerar_pdf_com_retry,
    gerar_pdf_para_registro,
    pdf_alinhado_com_xml,
    persistir_documento_capturado,
    tipos_pdf_do_job,
)
from app.services.captura.utils import documento_competencia_igual
from app.services.captura.resumo_sefaz import (
    ConsultaSefazResumo,
    formatar_resumo_sefaz,
    montar_dicas_sem_documentos,
)
from app.services.empresas.captura import (
    captura_nfe_nacional_selecionada,
    captura_nfe_rs_selecionada,
    captura_nfe_sc_selecionada,
    empresa_elegivel_captura,
    empresa_usa_rota_contador,
    empresa_usa_rota_nfe_contador,
)
from app.services.empresas.nfe_nacional_sync import (
    empresa_nfe_nacional_liberada,
    mensagem_aguardando_nfe_nacional,
)
from app.services.certificados.windows import obter_certificados_contador
from app.services.certificados.mtls import CertificadoMtlsError
from app.utils.mensagens_erro import humanizar_erro_captura

_STATUS_PENDENTES = {
    StatusEmpresaCaptura.PENDENTE.value,
    StatusEmpresaCaptura.EM_ANDAMENTO.value,
}
logger = logging.getLogger(__name__)

_MENSAGENS_FINAIS = (
    "xml(s) salvo",
    "pdf(s) gerado",
    "nota(s) já existente",
    "nenhum documento novo",
    "sem certificado",
    "via contador",
    "captura interrompida",
    "ignorada —",
)


def _mensagem_progresso_simples(mensagem: str) -> str:
    """Reduz mensagens técnicas do worker para rótulos curtos na UI."""
    texto = (mensagem or "").strip()
    if not texto:
        return "Consultando"
    lower = texto.lower()
    if any(marca in lower for marca in _MENSAGENS_FINAIS):
        return texto
    if any(
        marca in lower
        for marca in ("erro", "rejeitou", "indisponível", "limite", "configure ")
    ):
        return texto
    if "gerando pdf" in lower or "pdfs pendentes" in lower or "sem pdf" in lower:
        return "Gerando PDF"
    if any(
        marca in lower
        for marca in ("salvando", "baixando", "recebida", "recebido", "gravar")
    ):
        return "Baixando"
    if "ignorando" in lower or ("existente" in lower and "nota" in lower):
        return "Verificando"
    if "aguardando" in lower or "pausa" in lower:
        return "Aguardando"
    return "Consultando"


def _put_queue_nowait(queue: asyncio.Queue, payload: dict[str, Any]) -> None:
    try:
        queue.put_nowait(payload)
    except asyncio.QueueFull:
        pass


class CapturaEngine:
    """Gerencia jobs de captura em background."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._cancel_flag = False
        self._job_thread: threading.Thread | None = None
        self._job_id_ativo: int | None = None
        self._subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = []

    def subscribe(self, loop: asyncio.AbstractEventLoop | None = None) -> asyncio.Queue:
        if loop is None:
            loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue(maxsize=50)
        self._subscribers.append((loop, queue))
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers = [(loop, q) for loop, q in self._subscribers if q is not queue]

    def _broadcast(self, payload: dict[str, Any]) -> None:
        """Envia status aos clientes SSE (thread-safe para o worker de captura)."""
        for loop, queue in list(self._subscribers):
            try:
                if loop.is_closed():
                    continue
                loop.call_soon_threadsafe(_put_queue_nowait, queue, payload)
            except RuntimeError:
                continue

    def obter_job_ativo(self, db: Session) -> CapturaJob | None:
        if self._job_id_ativo:
            job = db.query(CapturaJob).filter_by(id=self._job_id_ativo).first()
            if job and job.status in (StatusJob.EXECUTANDO.value, StatusJob.PAUSADO.value):
                return job
        return (
            db.query(CapturaJob)
            .filter(CapturaJob.status.in_([StatusJob.EXECUTANDO.value, StatusJob.PAUSADO.value]))
            .order_by(CapturaJob.id.desc())
            .first()
        )

    def finalizar_jobs_orfaos(self, db: Session) -> int:
        """
        Encerra jobs executando/pausados sem thread ativa (ex.: após reinício do servidor).

        Evita formulário de captura bloqueado indefinidamente.
        """
        if self._job_thread and self._job_thread.is_alive():
            return 0

        jobs = (
            db.query(CapturaJob)
            .filter(
                CapturaJob.status.in_(
                    [
                        StatusJob.PENDENTE.value,
                        StatusJob.EXECUTANDO.value,
                        StatusJob.PAUSADO.value,
                    ]
                )
            )
            .all()
        )
        if not jobs:
            return 0

        agora = datetime.utcnow()
        for job in jobs:
            for item in job.itens:
                if item.status in _STATUS_PENDENTES:
                    item.status = StatusEmpresaCaptura.ERRO.value
                    item.mensagem = "Captura interrompida (reinício do servidor)."
            job.status = StatusJob.ERRO.value
            job.mensagem = "Captura interrompida — servidor reiniciado durante a execução."
            job.finalizado_em = agora
            self._finalizar_contagem_job(db, job.id)

        db.commit()
        self._job_id_ativo = None
        self._cancel_flag = False
        logger.warning("Finalizados %s job(s) órfão(s) de captura.", len(jobs))
        return len(jobs)

    def iniciar(
        self,
        db: Session,
        competencia: str,
        tipos: list[str],
        empresa_ids: list[int] | None = None,
    ) -> CapturaJob:
        with self._lock:
            ativo = self.obter_job_ativo(db)
            if ativo:
                raise ValueError("Já existe uma captura em andamento. Pause ou cancele antes de iniciar outra.")

            query = empresas_query(db)
            if empresa_ids:
                query = query.filter(Empresa.id.in_(empresa_ids))
            empresas = query.order_by(Empresa.razao_social).all()
            empresas = [e for e in empresas if empresa_elegivel_captura(e, db)]
            if not empresas:
                raise ValueError(
                    "Nenhuma empresa elegível para captura. "
                    "Selecione empresas com certificado válido ou rota via contador."
                )

            tipos_validos = [t for t in tipos if t in {e.value for e in TipoDocumento}]
            if not tipos_validos:
                raise ValueError("Selecione ao menos um tipo de documento.")

            job = CapturaJob(
                competencia=competencia,
                tipos_documento=",".join(tipos_validos),
                status=StatusJob.PENDENTE.value,
                total_empresas=len(empresas),
            )
            db.add(job)
            db.flush()

            for empresa in empresas:
                db.add(CapturaEmpresaItem(job_id=job.id, empresa_id=empresa.id))

            db.commit()
            db.refresh(job)

            self._cancel_flag = False
            self._pause_event.set()
            self._job_id_ativo = job.id
            self._job_thread = threading.Thread(
                target=self._executar_job,
                args=(job.id, tipos_validos),
                daemon=True,
            )
            self._job_thread.start()
            return job

    def pausar(self, db: Session) -> bool:
        job = self.obter_job_ativo(db)
        if not job or job.status != StatusJob.EXECUTANDO.value:
            return False
        self._pause_event.clear()
        job.status = StatusJob.PAUSADO.value
        db.commit()
        self._broadcast(self._status_payload(db, job.id))
        return True

    def retomar(self, db: Session) -> bool:
        job = self.obter_job_ativo(db)
        if not job or job.status != StatusJob.PAUSADO.value:
            return False
        job.status = StatusJob.EXECUTANDO.value
        db.commit()
        self._pause_event.set()
        self._broadcast(self._status_payload(db, job.id))
        return True

    def cancelar(self, db: Session) -> bool:
        job = self.obter_job_ativo(db)
        if not job:
            return False
        self._cancel_flag = True
        self._pause_event.set()
        for item in job.itens:
            if item.status in _STATUS_PENDENTES:
                item.status = StatusEmpresaCaptura.PULADA.value
                item.mensagem = "Captura cancelada pelo usuário."
        job.status = StatusJob.CANCELADO.value
        job.finalizado_em = datetime.utcnow()
        job.mensagem = "Captura cancelada pelo usuário."
        self._finalizar_contagem_job(db, job.id)
        db.commit()
        self._job_id_ativo = None
        self._broadcast(self._status_payload(db, job.id))
        return True

    def _atualizar_job(
        self,
        db: Session,
        job_id: int,
        *,
        empresas_concluidas: int = 0,
        total_notas: int = 0,
        total_xml: int = 0,
        total_pdf: int = 0,
        total_erros: int = 0,
        total_puladas: int = 0,
    ) -> None:
        """Atualiza contadores do job com lock (evita perda em workers paralelos)."""
        with self._lock:
            job = db.query(CapturaJob).filter_by(id=job_id).first()
            if not job:
                return
            job.empresas_concluidas += empresas_concluidas
            job.total_notas += total_notas
            job.total_xml += total_xml
            job.total_pdf += total_pdf
            job.total_erros += total_erros
            job.total_puladas += total_puladas
            db.commit()

    def _metricas_itens(self, itens: list[CapturaEmpresaItem]) -> dict[str, int]:
        """Calcula contadores a partir dos itens — fonte confiável sem condição de corrida."""
        pendentes = {
            StatusEmpresaCaptura.PENDENTE.value,
            StatusEmpresaCaptura.EM_ANDAMENTO.value,
        }
        return {
            "empresas_concluidas": sum(1 for i in itens if i.status not in pendentes),
            "empresas_pendentes": sum(1 for i in itens if i.status in pendentes),
            "total_erros": sum(1 for i in itens if i.status == StatusEmpresaCaptura.ERRO.value),
            "total_sem_certificado": sum(
                1 for i in itens if i.status == StatusEmpresaCaptura.SEM_CERTIFICADO.value
            ),
            "total_via_contador": sum(
                1 for i in itens if i.status == StatusEmpresaCaptura.VIA_CONTADOR.value
            ),
            "total_notas": sum(i.notas_baixadas or 0 for i in itens),
            "total_xml": sum(i.xml_baixados or 0 for i in itens),
            "total_pdf": sum(i.pdf_baixados or 0 for i in itens),
        }

    def _finalizar_contagem_job(self, db: Session, job_id: int) -> None:
        """Sincroniza contadores finais a partir dos itens processados."""
        job = (
            db.query(CapturaJob)
            .options(joinedload(CapturaJob.itens))
            .filter_by(id=job_id)
            .first()
        )
        if not job:
            return
        metricas = self._metricas_itens(job.itens)
        job.empresas_concluidas = metricas["empresas_concluidas"]
        job.total_erros = metricas["total_erros"]
        job.total_notas = metricas["total_notas"]
        job.total_xml = metricas["total_xml"]
        job.total_pdf = metricas["total_pdf"]
        db.commit()

    def _status_payload(self, db: Session, job_id: int) -> dict[str, Any]:
        db.expire_all()
        job = (
            db.query(CapturaJob)
            .options(joinedload(CapturaJob.itens))
            .filter_by(id=job_id)
            .first()
        )
        if not job:
            return {"tipo": "status", "job": None}

        empresas_map = {
            e.id: e
            for e in empresas_query(db, ativo=None)
            .filter(Empresa.id.in_([i.empresa_id for i in job.itens]))
            .all()
        }
        metricas = self._metricas_itens(job.itens)

        return {
            "tipo": "status",
            "job": {
                "id": job.id,
                "status": job.status,
                "competencia": job.competencia,
                "tipos_documento": job.tipos_documento,
                "total_empresas": job.total_empresas,
                "empresas_concluidas": metricas["empresas_concluidas"],
                "total_notas": metricas["total_notas"],
                "total_xml": metricas["total_xml"],
                "total_pdf": metricas["total_pdf"],
                "total_erros": metricas["total_erros"],
                "total_sem_certificado": metricas["total_sem_certificado"],
                "total_via_contador": metricas["total_via_contador"],
                "total_puladas": job.total_puladas,
                "mensagem": job.mensagem,
            },
            "itens": [
                {
                    "empresa_id": item.empresa_id,
                    "razao_social": (
                        empresas_map[item.empresa_id].razao_social
                        if item.empresa_id in empresas_map
                        else "—"
                    ),
                    "status": item.status,
                    "notas_baixadas": item.notas_baixadas,
                    "xml_baixados": item.xml_baixados,
                    "pdf_baixados": item.pdf_baixados,
                    "mensagem": item.mensagem,
                    "progresso_detalhe": item.progresso_detalhe,
                }
                for item in sorted(
                    job.itens,
                    key=lambda i: (
                        empresas_map[i.empresa_id].razao_social
                        if i.empresa_id in empresas_map
                        else ""
                    ),
                )
            ],
        }

    def _executar_job(self, job_id: int, tipos: list[str]) -> None:
        try:
            db = SessionLocal()
            try:
                job = db.query(CapturaJob).filter_by(id=job_id).first()
                if not job:
                    return

                job.status = StatusJob.EXECUTANDO.value
                job.iniciado_em = datetime.utcnow()
                db.commit()

                item_ids = [
                    item.id
                    for item in (
                        db.query(CapturaEmpresaItem)
                        .filter_by(job_id=job_id)
                        .filter(
                            CapturaEmpresaItem.status.in_(
                                [
                                    StatusEmpresaCaptura.PENDENTE.value,
                                    StatusEmpresaCaptura.EM_ANDAMENTO.value,
                                ]
                            )
                        )
                        .all()
                    )
                ]
            finally:
                db.close()

            self._broadcast_status(job_id)

            for item_id in item_ids:
                if self._cancel_flag:
                    break
                self._pause_event.wait()
                self._processar_empresa(job_id, item_id, tipos)
                self._broadcast_status(job_id)

            db = SessionLocal()
            try:
                job = (
                    db.query(CapturaJob)
                    .options(joinedload(CapturaJob.itens))
                    .filter_by(id=job_id)
                    .first()
                )
                if job and not self._cancel_flag:
                    self._finalizar_contagem_job(db, job_id)
                    job = (
                        db.query(CapturaJob)
                        .options(joinedload(CapturaJob.itens))
                        .filter_by(id=job_id)
                        .first()
                    )
                    metricas = self._metricas_itens(job.itens)
                    job.finalizado_em = datetime.utcnow()
                    job.empresas_concluidas = metricas["empresas_concluidas"]
                    if metricas["empresas_pendentes"]:
                        job.status = StatusJob.ERRO.value
                        job.mensagem = (
                            f"Captura interrompida — {metricas['empresas_pendentes']} "
                            "empresa(s) sem conclusão."
                        )
                    elif metricas["total_erros"]:
                        job.status = StatusJob.CONCLUIDO.value
                        job.mensagem = (
                            f"Captura finalizada com {metricas['total_erros']} empresa(s) com erro."
                        )
                    else:
                        job.status = StatusJob.CONCLUIDO.value
                        job.mensagem = "Captura finalizada."
                    db.commit()
            finally:
                db.close()

            self._broadcast_status(job_id)
        except Exception:
            logger.exception("Erro fatal no job de captura %s", job_id)
            db_erro = SessionLocal()
            try:
                job = db_erro.query(CapturaJob).filter_by(id=job_id).first()
                if job and job.status in (
                    StatusJob.PENDENTE.value,
                    StatusJob.EXECUTANDO.value,
                    StatusJob.PAUSADO.value,
                ):
                    for item in job.itens:
                        if item.status in _STATUS_PENDENTES:
                            item.status = StatusEmpresaCaptura.ERRO.value
                            item.mensagem = "Captura interrompida por erro interno."
                    job.status = StatusJob.ERRO.value
                    job.mensagem = "Erro interno na captura."
                    job.finalizado_em = datetime.utcnow()
                    self._finalizar_contagem_job(db_erro, job_id)
                    db_erro.commit()
            finally:
                db_erro.close()
            self._broadcast_status(job_id)
        finally:
            self._job_id_ativo = None

    def _broadcast_status(self, job_id: int) -> None:
        db = SessionLocal()
        try:
            self._broadcast(self._status_payload(db, job_id))
        finally:
            db.close()

    def _processar_empresa(self, job_id: int, item_id: int, tipos: list[str]) -> None:
        if self._cancel_flag:
            return

        db = SessionLocal()
        item: CapturaEmpresaItem | None = None
        try:
            item = db.query(CapturaEmpresaItem).filter_by(id=item_id).first()
            job = db.query(CapturaJob).filter_by(id=job_id).first()
            empresa = obter_empresa(db, item.empresa_id, ativo=None) if item else None
            if not item or not job or not empresa:
                return

            item.status = StatusEmpresaCaptura.EM_ANDAMENTO.value
            item.mensagem = "Consultando"
            item.progresso_detalhe = "Preparando captura…"
            db.commit()
            self._broadcast(self._status_payload(db, job_id))

            tem_cert_empresa = empresa.certificado_status in STATUS_CERTIFICADO_VALIDO
            usa_rotas_contador = empresa_usa_rota_contador(empresa)
            contadores = obter_certificados_contador(db)
            contador = contadores[0] if contadores else None

            if not tem_cert_empresa and not usa_rotas_contador:
                item.status = StatusEmpresaCaptura.SEM_CERTIFICADO.value
                item.mensagem = (
                    "Sem certificado da empresa — empresa não consultada "
                    "(rotas nacionais exigem e-CNPJ vinculado)."
                )
                db.commit()
                self._atualizar_job(db, job_id, empresas_concluidas=1)
                self._broadcast(self._status_payload(db, job_id))
                return

            if not tem_cert_empresa and usa_rotas_contador and not contadores:
                rotas = empresa.rotas_contador_label
                item.status = StatusEmpresaCaptura.VIA_CONTADOR.value
                item.mensagem = (
                    f"Rota {rotas} via certificado do contador — "
                    "marque o certificado do escritório na aba Certificados."
                )
                db.commit()
                self._atualizar_job(db, job_id, empresas_concluidas=1)
                self._broadcast(self._status_payload(db, job_id))
                return

            thumbprint_empresa = (
                empresa.certificado_thumbprint if tem_cert_empresa else None
            )
            thumbprint_contador = contador.thumbprint if contador else None
            thumbprint = thumbprint_empresa or thumbprint_contador
            docs_existentes = {
                d.chave_acesso: d
                for d in db.query(DocumentoFiscal).filter_by(empresa_id=empresa.id).all()
            }

            def _xml_no_disco(caminho_rel: str | None) -> bool:
                return bool(caminho_rel) and (DOCUMENTOS_FISCAIS_DIR / caminho_rel).is_file()

            chaves_existentes = {
                chave
                for chave, registro in docs_existentes.items()
                if _xml_no_disco(registro.caminho_xml)
            }

            xml_count = 0
            pdf_count = 0
            puladas_docs = 0
            na_competencia_novos = 0
            na_competencia_puladas = 0
            erros_rotas: list[str] = []
            resumos_sefaz: list[ConsultaSefazResumo] = []
            nfe_nacional_bloqueada = False
            item.notas_baixadas = 0
            item.xml_baixados = 0
            item.pdf_baixados = 0

            ultimo_broadcast = 0.0
            ultimo_detalhe = ""

            def publicar_progresso(
                mensagem: str | None = None,
                *,
                detalhe: str | None = None,
                forcar: bool = False,
            ) -> None:
                nonlocal ultimo_broadcast, ultimo_detalhe
                detalhe_mudou = False
                if detalhe is not None:
                    if detalhe != item.progresso_detalhe:
                        detalhe_mudou = True
                    item.progresso_detalhe = detalhe
                elif mensagem is not None:
                    if mensagem != item.progresso_detalhe:
                        detalhe_mudou = True
                    item.progresso_detalhe = mensagem
                if mensagem is not None:
                    if item.status == StatusEmpresaCaptura.EM_ANDAMENTO.value:
                        item.mensagem = _mensagem_progresso_simples(mensagem)
                    else:
                        item.mensagem = mensagem
                        item.progresso_detalhe = None
                # Notas na tabela/cards = apenas documentos da competência do job.
                item.notas_baixadas = na_competencia_novos + na_competencia_puladas
                item.xml_baixados = xml_count
                item.pdf_baixados = pdf_count
                db.commit()
                db.refresh(item)
                agora = time.monotonic()
                if (
                    forcar
                    or detalhe_mudou
                    or agora - ultimo_broadcast >= 0.4
                ):
                    ultimo_broadcast = agora
                    self._broadcast(self._status_payload(db, job_id))

            def progresso(msg: str) -> None:
                publicar_progresso(msg, detalhe=msg)

            def registrar_pulado(competencia_doc: str | None = None) -> None:
                nonlocal puladas_docs, na_competencia_puladas
                puladas_docs += 1
                if documento_competencia_igual(competencia_doc, job.competencia):
                    na_competencia_puladas += 1
                publicar_progresso("Ignorando notas já existentes…")

            def salvar_documento(doc) -> None:
                nonlocal xml_count, pdf_count, na_competencia_novos
                existente = docs_existentes.get(doc.chave_acesso)
                resultado = persistir_documento_capturado(
                    db,
                    empresa,
                    doc,
                    competencia_fallback=job.competencia,
                    job_id=job.id,
                    thumbprint=thumbprint,
                    existente=existente,
                )
                docs_existentes[doc.chave_acesso] = resultado.registro
                chaves_existentes.add(doc.chave_acesso)
                xml_count += 1
                if resultado.pdf_gerado:
                    pdf_count += 1
                if documento_competencia_igual(resultado.competencia, job.competencia):
                    na_competencia_novos += 1
                if resultado.pdf_gerado:
                    publicar_progresso(
                        "Salvando XML e PDF…",
                        detalhe=f"Baixando nota {doc.numero or doc.chave_acesso[:12]}…",
                    )
                else:
                    publicar_progresso(
                        "Salvando XML…",
                        detalhe=f"Baixando nota {doc.numero or doc.chave_acesso[:12]}…",
                    )

            def processar_pdfs_pendentes() -> None:
                nonlocal pdf_count
                tipos_pdf = tipos_pdf_do_job(tipos)
                if not tipos_pdf:
                    return
                registros = (
                    db.query(DocumentoFiscal)
                    .filter(
                        DocumentoFiscal.empresa_id == empresa.id,
                        DocumentoFiscal.tipo.in_(tipos_pdf),
                    )
                    .all()
                )
                pendentes = [
                    reg
                    for reg in registros
                    if reg.caminho_xml
                    and (DOCUMENTOS_FISCAIS_DIR / reg.caminho_xml).is_file()
                    and not pdf_alinhado_com_xml(reg)
                ]
                if not pendentes:
                    return
                publicar_progresso("Gerando PDFs pendentes…")
                for reg in pendentes:
                    if self._cancel_flag:
                        return
                    self._pause_event.wait()
                    try:
                        xml_bytes = (DOCUMENTOS_FISCAIS_DIR / reg.caminho_xml).read_bytes()
                    except OSError:
                        continue
                    if gerar_pdf_para_registro(
                        reg, empresa, xml_bytes, thumbprint=thumbprint
                    ):
                        pdf_count += 1
                        publicar_progresso("Gerando PDFs pendentes…")

            def executar_captura(
                capturar,
                thumbprint: str,
                rotulo: str,
                *,
                tipo_nfse: bool = False,
                captura_kwargs: dict | None = None,
            ) -> bool:
                """Retorna False apenas se a captura foi cancelada pelo usuário."""
                if self._cancel_flag:
                    item.mensagem = "Captura interrompida."
                    item.status = StatusEmpresaCaptura.PULADA.value
                    db.commit()
                    self._broadcast(self._status_payload(db, job_id))
                    return False
                self._pause_event.wait()
                kwargs = {
                    "on_progress": progresso,
                    "on_documento": salvar_documento,
                    "on_pulado": registrar_pulado,
                }
                if captura_kwargs:
                    kwargs.update(captura_kwargs)
                try:
                    capturar(
                        db,
                        empresa,
                        job.competencia,
                        thumbprint,
                        chaves_existentes,
                        **kwargs,
                    )
                except AdnRateLimitError as exc:
                    erros_rotas.append(f"{rotulo}: ADN limitou requisições — {exc}")
                    progresso(f"{rotulo}: rate limit ADN (continuando outras rotas)…")
                except AdnRedeError as exc:
                    erros_rotas.append(f"{rotulo}: {exc}")
                    progresso(f"{rotulo}: falhou (continuando outras rotas)…")
                except CertificadoMtlsError as exc:
                    if tipo_nfse and eh_rate_limit_adn(exc):
                        erros_rotas.append(
                            f"{rotulo}: {exc} (aguarde ~1h para nova tentativa)"
                        )
                    else:
                        erros_rotas.append(f"{rotulo}: {exc}")
                    progresso(f"{rotulo}: falhou (continuando outras rotas)…")
                except Exception as exc:
                    erros_rotas.append(f"{rotulo}: {exc}")
                    progresso(f"{rotulo}: falhou (continuando outras rotas)…")
                return True

            capturadores_nacionais = {
                TipoDocumento.NFSE.value: nfse_nacional.capturar_nfse_empresa,
                TipoDocumento.CTE.value: cte_nacional.capturar_cte_empresa,
            }

            if captura_nfe_nacional_selecionada(tipos):
                if thumbprint_empresa:
                    if not empresa_nfe_nacional_liberada(empresa):
                        nfe_nacional_bloqueada = True
                        progresso(mensagem_aguardando_nfe_nacional(empresa))
                    elif not executar_captura(
                        nfe_nacional.capturar_nfe_empresa,
                        thumbprint_empresa,
                        "NFe nacional",
                    ):
                        return
                elif empresa_usa_rota_nfe_contador(empresa):
                    progresso(
                        "NFe nacional ignorada — empresa sem certificado próprio."
                    )

            if thumbprint_empresa:
                for tipo in tipos:
                    if tipo in (
                        TipoDocumento.NFE.value,
                        TipoDocumento.NFE_NACIONAL.value,
                        TipoDocumento.NFE_RS.value,
                        TipoDocumento.NFE_SC.value,
                    ):
                        continue
                    capturar = capturadores_nacionais.get(tipo)
                    if not capturar:
                        continue
                    if not executar_captura(
                        capturar,
                        thumbprint_empresa,
                        tipo.upper(),
                        tipo_nfse=tipo == TipoDocumento.NFSE.value,
                    ):
                        return

            uf = (empresa.uf or "").upper()

            if TipoDocumento.NFSE_PANAMBI.value in tipos:
                if not empresa.eh_panambi:
                    progresso("NFSe Panambi ignorada — empresa não é de Panambi/RS.")
                else:
                    import importlib

                    importlib.reload(nfse_panambi)

                    def salvar_panambi(doc) -> bool:
                        salvar_documento(doc)
                        registro = docs_existentes.get(doc.chave_acesso)
                        return bool(
                            registro and _xml_no_disco(registro.caminho_xml)
                        )

                    def confirmar_checkpoint_panambi(numero: int) -> None:
                        nfse_panambi._salvar_checkpoint(db, empresa.id, numero)
                        publicar_progresso(
                            "Consultando",
                            detalhe=f"NFSe Panambi — nota {numero}",
                        )

                    numeros_ausentes = sorted(
                        {
                            int(reg.numero)
                            for reg in docs_existentes.values()
                            if reg.numero
                            and str(reg.numero).isdigit()
                            and not _xml_no_disco(reg.caminho_xml)
                            and (
                                not job.competencia
                                or not reg.competencia
                                or documento_competencia_igual(
                                    reg.competencia, job.competencia
                                )
                            )
                        }
                    )
                    if numeros_ausentes:
                        publicar_progresso(
                            "Baixando",
                            detalhe=(
                                f"Rebaixando {len(numeros_ausentes)} nota(s) "
                                f"com arquivo ausente…"
                            ),
                        )
                        nfse_panambi.repor_numeros_panambi_empresa(
                            db,
                            empresa,
                            numeros_ausentes,
                            chaves_existentes,
                            on_progress=progresso,
                            on_documento=salvar_panambi,
                            on_pulado=registrar_pulado,
                        )

                    if not executar_captura(
                        nfse_panambi.capturar_nfse_panambi_empresa,
                        "",
                        "NFSe Panambi",
                        captura_kwargs={
                            "on_documento": salvar_panambi,
                            "on_checkpoint": confirmar_checkpoint_panambi,
                        },
                    ):
                        return

            if (
                contadores
                and captura_nfe_rs_selecionada(tipos)
                and empresa_usa_rota_nfe_contador(empresa)
            ):
                if uf == "RS":
                    if not executar_captura(
                        nfe_rs_contador.capturar_nfe_rs_empresa,
                        thumbprint_contador,
                        "NFe/NFC-e RS (contador)",
                        captura_kwargs={"resumos_sefaz": resumos_sefaz},
                    ):
                        return
                elif uf != "SC":
                    progresso("NFe RS ignorada — empresa não é de RS.")

            if (
                contadores
                and captura_nfe_sc_selecionada(tipos)
                and empresa_usa_rota_nfe_contador(empresa)
            ):
                if uf == "SC":
                    if not executar_captura(
                        nfe_sc_contador.capturar_nfe_sc_empresa,
                        thumbprint_contador,
                        "NFe SC (contador)",
                        captura_kwargs={"resumos_sefaz": resumos_sefaz},
                    ):
                        return
                    if not executar_captura(
                        nfce_sc_contador.capturar_nfce_sc_empresa,
                        thumbprint_contador,
                        "NFC-e SC (contador)",
                        captura_kwargs={"resumos_sefaz": resumos_sefaz},
                    ):
                        return
                elif uf != "RS":
                    progresso("NFe/NFC-e SC ignorada — empresa não é de SC.")

            processar_pdfs_pendentes()

            teve_resultado = bool(xml_count or pdf_count or puladas_docs)
            if erros_rotas and not teve_resultado:
                item.status = StatusEmpresaCaptura.ERRO.value
                msg_erro = " | ".join(erros_rotas[:4])
                if len(erros_rotas) > 4:
                    msg_erro += f" (+{len(erros_rotas) - 4} rota(s))"
                item.mensagem = humanizar_erro_captura(msg_erro)
                db.commit()
                self._atualizar_job(db, job_id, empresas_concluidas=1, total_erros=1)
                self._broadcast(self._status_payload(db, job_id))
                return

            item.status = StatusEmpresaCaptura.CONCLUIDA.value
            if xml_count:
                item.mensagem = f"{xml_count} XML(s) salvos"
                if job.competencia:
                    item.mensagem += (
                        f" — {na_competencia_novos} na competência {job.competencia}"
                    )
                if pdf_count:
                    item.mensagem += f", {pdf_count} PDF(s)"
            elif pdf_count:
                item.mensagem = f"{pdf_count} PDF(s) gerados"
            elif puladas_docs:
                item.mensagem = f"{puladas_docs} nota(s) já existente(s)"
                if job.competencia and na_competencia_puladas:
                    item.mensagem += (
                        f" — {na_competencia_puladas} na competência {job.competencia}"
                    )
            else:
                if nfe_nacional_bloqueada and captura_nfe_nacional_selecionada(tipos):
                    item.mensagem = mensagem_aguardando_nfe_nacional(empresa)
                else:
                    item.mensagem = montar_dicas_sem_documentos(
                        empresa,
                        tipos,
                        job.competencia,
                        resumos_sefaz,
                    )
                    resumo_sefaz = formatar_resumo_sefaz(resumos_sefaz)
                    if resumo_sefaz:
                        item.mensagem += f" SEFAZ: {resumo_sefaz}."
            if erros_rotas and teve_resultado:
                avisos = " | ".join(erros_rotas[:3])
                if len(erros_rotas) > 3:
                    avisos += f" (+{len(erros_rotas) - 3})"
                item.mensagem += f" — avisos: {avisos}"
            publicar_progresso(forcar=True)

            self._atualizar_job(
                db,
                job_id,
                empresas_concluidas=1,
                total_notas=xml_count,
                total_xml=xml_count,
                total_pdf=pdf_count,
                total_puladas=puladas_docs,
            )
            self._broadcast(self._status_payload(db, job_id))
        except Exception as exc:
            logger.exception("Erro ao processar empresa (item %s)", item_id)
            db.rollback()
            item = db.query(CapturaEmpresaItem).filter_by(id=item_id).first()
            if item and item.status in _STATUS_PENDENTES:
                item.status = StatusEmpresaCaptura.ERRO.value
                item.mensagem = humanizar_erro_captura(f"Erro inesperado na captura: {exc}")
                db.commit()
                self._atualizar_job(db, job_id, empresas_concluidas=1, total_erros=1)
                self._broadcast(self._status_payload(db, job_id))
        finally:
            db.close()


engine = CapturaEngine()
