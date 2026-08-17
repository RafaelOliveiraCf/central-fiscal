"""Persistência unificada de XML + PDF para todas as rotas de captura."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from app.config import DOCUMENTOS_FISCAIS_DIR
from app.models.captura import DocumentoFiscal, TipoDocumento
from app.services.captura.pdf import gerar_pdf
from app.services.captura.storage import caminho_relativo, salvar_pdf, salvar_xml_e_pdf
from app.services.captura.utils import (
    DocumentoBaixado,
    classificar_papel_documento,
    competencia_do_documento,
    tipo_fiscal_por_chave,
)

if TYPE_CHECKING:
    from app.models.empresa import Empresa

TIPOS_COM_PDF = frozenset({
    TipoDocumento.NFSE.value,
    TipoDocumento.NFE.value,
    TipoDocumento.NFCE.value,
    TipoDocumento.CTE.value,
})

_TIPOS_JOB_PARA_STORAGE = {
    TipoDocumento.NFSE_PANAMBI.value: TipoDocumento.NFSE.value,
    TipoDocumento.NFE_NACIONAL.value: TipoDocumento.NFE.value,
    TipoDocumento.NFE_RS.value: TipoDocumento.NFE.value,
    TipoDocumento.NFE_SC.value: TipoDocumento.NFE.value,
}


def caminho_pdf_esperado_de_xml(caminho_xml_rel: str) -> str:
    """PDF deve ficar no mesmo ano/mês/modelo/papel do XML."""
    texto = (caminho_xml_rel or "").replace("/", "\\")
    return (
        texto.replace("\\xml\\", "\\pdf\\")
        .rsplit(".xml", 1)[0]
        + ".pdf"
    )


def pdf_alinhado_com_xml(registro: DocumentoFiscal) -> bool:
    if not registro.caminho_xml:
        return False
    esperado = caminho_pdf_esperado_de_xml(registro.caminho_xml)
    if registro.caminho_pdf != esperado:
        return False
    return pdf_no_disco(esperado)


def _remover_arquivo_relativo(caminho_rel: str | None) -> None:
    if not caminho_rel:
        return
    try:
        (DOCUMENTOS_FISCAIS_DIR / caminho_rel).unlink(missing_ok=True)
    except OSError:
        pass


def tipos_pdf_do_job(tipos: list[str]) -> list[str]:
    """Tipos de documento que devem ter PDF ao final do job."""
    resultado: list[str] = []
    for tipo in tipos:
        armazenado = _TIPOS_JOB_PARA_STORAGE.get(tipo, tipo)
        if armazenado in TIPOS_COM_PDF and armazenado not in resultado:
            resultado.append(armazenado)
        if (
            armazenado == TipoDocumento.NFE.value
            and TipoDocumento.NFCE.value not in resultado
        ):
            resultado.append(TipoDocumento.NFCE.value)
    return resultado


def pdf_no_disco(caminho_rel: str | None) -> bool:
    return bool(caminho_rel) and (DOCUMENTOS_FISCAIS_DIR / caminho_rel).is_file()


def documento_para_pdf(doc: DocumentoBaixado) -> DocumentoBaixado:
    """Normaliza tipo (NF-e vs NFC-e) antes da geração do PDF."""
    tipo_doc = tipo_fiscal_por_chave(doc.chave_acesso, doc.tipo)
    if tipo_doc == doc.tipo:
        return doc
    return DocumentoBaixado(
        tipo=tipo_doc,
        chave_acesso=doc.chave_acesso,
        xml_bytes=doc.xml_bytes,
        data_emissao=doc.data_emissao,
        numero=doc.numero,
        nsu=doc.nsu,
        pdf_bytes=doc.pdf_bytes,
    )


def gerar_pdf_com_retry(
    doc: DocumentoBaixado,
    *,
    thumbprint: str | None = None,
    emit_nome: str = "",
) -> bytes | None:
    if doc.pdf_bytes:
        return doc.pdf_bytes
    doc_pdf = documento_para_pdf(doc)
    if doc_pdf.tipo not in TIPOS_COM_PDF:
        return None
    for tentativa in range(2):
        pdf_bytes = gerar_pdf(
            doc_pdf,
            thumbprint=thumbprint,
            emit_nome=emit_nome,
        )
        if pdf_bytes:
            return pdf_bytes
        if tentativa == 0:
            time.sleep(0.5)
    return None


@dataclass
class ResultadoPersistencia:
    registro: DocumentoFiscal
    criado: bool
    pdf_gerado: bool
    competencia: str


def persistir_documento_capturado(
    db,
    empresa: Empresa,
    doc: DocumentoBaixado,
    *,
    competencia_fallback: str | None = None,
    job_id: int | None = None,
    thumbprint: str | None = None,
    existente: DocumentoFiscal | None = None,
    incluir_pdf: bool = True,
) -> ResultadoPersistencia:
    """Salva XML/PDF no disco e cria ou atualiza o registro no banco."""
    tipo_doc = tipo_fiscal_por_chave(doc.chave_acesso, doc.tipo)
    papel = classificar_papel_documento(doc.xml_bytes, tipo_doc, empresa.cnpj)
    competencia = (
        competencia_do_documento(
            tipo_doc, doc.xml_bytes, doc.data_emissao, doc.chave_acesso
        )
        or competencia_fallback
    )
    if not competencia:
        raise ValueError(
            f"Competência não identificada para {doc.chave_acesso[:16]}…"
        )

    pdf_bytes = gerar_pdf_com_retry(
        doc,
        thumbprint=thumbprint,
        emit_nome=empresa.razao_social,
    ) if incluir_pdf else doc.pdf_bytes

    caminho_xml, caminho_pdf = salvar_xml_e_pdf(
        empresa.razao_social,
        competencia,
        doc.chave_acesso,
        doc.xml_bytes,
        pdf_bytes,
        papel,
        tipo_doc,
    )

    pdf_relativo = caminho_relativo(caminho_pdf) if caminho_pdf else None
    if existente and existente.caminho_pdf and existente.caminho_pdf != pdf_relativo:
        _remover_arquivo_relativo(existente.caminho_pdf)

    criado = existente is None
    if existente:
        registro = existente
        if job_id is not None:
            registro.job_id = job_id
        registro.tipo = tipo_doc
        registro.papel = papel
        registro.competencia = competencia
        registro.numero = doc.numero
        registro.data_emissao = doc.data_emissao
        registro.caminho_xml = caminho_relativo(caminho_xml)
        registro.caminho_pdf = (
            caminho_relativo(caminho_pdf) if caminho_pdf else None
        )
    else:
        db.add(
            registro := DocumentoFiscal(
                empresa_id=empresa.id,
                job_id=job_id,
                tipo=tipo_doc,
                papel=papel,
                chave_acesso=doc.chave_acesso,
                competencia=competencia,
                numero=doc.numero,
                data_emissao=doc.data_emissao,
                caminho_xml=caminho_relativo(caminho_xml),
                caminho_pdf=(
                    caminho_relativo(caminho_pdf) if caminho_pdf else None
                ),
            )
        )

    return ResultadoPersistencia(
        registro=registro,
        criado=criado,
        pdf_gerado=bool(pdf_bytes and caminho_pdf),
        competencia=competencia,
    )


def gerar_pdf_para_registro(
    registro: DocumentoFiscal,
    empresa: Empresa,
    xml_bytes: bytes,
    *,
    thumbprint: str | None = None,
) -> bool:
    """Gera ou realinha PDF ao lado do XML no disco."""
    return realinhar_pdf_registro(
        registro,
        empresa,
        xml_bytes=xml_bytes,
        thumbprint=thumbprint,
    )


def realinhar_pdf_registro(
    registro: DocumentoFiscal,
    empresa: Empresa,
    *,
    xml_bytes: bytes | None = None,
    thumbprint: str | None = None,
) -> bool:
    """Move ou gera PDF na pasta correta (mesmo mês/modelo do XML)."""
    if registro.tipo not in TIPOS_COM_PDF or not registro.caminho_xml:
        return False
    if pdf_alinhado_com_xml(registro):
        return False

    if xml_bytes is None:
        xml_path = DOCUMENTOS_FISCAIS_DIR / registro.caminho_xml
        if not xml_path.is_file():
            return False
        xml_bytes = xml_path.read_bytes()

    pdf_bytes: bytes | None = None
    if registro.caminho_pdf and pdf_no_disco(registro.caminho_pdf):
        try:
            pdf_bytes = (DOCUMENTOS_FISCAIS_DIR / registro.caminho_pdf).read_bytes()
        except OSError:
            pdf_bytes = None

    if not pdf_bytes:
        doc = DocumentoBaixado(
            tipo=registro.tipo,
            chave_acesso=registro.chave_acesso,
            xml_bytes=xml_bytes,
            data_emissao=registro.data_emissao,
            numero=registro.numero,
        )
        pdf_bytes = gerar_pdf_com_retry(
            doc,
            thumbprint=thumbprint or empresa.certificado_thumbprint,
            emit_nome=empresa.razao_social,
        )
    if not pdf_bytes or not registro.competencia:
        return False

    antigo = registro.caminho_pdf
    caminho_pdf = salvar_pdf(
        empresa.razao_social,
        registro.competencia,
        registro.chave_acesso,
        pdf_bytes,
        registro.papel,
        registro.tipo,
    )
    registro.caminho_pdf = caminho_relativo(caminho_pdf)
    if antigo and antigo != registro.caminho_pdf:
        _remover_arquivo_relativo(antigo)
    return True
