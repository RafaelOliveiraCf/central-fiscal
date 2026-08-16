"""Geração de PDFs — DANFSe / DANFe / DACTe local a partir do XML."""

from __future__ import annotations

import logging
import re
from io import BytesIO

from app.models.captura import TipoDocumento
from app.services.captura.utils import DocumentoBaixado
from app.services.captura.utils import eh_xml_nfse_panambi
from app.services.captura.adn_client import baixar_danfse
from app.services.captura.pdf.panambi import (
    _parse_nfse_panambi,
    gerar_pdf_nfse_panambi,
)

logger = logging.getLogger(__name__)


def _sanitizar_xml_nfse_para_pdf(xml_content: str) -> str:
    """
    Remove blocos IBSCBS incompletos que impedem o parser do pynfse-nacional.

    Alguns XMLs do ADN trazem RTC/IBS-CBS sem cIndOp preenchido.
    """
    if "<IBSCBS>" not in xml_content:
        return xml_content
    return re.sub(r"<IBSCBS>.*?</IBSCBS>", "", xml_content, flags=re.DOTALL)


def _gerar_pdf_nfse_local(xml_bytes: bytes) -> bytes | None:
    try:
        from app.services.captura.pdf.nfse_nacional import gerar_danfse_nacional
    except ImportError:
        logger.warning(
            'pynfse-nacional[pdf] não instalado — instale com: pip install "pynfse-nacional[pdf]"'
        )
        return None

    xml_content = xml_bytes.decode("utf-8")
    tentativas = (xml_content, _sanitizar_xml_nfse_para_pdf(xml_content))
    vistos: set[str] = set()

    for content in tentativas:
        if content in vistos:
            continue
        vistos.add(content)
        try:
            pdf_bytes = gerar_danfse_nacional(content)
            if pdf_bytes and pdf_bytes.lstrip(b"\xef\xbb\xbf").startswith(b"%PDF"):
                return pdf_bytes
        except Exception as exc:
            logger.debug("Falha ao gerar DANFSe local: %s", exc)
    return None


def _gerar_pdf_nfe_local(xml_bytes: bytes) -> bytes | None:
    try:
        from brazilfiscalreport.danfe import Danfe
    except ImportError:
        logger.warning(
            "brazilfiscalreport não instalado — instale com: pip install brazilfiscalreport"
        )
        return None

    try:
        xml_content = xml_bytes.decode("utf-8")
        danfe = Danfe(xml=xml_content)
        buffer = BytesIO()
        danfe.output(buffer)
        pdf_bytes = buffer.getvalue()
        if pdf_bytes.lstrip(b"\xef\xbb\xbf").startswith(b"%PDF"):
            return pdf_bytes
    except Exception as exc:
        logger.warning("Falha ao gerar DANFe local: %s", exc)
    return None


def _gerar_pdf_cte_local(xml_bytes: bytes) -> bytes | None:
    try:
        from brazilfiscalreport.dacte import Dacte
    except ImportError:
        logger.warning(
            "brazilfiscalreport não instalado — instale com: pip install brazilfiscalreport"
        )
        return None

    try:
        xml_content = xml_bytes.decode("utf-8")
        dacte = Dacte(xml=xml_content)
        buffer = BytesIO()
        dacte.output(buffer)
        pdf_bytes = buffer.getvalue()
        if pdf_bytes.lstrip(b"\xef\xbb\xbf").startswith(b"%PDF"):
            return pdf_bytes
    except Exception as exc:
        logger.warning("Falha ao gerar DACTe local: %s", exc)
    return None


def gerar_pdf(
    documento: DocumentoBaixado,
    *,
    thumbprint: str | None = None,
    emit_nome: str = "",
) -> bytes | None:
    """
    Gera PDF para o documento.

    NFSe: geração local via pynfse-nacional (API ADN /danfse suspensa desde 07/2026).
    NFe: geração local via brazilfiscalreport (DANFe).
    CTe: geração local via brazilfiscalreport (DACTe).
    """
    if documento.tipo == TipoDocumento.NFSE.value:
        if eh_xml_nfse_panambi(documento.xml_bytes):
            dados_panambi = _parse_nfse_panambi(documento.xml_bytes)
            chave_nacional = dados_panambi.chave_nacional if dados_panambi else ""
            if chave_nacional and thumbprint:
                pdf_adn = baixar_danfse(chave_nacional, thumbprint, max_retries=2)
                if pdf_adn:
                    return pdf_adn
            return gerar_pdf_nfse_panambi(documento.xml_bytes, emit_nome=emit_nome)
        return _gerar_pdf_nfse_local(documento.xml_bytes)
    if documento.tipo in (TipoDocumento.NFE.value, TipoDocumento.NFCE.value):
        return _gerar_pdf_nfe_local(documento.xml_bytes)
    if documento.tipo == TipoDocumento.CTE.value:
        return _gerar_pdf_cte_local(documento.xml_bytes)
    return None
