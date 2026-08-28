"""Captura NFC-e SC via certificado do contador (BT 2026-001 — nfceDownloadContab)."""

from __future__ import annotations

import re
import time
from typing import Callable

from sqlalchemy.orm import Session

from app.config import (
    CAPTURA_NFE_MAX_LOTES,
    CAPTURA_RETRY_BACKOFF,
    CAPTURA_SC_INTERVALO_LOTES,
    NFCE_SC_DIST_URL,
    NFE_TP_AMB,
)
from app.models.captura import NsuControle, TipoDocumento
from app.models.empresa import Empresa
from app.services.captura.dist_contador import (
    CLIENT_VERSION,
    LoteDistContador,
    headers_soap11,
    montar_envelope_soap11,
    normalizar_nsu,
    parse_resposta_dist,
    proximo_nsu_contador,
    tem_mais_lotes_sc,
    tratar_cstat_sc,
)
from app.services.captura.resumo_sefaz import ConsultaSefazResumo, registrar_consulta_sefaz
from app.services.captura.utils import (
    DocumentoBaixado,
    competencia_de_data,
    eh_xml_nfe_completo,
    extrair_chave_nfe,
    extrair_data_emissao_nfe,
    extrair_numero_nfe,
)
from app.services.certificados.mtls import CertificadoMtlsError, cliente_mtls

NS_NFCE_SC = "http://www.satnfce.sef.sc.gov.br/ws/distribuicao-v1"
NS_DIST_NFCE_SC = "http://www.satnfce.sef.sc.gov.br/ws/distribuicao-v1"
NFCE_SC_SOAP_ACTION = f"{NS_NFCE_SC}/nfceDownloadContab"
SC_CUF = "42"
SC_ACTORS = (
    ("3", "recebidas"),
    ("1", "emitidas"),
)


def _tipo_nsu(ator: str) -> str:
    return f"nfce_sc_{ator}"


def _obter_nsu(db: Session, empresa_id: int, chave: str) -> str:
    registro = (
        db.query(NsuControle)
        .filter_by(empresa_id=empresa_id, tipo_documento=chave)
        .first()
    )
    if registro:
        return normalizar_nsu(registro.ultimo_nsu)
    return "0" * 15


def _salvar_nsu(db: Session, empresa_id: int, chave: str, ultimo_nsu: str) -> str:
    valor = normalizar_nsu(ultimo_nsu)
    registro = (
        db.query(NsuControle)
        .filter_by(empresa_id=empresa_id, tipo_documento=chave)
        .first()
    )
    if registro:
        registro.ultimo_nsu = valor
    else:
        db.add(
            NsuControle(
                empresa_id=empresa_id,
                tipo_documento=chave,
                ultimo_nsu=valor,
            )
        )
    db.commit()
    return valor


def _montar_dist_nfce_sc(cnpj_cliente: str, ator: str, ult_nsu: str) -> str:
    cnpj = re.sub(r"\D", "", cnpj_cliente)
    ator_norm = ator if ator in ("1", "3", "9") else "3"
    return (
        f'<distNFCeSC versao="1.00" xmlns="{NS_DIST_NFCE_SC}">'
        f"<tpAmb>{NFE_TP_AMB}</tpAmb>"
        f"<verAplic>{CLIENT_VERSION}</verAplic>"
        f"<cUF>{SC_CUF}</cUF>"
        f"<CNPJ>{cnpj}</CNPJ>"
        f"<solRel>"
        f"<indXML>1</indXML>"
        f"<indAtor>{ator_norm}</indAtor>"
        f"<ultNuNSU>{ult_nsu}</ultNuNSU>"
        "</solRel>"
        "</distNFCeSC>"
    )


def _consultar_lote(
    client,
    cnpj: str,
    ator: str,
    ult_nsu: str,
    headers: dict[str, str],
) -> LoteDistContador:
    business = _montar_dist_nfce_sc(cnpj, ator, ult_nsu)
    envelope = montar_envelope_soap11(
        namespace=NS_NFCE_SC,
        operacao="nfceDownloadContab",
        business_xml=business,
        parametro=None,
    )
    for tentativa, espera in enumerate(CAPTURA_RETRY_BACKOFF, start=1):
        try:
            response = client.post(
                NFCE_SC_DIST_URL,
                content=envelope.encode("utf-8"),
                headers=headers,
            )
            response.raise_for_status()
            break
        except Exception as exc:
            if tentativa == len(CAPTURA_RETRY_BACKOFF):
                raise CertificadoMtlsError(
                    f"Falha ao consultar NFC-e SC: {exc}"
                ) from exc
            time.sleep(espera)
    return parse_resposta_dist(response.text)


