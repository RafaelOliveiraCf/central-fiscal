"""Captura CTe via CTeDistribuicaoDFe (Ambiente Nacional)."""

from __future__ import annotations

import base64
import gzip
import re
import time
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass
from typing import Callable

from sqlalchemy.orm import Session

from app.config import (
    CAPTURA_CTE_INTERVALO_LOTES,
    CAPTURA_NFE_MAX_LOTES,
    CAPTURA_RETRY_BACKOFF,
    CTE_DIST_DFE_URL,
    NFE_TP_AMB,
)
from app.models.captura import NsuControle, TipoDocumento
from app.models.empresa import Empresa
from app.services.captura.utils import (
    DocumentoBaixado,
    codigo_uf_ibge,
    competencia_de_data,
    eh_xml_cte_completo,
    extrair_chave_cte,
    extrair_data_emissao_cte,
    extrair_numero_cte,
)
from app.services.certificados.mtls import CertificadoMtlsError, cliente_mtls

NS_CTE = "http://www.portalfiscal.inf.br/cte"
NS_CTE_WSDL = "http://www.portalfiscal.inf.br/cte/wsdl/CTeDistribuicaoDFe"
CTE_SOAP_ACTION = f"{NS_CTE_WSDL}/cteDistDFeInteresse"


@dataclass
class _LoteDistDFe:
    cstat: str
    motivo: str
    docs: list[bytes]
    ult_nsu: str
    max_nsu: str


def _obter_nsu(db: Session, empresa_id: int) -> str:
    registro = (
        db.query(NsuControle)
        .filter_by(empresa_id=empresa_id, tipo_documento=TipoDocumento.CTE.value)
        .first()
    )
    if registro:
        return registro.ultimo_nsu.zfill(15)
    return "0".zfill(15)


def _salvar_nsu(db: Session, empresa_id: int, ultimo_nsu: str) -> str:
    valor = str(ultimo_nsu).zfill(15)
    registro = (
        db.query(NsuControle)
        .filter_by(empresa_id=empresa_id, tipo_documento=TipoDocumento.CTE.value)
        .first()
    )
    if registro:
        registro.ultimo_nsu = valor
    else:
        db.add(
            NsuControle(
                empresa_id=empresa_id,
                tipo_documento=TipoDocumento.CTE.value,
                ultimo_nsu=valor,
            )
        )
    db.commit()
    return valor


def _nsu_zerado(ult_nsu: str) -> bool:
    return not ult_nsu or set(ult_nsu) <= {"0"}


def _decodificar_doczip(comprimido: bytes) -> bytes:
    """GZip, zlib ou XML bruto (compatível com CTeDownloader)."""
    if len(comprimido) >= 2 and comprimido[:2] == b"\x1f\x8b":
        return gzip.decompress(comprimido)
    if comprimido[:1] == b"\x78":
        return zlib.decompress(comprimido)
    if comprimido.lstrip().startswith(b"<?xml") or comprimido.lstrip().startswith(b"<"):
        return comprimido
    try:
        return zlib.decompress(comprimido, -zlib.MAX_WBITS)
    except zlib.error:
        return comprimido


def _montar_envelope(cnpj: str, ult_nsu: str, cuf: str | None) -> str:
    cnpj_limpo = re.sub(r"\D", "", cnpj)
    cuf_autor = f"<cUFAutor>{cuf}</cUFAutor>" if cuf else ""
    dist = (
        f'<distDFeInt versao="1.00" xmlns="{NS_CTE}">'
        f"<tpAmb>{NFE_TP_AMB}</tpAmb>"
        f"{cuf_autor}"
        f"<CNPJ>{cnpj_limpo}</CNPJ>"
        f"<distNSU><ultNSU>{ult_nsu.zfill(15)}</ultNSU></distNSU>"
        "</distDFeInt>"
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soap12:Envelope xmlns:soap12="http://www.w3.org/2003/05/soap-envelope">'
        "<soap12:Body>"
        f'<cteDistDFeInteresse xmlns="{NS_CTE_WSDL}">'
        f'<cteDadosMsg xmlns="{NS_CTE_WSDL}">{dist}</cteDadosMsg>'
        "</cteDistDFeInteresse>"
        "</soap12:Body></soap12:Envelope>"
    )


