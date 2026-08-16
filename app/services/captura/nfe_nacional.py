"""Captura NFe via NFeDistribuicaoDFe (Ambiente Nacional)."""

from __future__ import annotations

import base64
import gzip
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Callable

from sqlalchemy.orm import Session

from app.config import (
    CAPTURA_NFE_INTERVALO_CIENCIA,
    CAPTURA_NFE_INTERVALO_LOTES,
    CAPTURA_NFE_MAX_CIENCIAS,
    CAPTURA_NFE_MAX_LOTES,
    CAPTURA_RETRY_BACKOFF,
    NFE_DIST_DFE_URL,
    NFE_TP_AMB,
)
from app.models.captura import NfeCienciaRegistrada, NsuControle, TipoDocumento
from app.models.empresa import Empresa
from app.services.captura.nfe_manifestacao import enviar_ciencia_operacao
from app.services.captura.utils import (
    DocumentoBaixado,
    codigo_uf_ibge,
    competencia_de_data,
    eh_resumo_nfe,
    eh_xml_nfe_completo,
    extrair_chave_nfe,
    extrair_chave_res_nfe,
    extrair_data_emissao_nfe,
    extrair_numero_nfe,
)
from app.services.certificados.mtls import CertificadoMtlsError, cliente_mtls

NFE_SOAP_ACTION = (
    "http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe/nfeDistDFeInteresse"
)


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
        .filter_by(empresa_id=empresa_id, tipo_documento=TipoDocumento.NFE.value)
        .first()
    )
    if registro:
        return registro.ultimo_nsu.zfill(15)
    return "0".zfill(15)


def _salvar_nsu(db: Session, empresa_id: int, ultimo_nsu: str) -> str:
    valor = str(ultimo_nsu).zfill(15)
    registro = (
        db.query(NsuControle)
        .filter_by(empresa_id=empresa_id, tipo_documento=TipoDocumento.NFE.value)
        .first()
    )
    if registro:
        registro.ultimo_nsu = valor
    else:
        db.add(
            NsuControle(
                empresa_id=empresa_id,
                tipo_documento=TipoDocumento.NFE.value,
                ultimo_nsu=valor,
            )
        )
    db.commit()
    return valor


def _nsu_zerado(ult_nsu: str) -> bool:
    return not ult_nsu or set(ult_nsu) <= {"0"}


def _montar_envelope(cnpj: str, ult_nsu: str, cuf: str | None) -> str:
    cnpj_limpo = re.sub(r"\D", "", cnpj)
    cuf_autor = f"<cUFAutor>{cuf}</cUFAutor>" if cuf else ""
    dist = (
        f'<distDFeInt versao="1.01" xmlns="http://www.portalfiscal.inf.br/nfe">'
        f"<tpAmb>{NFE_TP_AMB}</tpAmb>"
        f"{cuf_autor}"
        f"<CNPJ>{cnpj_limpo}</CNPJ>"
        f"<distNSU><ultNSU>{ult_nsu}</ultNSU></distNSU>"
        "</distDFeInt>"
    )
    return _envelope_soap_dist(dist)


def _montar_envelope_chave(cnpj: str, chave: str, cuf: str | None) -> str:
    cnpj_limpo = re.sub(r"\D", "", cnpj)
    cuf_autor = f"<cUFAutor>{cuf}</cUFAutor>" if cuf else ""
    dist = (
        f'<distDFeInt versao="1.01" xmlns="http://www.portalfiscal.inf.br/nfe">'
        f"<tpAmb>{NFE_TP_AMB}</tpAmb>"
        f"{cuf_autor}"
        f"<CNPJ>{cnpj_limpo}</CNPJ>"
        f"<consChNFe><chNFe>{chave}</chNFe></consChNFe>"
        "</distDFeInt>"
    )
    return _envelope_soap_dist(dist)


def _envelope_soap_dist(dist_xml: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soap12:Envelope xmlns:soap12="http://www.w3.org/2003/05/soap-envelope">'
        "<soap12:Body>"
        '<nfeDistDFeInteresse xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe">'
        f"<nfeDadosMsg>{dist_xml}</nfeDadosMsg>"
        "</nfeDistDFeInteresse>"
        "</soap12:Body></soap12:Envelope>"
    )


def _headers_soap() -> dict[str, str]:
    return {
        "Content-Type": (
            f'application/soap+xml; charset=utf-8; action="{NFE_SOAP_ACTION}"'
        ),
    }


