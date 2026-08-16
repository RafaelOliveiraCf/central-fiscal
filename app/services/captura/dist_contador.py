"""Utilitários compartilhados — rotas RS/SC contador (SOAP DistDFe estadual)."""

from __future__ import annotations

import base64
import gzip
import re
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass

from app.services.certificados.mtls import CertificadoMtlsError


class ContadorNaoAutorizadoError(CertificadoMtlsError):
    """Contador sem vínculo na SEFAZ para o CNPJ da empresa (cStat 8002)."""


VER_APLIC = "CentralFiscal 1.0"
CLIENT_VERSION = "appcliente 2.5"


@dataclass
class LoteDistContador:
    cstat: str
    motivo: str
    docs: list[bytes]
    ult_nsu: str
    ult_nsu_ret: str
    max_nsu: str
    qt_dfe_ret: int


def normalizar_nsu(valor: str) -> str:
    digitos = re.sub(r"\D", "", valor or "")
    if not digitos:
        return "0" * 15
    return digitos.zfill(15)[-15:]


def proximo_nsu_contador(lote: LoteDistContador) -> str:
    return normalizar_nsu(lote.ult_nsu_ret or lote.ult_nsu)


def decodificar_doczip(comprimido: bytes) -> bytes:
    if len(comprimido) >= 2 and comprimido[:2] == b"\x1f\x8b":
        return gzip.decompress(comprimido)
    if comprimido[:1] == b"\x78":
        return zlib.decompress(comprimido)
    if comprimido.lstrip().startswith((b"<?xml", b"<")):
        return comprimido
    try:
        return zlib.decompress(comprimido, -zlib.MAX_WBITS)
    except zlib.error:
        return comprimido


def montar_envelope_soap11(
    *,
    namespace: str,
    operacao: str,
    business_xml: str,
    parametro: str | None = "pXml",
) -> str:
    """Envelope SOAP 1.1 com XML de negócio embutido no parâmetro (sem CDATA)."""
    if parametro:
        corpo_operacao = (
            f"<svc:{operacao}>"
            f"<svc:{parametro}>{business_xml}</svc:{parametro}>"
            f"</svc:{operacao}>"
        )
    else:
        corpo_operacao = f"<svc:{operacao}>{business_xml}</svc:{operacao}>"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" '
        f'xmlns:svc="{namespace}">'
        "<soap:Body>"
        f"{corpo_operacao}"
        "</soap:Body></soap:Envelope>"
    )


def headers_soap11(soap_action: str) -> dict[str, str]:
    return {
        "Content-Type": "text/xml; charset=utf-8",
        "SOAPAction": f'"{soap_action}"',
    }


def _texto_tag(elem: ET.Element, tag: str) -> str:
    for filho in elem.iter():
        if filho.tag.split("}")[-1] == tag and filho.text:
            return filho.text.strip()
    return ""


def _extrair_nfe_de_dist_item(item: ET.Element) -> bytes | None:
    """Extrai nfeProc/procNFe de distNFeSC / distNFCeSC (formato SEF-SC)."""
    for child in item:
        tag = child.tag.split("}")[-1]
        if tag in ("nfeProc", "procNFe"):
            return ET.tostring(child, encoding="utf-8")
    amostra = ET.tostring(item, encoding="utf-8")
    if b"nfeProc" in amostra or b"procNFe" in amostra or b"<NFe" in amostra:
        return amostra
    return None


def _extrair_docs_lote_dist_comp(soap_root: ET.Element) -> list[bytes]:
    """
    SEF-SC (NFe/NFC-e) retorna DF-es em loteDistComp (gzip+base64),
    não em docZip como a SEFAZ-RS.
    """
    docs: list[bytes] = []
    for elem in soap_root.iter():
        if elem.tag.split("}")[-1] != "loteDistComp" or not elem.text:
            continue
        try:
            comprimido = base64.b64decode(elem.text.strip())
            xml_lote = decodificar_doczip(comprimido)
            lote_root = ET.fromstring(xml_lote)
        except (ET.ParseError, OSError, ValueError):
            continue
        for item in lote_root:
            tag = item.tag.split("}")[-1]
            if tag in ("distNFeSC", "distNFCeSC", "distNFeRS"):
                nfe = _extrair_nfe_de_dist_item(item)
                if nfe:
                    docs.append(nfe)
    return docs