def _headers_soap() -> dict[str, str]:
    return {
        "Content-Type": (
            f'application/soap+xml; charset=utf-8; action="{CTE_SOAP_ACTION}"'
        ),
    }


def _parse_resposta(soap_xml: str) -> _LoteDistDFe:
    docs: list[bytes] = []
    cstat = ""
    motivo = ""

    try:
        root = ET.fromstring(soap_xml)
    except ET.ParseError:
        return _LoteDistDFe("", "Resposta inválida da SEFAZ", docs, "", "")

    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag == "cStat" and elem.text:
            cstat = elem.text.strip()
        elif tag == "xMotivo" and elem.text:
            motivo = elem.text.strip()
        elif tag == "docZip" and elem.text:
            comprimido = base64.b64decode(elem.text.strip())
            docs.append(_decodificar_doczip(comprimido))

    ult_nsu_match = re.search(r"<ultNSU>(\d+)</ultNSU>", soap_xml)
    max_nsu_match = re.search(r"<maxNSU>(\d+)</maxNSU>", soap_xml)
    ult_nsu = ult_nsu_match.group(1) if ult_nsu_match else ""
    max_nsu = max_nsu_match.group(1) if max_nsu_match else ult_nsu

    return _LoteDistDFe(cstat, motivo, docs, ult_nsu, max_nsu)


def _consultar_distdfe(
    client,
    cnpj: str,
    ult_nsu: str,
    cuf: str | None,
    headers: dict[str, str],
    on_progress: Callable[[str], None] | None = None,
) -> _LoteDistDFe:
    if on_progress:
        on_progress(f"Consultando CTe NSU {ult_nsu}…")
    envelope = _montar_envelope(cnpj, ult_nsu, cuf)
    for tentativa, espera in enumerate(CAPTURA_RETRY_BACKOFF, start=1):
        try:
            response = client.post(
                CTE_DIST_DFE_URL,
                content=envelope.encode("utf-8"),
                headers=headers,
            )
            response.raise_for_status()
            break
        except Exception as exc:
            if tentativa == len(CAPTURA_RETRY_BACKOFF):
                raise CertificadoMtlsError(f"Falha ao consultar CTe: {exc}") from exc
            time.sleep(espera)
    return _parse_resposta(response.text)


def _erro_cstat_656(ult_nsu: str, motivo: str) -> CertificadoMtlsError:
    return CertificadoMtlsError(
        "SEFAZ CTe: consumo indevido — aguarde cerca de 1 hora antes de nova consulta. "
        f"NSU atualizado para {ult_nsu}. {motivo or ''}".strip()
    )


def _sincronizar_nsu_inicial(
    db: Session,
    empresa_id: int,
    client,
    cnpj: str,
    cuf: str | None,
    ult_nsu: str,
    headers: dict[str, str],
    on_progress: Callable[[str], None] | None = None,
) -> tuple[str, _LoteDistDFe | None]:
    if not _nsu_zerado(ult_nsu):
        return ult_nsu, None

    if on_progress:
        on_progress("Sincronizando NSU CTe com a SEFAZ…")

    sync = _consultar_distdfe(client, cnpj, ult_nsu, cuf, headers, on_progress)
    if sync.ult_nsu:
        ult_nsu = _salvar_nsu(db, empresa_id, sync.ult_nsu)

    if sync.cstat != "656":
        return ult_nsu, sync

    raise _erro_cstat_656(ult_nsu, sync.motivo)


def _processar_documentos_lote(
    lote: _LoteDistDFe,
    ult_nsu_ref: str,
    resultado: list[DocumentoBaixado],
    chaves_existentes: set[str],
    on_documento: Callable[[DocumentoBaixado], None] | None,
    on_pulado: Callable[[str | None], None] | None,
) -> None:
    for xml_bytes in lote.docs:
        if not eh_xml_cte_completo(xml_bytes):
            continue
        chave = extrair_chave_cte(xml_bytes)
        if not chave:
            continue
        if chave in chaves_existentes:
            if on_pulado:
                data_emissao = extrair_data_emissao_cte(xml_bytes)
                on_pulado(competencia_de_data(data_emissao))
            continue
        data_emissao = extrair_data_emissao_cte(xml_bytes)
        doc = DocumentoBaixado(
            tipo=TipoDocumento.CTE.value,
            chave_acesso=chave,
            xml_bytes=xml_bytes,
            data_emissao=data_emissao,
            numero=extrair_numero_cte(xml_bytes),
            nsu=lote.ult_nsu or ult_nsu_ref,
        )
        resultado.append(doc)
        if on_documento:
            on_documento(doc)
        chaves_existentes.add(chave)