def _parse_resposta(soap_xml: str) -> _LoteDistDFe:
    """Retorna cStat, xMotivo, lista de XMLs, ultNSU, maxNSU."""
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
            try:
                docs.append(gzip.decompress(comprimido))
            except OSError:
                docs.append(comprimido)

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
        on_progress(f"Consultando NFe NSU {ult_nsu}…")
    envelope = _montar_envelope(cnpj, ult_nsu, cuf)
    return _post_distdfe(client, envelope, headers, f"Falha ao consultar NFe: {{}}")


def _consultar_chave_nfe(
    client,
    cnpj: str,
    chave: str,
    cuf: str | None,
    headers: dict[str, str],
    on_progress: Callable[[str], None] | None = None,
) -> bytes | None:
    if on_progress:
        on_progress(f"Buscando XML completo NF-e {chave[:8]}…")
    envelope = _montar_envelope_chave(cnpj, chave, cuf)
    lote = _post_distdfe(
        client,
        envelope,
        headers,
        f"Falha ao consultar chave {chave}: {{}}",
    )
    if lote.cstat == "656":
        raise CertificadoMtlsError(
            "SEFAZ: consumo indevido — aguarde cerca de 1 hora antes de nova consulta. "
            f"NSU atualizado para {lote.ult_nsu or ''}. {lote.motivo or ''}".strip()
        )
    if lote.cstat not in ("138", "137", ""):
        return None
    for xml_bytes in lote.docs:
        if eh_xml_nfe_completo(xml_bytes):
            return xml_bytes
    return None


def _post_distdfe(
    client,
    envelope: str,
    headers: dict[str, str],
    msg_erro: str,
) -> _LoteDistDFe:
    for tentativa, espera in enumerate(CAPTURA_RETRY_BACKOFF, start=1):
        try:
            response = client.post(
                NFE_DIST_DFE_URL,
                content=envelope.encode("utf-8"),
                headers=headers,
            )
            response.raise_for_status()
            break
        except Exception as exc:
            if tentativa == len(CAPTURA_RETRY_BACKOFF):
                raise CertificadoMtlsError(msg_erro.format(exc)) from exc
            time.sleep(espera)
    return _parse_resposta(response.text)


def _lancar_erro_cstat_656(
    db: Session,
    empresa: Empresa,
    ult_nsu: str,
    motivo: str,
) -> None:
    from app.services.empresas.nfe_nacional_sync import agendar_bloqueio_consumo_indevido

    agendar_bloqueio_consumo_indevido(db, empresa)
    raise CertificadoMtlsError(
        "SEFAZ: consumo indevido — aguarde cerca de 1 hora antes de nova consulta. "
        f"NSU atualizado para {ult_nsu}. {motivo or ''}".strip()
    )


def sincronizar_nsu_cadastro(
    db: Session,
    empresa: Empresa,
    thumbprint: str | None = None,
) -> tuple[bool, str]:
    """
    Uma consulta DistDFe para alinhar o NSU no cadastro da empresa.

    Não propaga erro 656 — retorna (False, motivo) para o chamador agendar cooldown.
    """
    tp = thumbprint or empresa.certificado_thumbprint
    if not tp:
        return False, "sem certificado"

    cnpj = empresa.cnpj
    cuf = codigo_uf_ibge(empresa.uf)
    ult_nsu = _obter_nsu(db, empresa.id)
    headers = _headers_soap()

    try:
        with cliente_mtls(tp, timeout=90) as client:
            lote = _consultar_distdfe(client, cnpj, ult_nsu, cuf, headers)
    except CertificadoMtlsError as exc:
        return False, str(exc)

    if lote.ult_nsu:
        _salvar_nsu(db, empresa.id, lote.ult_nsu)

    motivo = f"cStat {lote.cstat}: {lote.motivo or 'OK'}"
    if lote.cstat == "656":
        return False, motivo
    return True, motivo


def _carregar_chaves_ciencia(db: Session, empresa_id: int) -> set[str]:
    rows = (
        db.query(NfeCienciaRegistrada.chave_acesso)
        .filter_by(empresa_id=empresa_id)
        .all()
    )
    return {r[0] for r in rows}