def parse_resposta_dist(soap_xml: str) -> LoteDistContador:
    docs: list[bytes] = []
    cstat = ""
    motivo = ""
    ult_nsu = ""
    ult_nsu_ret = ""
    max_nsu = ""
    qt_dfe_ret = 0

    try:
        root = ET.fromstring(soap_xml)
    except ET.ParseError:
        return LoteDistContador("", "Resposta inválida da SEFAZ", docs, "", "", "", 0)

    no_distribuicao = None
    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag in ("retDistNFeRS", "retDistNFeSC", "retDistNFCeSC", "retDistDFeInt"):
            no_distribuicao = elem
            break

    if no_distribuicao is not None:
        cstat = _texto_tag(no_distribuicao, "cStat")
        motivo = _texto_tag(no_distribuicao, "xMotivo")
        ult_nsu = _texto_tag(no_distribuicao, "ultNuNSU") or _texto_tag(no_distribuicao, "ultNSU")
        ult_nsu_ret = (
            _texto_tag(no_distribuicao, "ultNuNSURet")
            or _texto_tag(no_distribuicao, "ultNSURet")
            or ult_nsu
        )
        max_nsu = _texto_tag(no_distribuicao, "maxNSU") or ult_nsu
        qt_txt = _texto_tag(no_distribuicao, "qtDfeRet")
        if qt_txt.isdigit():
            qt_dfe_ret = int(qt_txt)

    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag == "cStat" and not cstat and elem.text:
            cstat = elem.text.strip()
        elif tag == "xMotivo" and not motivo and elem.text:
            motivo = elem.text.strip()
        elif tag == "docZip" and elem.text:
            comprimido = base64.b64decode(elem.text.strip())
            docs.append(decodificar_doczip(comprimido))

    docs.extend(_extrair_docs_lote_dist_comp(root))

    if not ult_nsu:
        m = re.search(r"<ultNuNSU>(\d+)</ultNuNSU>", soap_xml)
        if not m:
            m = re.search(r"<ultNSU>(\d+)</ultNSU>", soap_xml)
        ult_nsu = m.group(1) if m else ""
    if not ult_nsu_ret:
        m = re.search(r"<ultNuNSURet>(\d+)</ultNuNSURet>", soap_xml)
        ult_nsu_ret = m.group(1) if m else ult_nsu
    if not max_nsu:
        m = re.search(r"<maxNSU>(\d+)</maxNSU>", soap_xml)
        max_nsu = m.group(1) if m else ult_nsu

    return LoteDistContador(
        cstat,
        motivo,
        docs,
        normalizar_nsu(ult_nsu),
        normalizar_nsu(ult_nsu_ret),
        normalizar_nsu(max_nsu),
        qt_dfe_ret,
    )


def erro_cstat_8002(uf: str, motivo: str) -> ContadorNaoAutorizadoError:
    return ContadorNaoAutorizadoError(
        f"SEFAZ {uf} [8002]: autorização do contador pendente. "
        "Verifique cadastro na Receita Estadual e permissão e-CAC "
        "'NF-e - Download XML para Contabilistas'. "
        f"{motivo or ''}".strip()
    )


def tratar_cstat_rs(lote: LoteDistContador, ult_nsu: str) -> str:
    if lote.cstat in ("137", "138", "118"):
        prox = int(proximo_nsu_contador(lote) or "0")
        atual = int(ult_nsu or "0")
        if lote.docs or lote.qt_dfe_ret or prox > atual:
            return "continuar"
        return "parar"
    if lote.cstat == "8002":
        raise erro_cstat_8002("RS", lote.motivo)
    if lote.cstat == "657":
        raise CertificadoMtlsError(
            "SEFAZ RS [657]: bloqueio temporário — aguarde e tente novamente. "
            f"{lote.motivo or ''}".strip()
        )
    if lote.cstat == "656":
        raise CertificadoMtlsError(
            "SEFAZ RS [656]: consumo indevido — aguarde cerca de 1 hora. "
            f"NSU {ult_nsu}. {lote.motivo or ''}".strip()
        )
    if lote.cstat in ("", "117"):
        return "parar"
    raise CertificadoMtlsError(
        f"SEFAZ RS [{lote.cstat}]: {lote.motivo or 'erro desconhecido'}"
    )


def tratar_cstat_sc(lote: LoteDistContador, ult_nsu: str) -> str:
    if lote.cstat in ("137", "138", "118"):
        return "continuar" if lote.docs or lote.qt_dfe_ret else "parar"
    if lote.cstat == "117":
        return "parar"
    if lote.cstat == "8002":
        raise erro_cstat_8002("SC", lote.motivo)
    if lote.cstat in ("656", "657"):
        if lote.docs:
            return "parar"
        raise CertificadoMtlsError(
            f"SEFAZ SC [{lote.cstat}]: aguarde antes de nova consulta. "
            f"NSU {ult_nsu}. {lote.motivo or ''}".strip()
        )
    if not lote.cstat:
        return "parar"
    raise CertificadoMtlsError(
        f"SEFAZ SC [{lote.cstat}]: {lote.motivo or 'erro desconhecido'}"
    )


def tem_mais_lotes_rs(lote: LoteDistContador, ult_nsu_atual: str) -> bool:
    prox = proximo_nsu_contador(lote)
    if int(prox) > int(ult_nsu_atual or "0"):
        return True
    if lote.max_nsu and int(prox) < int(lote.max_nsu):
        return True
    return lote.qt_dfe_ret > 0


def tem_mais_lotes_sc(lote: LoteDistContador, ult_nsu_atual: str) -> bool:
    prox = proximo_nsu_contador(lote)
    return lote.qt_dfe_ret > 0 and int(prox) > int(ult_nsu_atual or "0")