def _tratar_cstat_lote(
    lote: _LoteDistDFe,
    ult_nsu: str,
) -> str:
    if lote.cstat == "137":
        return "parar"
    if lote.cstat == "656":
        raise _erro_cstat_656(lote.ult_nsu or ult_nsu, lote.motivo)
    if lote.cstat not in ("138", ""):
        if lote.cstat == "243":
            raise CertificadoMtlsError(
                "SEFAZ CTe [243]: XML mal formado — verifique cUFAutor (UF da empresa) "
                f"e o envelope SOAP. {lote.motivo or ''}".strip()
            )
        if lote.cstat == "589":
            raise CertificadoMtlsError(
                f"SEFAZ CTe [589]: rejeição na distribuição. {lote.motivo or ''}".strip()
            )
        raise CertificadoMtlsError(
            f"SEFAZ CTe [{lote.cstat}]: {lote.motivo or 'erro desconhecido'}"
        )
    return "continuar"


def capturar_cte_empresa(
    db: Session,
    empresa: Empresa,
    competencia: str,
    thumbprint: str,
    chaves_existentes: set[str],
    on_progress: Callable[[str], None] | None = None,
    on_documento: Callable[[DocumentoBaixado], None] | None = None,
    on_pulado: Callable[[str | None], None] | None = None,
) -> list[DocumentoBaixado]:
    """Baixa CTe via DistDFe para uma empresa."""
    if not thumbprint:
        raise CertificadoMtlsError("Empresa sem certificado vinculado.")

    cnpj = empresa.cnpj
    cuf = codigo_uf_ibge(empresa.uf)

    resultado: list[DocumentoBaixado] = []
    ult_nsu = _obter_nsu(db, empresa.id)
    lotes = 0
    headers = _headers_soap()
    lote_pendente: _LoteDistDFe | None = None

    with cliente_mtls(thumbprint, timeout=90) as client:
        ult_nsu, lote_sync = _sincronizar_nsu_inicial(
            db,
            empresa.id,
            client,
            cnpj,
            cuf,
            ult_nsu,
            headers,
            on_progress,
        )
        if lote_sync is not None:
            lote_pendente = lote_sync

        while lotes < CAPTURA_NFE_MAX_LOTES:
            if lote_pendente is not None:
                lote = lote_pendente
                lote_pendente = None
            else:
                lote = _consultar_distdfe(
                    client, cnpj, ult_nsu, cuf, headers, on_progress
                )
            lotes += 1

            if lote.ult_nsu:
                ult_nsu = _salvar_nsu(db, empresa.id, lote.ult_nsu)

            acao = _tratar_cstat_lote(lote, ult_nsu)

            if acao == "parar":
                if on_progress:
                    on_progress("Nenhum documento novo na SEFAZ para esta empresa.")
                break

            _processar_documentos_lote(
                lote,
                ult_nsu,
                resultado,
                chaves_existentes,
                on_documento,
                on_pulado,
            )

            if int(ult_nsu or "0") >= int(lote.max_nsu or "0"):
                if on_progress and resultado:
                    on_progress(f"{len(resultado)} CTe(s) recebido(s) da SEFAZ…")
                break

            if (
                CAPTURA_CTE_INTERVALO_LOTES > 0
                and lotes < CAPTURA_NFE_MAX_LOTES
                and int(ult_nsu or "0") < int(lote.max_nsu or "0")
            ):
                pausa = int(CAPTURA_CTE_INTERVALO_LOTES)
                if on_progress:
                    on_progress(f"Pausa de {pausa}s antes do próximo lote CTe…")
                time.sleep(CAPTURA_CTE_INTERVALO_LOTES)

    return resultado