def _registrar_ciencia_db(
    db: Session,
    empresa_id: int,
    chave: str,
    cstat: str | None,
) -> None:
    existente = (
        db.query(NfeCienciaRegistrada)
        .filter_by(empresa_id=empresa_id, chave_acesso=chave)
        .first()
    )
    if existente:
        if cstat:
            existente.cstat = cstat
        db.commit()
        return
    db.add(
        NfeCienciaRegistrada(
            empresa_id=empresa_id,
            chave_acesso=chave,
            cstat=cstat,
        )
    )
    db.commit()


def _adicionar_documento_nfe(
    xml_bytes: bytes,
    nsu: str,
    resultado: list[DocumentoBaixado],
    chaves_existentes: set[str],
    on_documento: Callable[[DocumentoBaixado], None] | None,
    on_pulado: Callable[[str | None], None] | None,
) -> bool:
    chave = extrair_chave_nfe(xml_bytes)
    if not chave:
        return False
    if chave in chaves_existentes:
        if on_pulado:
            data_emissao = extrair_data_emissao_nfe(xml_bytes)
            on_pulado(competencia_de_data(data_emissao))
        return False
    data_emissao = extrair_data_emissao_nfe(xml_bytes)
    doc = DocumentoBaixado(
        tipo=TipoDocumento.NFE.value,
        chave_acesso=chave,
        xml_bytes=xml_bytes,
        data_emissao=data_emissao,
        numero=extrair_numero_nfe(xml_bytes),
        nsu=nsu,
    )
    resultado.append(doc)
    if on_documento:
        on_documento(doc)
    chaves_existentes.add(chave)
    return True


def _sincronizar_nsu_inicial(
    db: Session,
    empresa: Empresa,
    client,
    cnpj: str,
    cuf: str | None,
    ult_nsu: str,
    headers: dict[str, str],
    on_progress: Callable[[str], None] | None = None,
) -> tuple[str, _LoteDistDFe | None]:
    """
    Quando o NSU local está zerado, consulta a SEFAZ para obter o ultNSU real
    antes do loop de captura (evita 656 por NSU desatualizado).

    Retorna (ult_nsu_atualizado, lote_opcional) — lote_opcional é a resposta da
    consulta de captura (após sync), para não repetir a mesma requisição.
    """
    if not _nsu_zerado(ult_nsu):
        return ult_nsu, None

    if on_progress:
        on_progress("Sincronizando NSU inicial com a SEFAZ…")

    sync = _consultar_distdfe(client, cnpj, ult_nsu, cuf, headers, on_progress)
    if sync.ult_nsu:
        ult_nsu = _salvar_nsu(db, empresa.id, sync.ult_nsu)

    if sync.cstat != "656":
        return ult_nsu, sync

    _lancar_erro_cstat_656(db, empresa, ult_nsu, sync.motivo)


def _tratar_cstat_lote(
    db: Session,
    empresa: Empresa,
    lote: _LoteDistDFe,
    ult_nsu: str,
) -> str:
    """Retorna ação: parar | continuar | erro."""
    if lote.cstat == "137":
        return "parar"
    if lote.cstat == "656":
        _lancar_erro_cstat_656(db, empresa, lote.ult_nsu or ult_nsu, lote.motivo)
    if lote.cstat not in ("138", ""):
        if lote.cstat == "243":
            raise CertificadoMtlsError(
                "SEFAZ NFe [243]: XML mal formado — verifique cUFAutor (UF da empresa) "
                f"e o envelope SOAP. {lote.motivo or ''}".strip()
            )
        raise CertificadoMtlsError(
            f"SEFAZ NFe [{lote.cstat}]: {lote.motivo or 'erro desconhecido'}"
        )
    return "continuar"