def _processar_lote(
    lote: LoteDistContador,
    resultado: list[DocumentoBaixado],
    chaves_existentes: set[str],
    on_documento: Callable[[DocumentoBaixado], None] | None,
    on_pulado: Callable[[str | None], None] | None,
) -> None:
    for xml_bytes in lote.docs:
        if not eh_xml_nfe_completo(xml_bytes):
            continue
        chave = extrair_chave_nfe(xml_bytes)
        if not chave:
            continue
        data_emissao = extrair_data_emissao_nfe(xml_bytes)
        if chave in chaves_existentes:
            if on_pulado:
                on_pulado(competencia_de_data(data_emissao))
            continue
        doc = DocumentoBaixado(
            tipo=TipoDocumento.NFCE.value,
            chave_acesso=chave,
            xml_bytes=xml_bytes,
            data_emissao=data_emissao,
            numero=extrair_numero_nfe(xml_bytes),
            nsu=lote.ult_nsu_ret or lote.ult_nsu,
        )
        resultado.append(doc)
        if on_documento:
            on_documento(doc)
        chaves_existentes.add(chave)


def capturar_nfce_sc_empresa(
    db: Session,
    empresa: Empresa,
    competencia: str,
    thumbprint: str,
    chaves_existentes: set[str],
    on_progress: Callable[[str], None] | None = None,
    on_documento: Callable[[DocumentoBaixado], None] | None = None,
    on_pulado: Callable[[str | None], None] | None = None,
    resumos_sefaz: list[ConsultaSefazResumo] | None = None,
) -> list[DocumentoBaixado]:
    from app.services.empresas.contador import executar_com_fallback_contador

    return executar_com_fallback_contador(
        db,
        empresa,
        _capturar_nfce_sc_empresa,
        competencia,
        chaves_existentes,
        on_progress=on_progress,
        on_documento=on_documento,
        on_pulado=on_pulado,
        resumos_sefaz=resumos_sefaz,
    )


def _capturar_nfce_sc_empresa(
    db: Session,
    empresa: Empresa,
    competencia: str,
    thumbprint: str,
    chaves_existentes: set[str],
    on_progress: Callable[[str], None] | None = None,
    on_documento: Callable[[DocumentoBaixado], None] | None = None,
    on_pulado: Callable[[str | None], None] | None = None,
    resumos_sefaz: list[ConsultaSefazResumo] | None = None,
) -> list[DocumentoBaixado]:
    """Download NFC-e (mod. 65) SC — SEF-SC BT 2026-001."""
    if not thumbprint:
        raise CertificadoMtlsError("Certificado do contador não configurado.")

    cnpj = empresa.cnpj
    resultado: list[DocumentoBaixado] = []
    headers = headers_soap11(NFCE_SC_SOAP_ACTION)

    with cliente_mtls(thumbprint, timeout=120) as client:
        for ator, ator_label in SC_ACTORS:
            chave_nsu = _tipo_nsu(ator)
            ult_nsu = _obter_nsu(db, empresa.id, chave_nsu)
            lotes = 0

            while lotes < CAPTURA_NFE_MAX_LOTES:
                if on_progress:
                    on_progress(f"SC NFC-e ({ator_label}) NSU {ult_nsu}…")
                lote = _consultar_lote(client, cnpj, ator, ult_nsu, headers)
                lotes += 1
                registrar_consulta_sefaz(
                    resumos_sefaz,
                    rota=f"SC NFC-e ({ator_label})",
                    cstat=lote.cstat,
                    motivo=lote.motivo,
                    docs_retornados=len(lote.docs),
                    ult_nsu=lote.ult_nsu_ret or lote.ult_nsu,
                )

                prox = proximo_nsu_contador(lote)
                if prox:
                    ult_nsu = _salvar_nsu(db, empresa.id, chave_nsu, prox)

                acao = tratar_cstat_sc(lote, ult_nsu)
                if acao == "parar":
                    break

                _processar_lote(
                    lote,
                    resultado,
                    chaves_existentes,
                    on_documento,
                    on_pulado,
                )

                if not tem_mais_lotes_sc(lote, ult_nsu):
                    break

                if CAPTURA_SC_INTERVALO_LOTES > 0:
                    time.sleep(CAPTURA_SC_INTERVALO_LOTES)

    return resultado
