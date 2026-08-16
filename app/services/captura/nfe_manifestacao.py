"""Manifestação do destinatário NF-e — Ciência da Operação (210210)."""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from lxml import etree

from app.config import (
    CAPTURA_NFE_INTERVALO_CIENCIA,
    CAPTURA_RETRY_BACKOFF,
    NFE_RECEPCAO_EVENTO_URL,
    NFE_TP_AMB,
)
from app.services.certificados.mtls import CertificadoMtlsError
from app.services.certificados.xml_assinatura import assinar_elemento_nfe

NFE_EVENTO_SOAP_ACTION = (
    "http://www.portalfiscal.inf.br/nfe/wsdl/NFeRecepcaoEvento4/nfeRecepcaoEvento"
)
TP_EVENTO_CIENCIA = "210210"
CSTAT_EVENTO_OK = frozenset({"135", "573", "128"})


@dataclass
class ResultadoCiencia:
    chave: str
    sucesso: bool
    cstat: str
    motivo: str


def _cnpj_limpo(cnpj: str) -> str:
    return re.sub(r"\D", "", cnpj or "")


def _id_inf_evento(chave: str, n_seq: int = 1) -> str:
    return f"ID{TP_EVENTO_CIENCIA}{chave}{n_seq:02d}"


def _dh_evento_brasil() -> str:
    tz = timezone(timedelta(hours=-3))
    return datetime.now(tz).isoformat(timespec="seconds")


def montar_xml_ciencia(cnpj: str, chave: str, id_lote: int | None = None) -> tuple[str, str]:
    """Retorna (reference_id, xml_evento_sem_assinatura)."""
    chave = (chave or "").strip()
    if len(chave) != 44 or not chave.isdigit():
        raise CertificadoMtlsError(f"Chave NF-e inválida para ciência: {chave!r}")

    cnpj_digits = _cnpj_limpo(cnpj)
    if len(cnpj_digits) != 14:
        raise CertificadoMtlsError("CNPJ inválido para evento de ciência.")

    ref_id = _id_inf_evento(chave)
    lote = str(id_lote or int(time.time()) % 999_999_999)

    xml = (
        f'<evento versao="1.00" xmlns="http://www.portalfiscal.inf.br/nfe">'
        f'<infEvento Id="{ref_id}">'
        f"<cOrgao>91</cOrgao>"
        f"<tpAmb>{NFE_TP_AMB}</tpAmb>"
        f"<CNPJ>{cnpj_digits}</CNPJ>"
        f"<chNFe>{chave}</chNFe>"
        f"<dhEvento>{_dh_evento_brasil()}</dhEvento>"
        f"<tpEvento>{TP_EVENTO_CIENCIA}</tpEvento>"
        f"<nSeqEvento>1</nSeqEvento>"
        f"<verEvento>1.00</verEvento>"
        f'<detEvento versao="1.00">'
        f"<descEvento>Ciencia da Operacao</descEvento>"
        f"</detEvento>"
        f"</infEvento>"
        f"</evento>"
    )
    return ref_id, xml


def _montar_envelope_soap(env_evento_xml: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soap12:Envelope xmlns:soap12="http://www.w3.org/2003/05/soap-envelope">'
        "<soap12:Body>"
        '<nfeRecepcaoEvento xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeRecepcaoEvento4">'
        f"<nfeDadosMsg>{env_evento_xml}</nfeDadosMsg>"
        "</nfeRecepcaoEvento>"
        "</soap12:Body></soap12:Envelope>"
    )


def _headers_soap() -> dict[str, str]:
    return {
        "Content-Type": (
            f'application/soap+xml; charset=utf-8; action="{NFE_EVENTO_SOAP_ACTION}"'
        ),
    }


def _parse_retorno_evento(soap_xml: str) -> tuple[str, str]:
    cstat = ""
    motivo = ""
    try:
        root = ET.fromstring(soap_xml)
    except ET.ParseError:
        return "", "Resposta inválida da SEFAZ (evento)"

    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag == "cStat" and elem.text:
            valor = elem.text.strip()
            if not cstat or valor in CSTAT_EVENTO_OK:
                cstat = valor
        elif tag == "xMotivo" and elem.text and not motivo:
            motivo = elem.text.strip()
    return cstat, motivo


def enviar_ciencia_operacao(
    client,
    thumbprint: str,
    cnpj: str,
    chave: str,
    on_progress: Callable[[str], None] | None = None,
) -> ResultadoCiencia:
    """Registra Ciência da Operação (210210) na SEFAZ."""
    ref_id, evento_xml = montar_xml_ciencia(cnpj, chave)
    evento_root = etree.fromstring(evento_xml.encode("utf-8"))
    evento_assinado = assinar_elemento_nfe(evento_root, thumbprint, ref_id)
    evento_assinado_str = evento_assinado.decode("utf-8")

    env_evento = (
        f'<envEvento versao="1.00" xmlns="http://www.portalfiscal.inf.br/nfe">'
        f"<idLote>{int(time.time()) % 999_999_999}</idLote>"
        f"{evento_assinado_str.split('?>', 1)[-1].strip()}"
        f"</envEvento>"
    )
    envelope = _montar_envelope_soap(env_evento)
    headers = _headers_soap()

    if on_progress:
        on_progress(f"Registrando ciência NF-e {chave[:8]}…")

    for tentativa, espera in enumerate(CAPTURA_RETRY_BACKOFF, start=1):
        try:
            response = client.post(
                NFE_RECEPCAO_EVENTO_URL,
                content=envelope.encode("utf-8"),
                headers=headers,
            )
            response.raise_for_status()
            break
        except Exception as exc:
            if tentativa == len(CAPTURA_RETRY_BACKOFF):
                return ResultadoCiencia(
                    chave=chave,
                    sucesso=False,
                    cstat="",
                    motivo=f"Falha ao enviar ciência: {exc}",
                )
            time.sleep(espera)

    cstat, motivo = _parse_retorno_evento(response.text)
    sucesso = cstat in CSTAT_EVENTO_OK
    return ResultadoCiencia(chave=chave, sucesso=sucesso, cstat=cstat, motivo=motivo)