def _processar_documentos_lote(
    db: Session,
    empresa_id: int,
    client,
    cnpj: str,
    cuf: str | None,
    thumbprint: str,
    lote: _LoteDistDFe,
    ult_nsu_ref: str,
    resultado: list[DocumentoBaixado],
    chaves_existentes: set[str],
    chaves_ciencia: set[str],
    ciencias_restantes: list[int],
    on_progress: Callable[[str], None] | None,
    on_documento: Callable[[DocumentoBaixado], None] | None,
    on_pulado: Callable[[str | None], None] | None,
) -> None:
    resumos: list[str] = []

    for xml_bytes in lote.docs:
        if eh_xml_nfe_completo(xml_bytes):
            _adicionar_documento_nfe(
                xml_bytes,
                lote.ult_nsu or ult_nsu_ref,
                resultado,
                chaves_existentes,
                on_documento,
                on_pulado,
            )
            continue
        if not eh_resumo_nfe(xml_bytes):
            continue
        chave = extrair_chave_res_nfe(xml_bytes)
        if not chave or chave in chaves_existentes or chave in chaves_ciencia:
            continue
        if chave not in resumos:
            resumos.append(chave)

    headers = _headers_soap()
    for chave in resumos:
        if ciencias_restantes[0] <= 0:
            if on_progress:
                on_progress(
                    f"Limite de {CAPTURA_NFE_MAX_CIENCIAS} ciências por execução atingido."
                )
            break

        ciencia = enviar_ciencia_operacao(
            client, thumbprint, cnpj, chave, on_progress
        )
        if not ciencia.sucesso:
            if on_progress:
                on_progress(
                    f"Ciência rejeitada [{ciencia.cstat}]: {chave[:8]}… — {ciencia.motivo}"
                )
            continue

        _registrar_ciencia_db(db, empresa_id, chave, ciencia.cstat)
        chaves_ciencia.add(chave)
        ciencias_restantes[0] -= 1

        if CAPTURA_NFE_INTERVALO_CIENCIA > 0:
            time.sleep(CAPTURA_NFE_INTERVALO_CIENCIA)

        xml_completo = _consultar_chave_nfe(
            client, cnpj, chave, cuf, headers, on_progress
        )
        if xml_completo:
            _adicionar_documento_nfe(
                xml_completo,
                lote.ult_nsu or ult_nsu_ref,
                resultado,
                chaves_existentes,
                on_documento,
                on_pulado,
            )
        elif on_progress:
            on_progress(
                f"Ciência OK para {chave[:8]}…; XML completo virá no próximo distNSU."
            )

        if CAPTURA_NFE_INTERVALO_CIENCIA > 0:
            time.sleep(CAPTURA_NFE_INTERVALO_CIENCIA)


def capturar_nfe_empresa(
    db: Session,
    empresa: Empresa,
    competencia: str,
    thumbprint: str,
    chaves_existentes: set[str],
    on_progress: Callable[[str], None] | None = None,
    on_documento: Callable[[DocumentoBaixado], None] | None = None,
    on_pulado: Callable[[str | None], None] | None = None,
) -> list[DocumentoBaixado]:
    """Baixa NFe via DistDFe para uma empresa."""
    if not thumbprint:
        raise CertificadoMtlsError("Empresa sem certificado vinculado.")
    if not empresa.nfe_nacional_liberada:
        raise CertificadoMtlsError(
            "NFe nacional ainda não liberada para esta empresa — "
            "aguarde o período após o sync de NSU no cadastro."
        )

    cnpj = empresa.cnpj
    cuf = codigo_uf_ibge(empresa.uf)

    resultado: list[DocumentoBaixado] = []
    ult_nsu = _obter_nsu(db, empresa.id)
    lotes = 0
    headers = _headers_soap()
    lote_pendente: _LoteDistDFe | None = None
    chaves_ciencia = _carregar_chaves_ciencia(db, empresa.id)
    ciencias_restantes = [CAPTURA_NFE_MAX_CIENCIAS]

    with cliente_mtls(thumbprint, timeout=90) as client:
        ult_nsu, lote_sync = _sincronizar_nsu_inicial(
            db,
            empresa,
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

            acao = _tratar_cstat_lote(db, empresa, lote, ult_nsu)

            if acao == "parar":
                if on_progress:
                    on_progress("Nenhum documento novo na SEFAZ para esta empresa.")
                break

            _processar_documentos_lote(
                db,
                empresa.id,
                client,
                cnpj,
                cuf,
                thumbprint,
                lote,
                ult_nsu,
                resultado,
                chaves_existentes,
                chaves_ciencia,
                ciencias_restantes,
                on_progress,
                on_documento,
                on_pulado,
            )

            if int(ult_nsu or "0") >= int(lote.max_nsu or "0"):
                if on_progress and resultado:
                    on_progress(f"{len(resultado)} NFe(s) recebida(s) da SEFAZ…")
                break

            if (
                CAPTURA_NFE_INTERVALO_LOTES > 0
                and lotes < CAPTURA_NFE_MAX_LOTES
                and int(ult_nsu or "0") < int(lote.max_nsu or "0")
            ):
                pausa = int(CAPTURA_NFE_INTERVALO_LOTES)
                if on_progress:
                    on_progress(f"Pausa de {pausa}s antes do próximo lote NFe…")
                time.sleep(CAPTURA_NFE_INTERVALO_LOTES)

    return resultado
