"""Captura NFe/NFC-e RS via certificado do contador (NFeIntegracaoContab)."""

from __future__ import annotations

import re
import time
from typing import Callable

from sqlalchemy.orm import Session

from app.config import (
    CAPTURA_NFE_MAX_LOTES,
    CAPTURA_RETRY_BACKOFF,
    CAPTURA_RS_INTERVALO_LOTES,
    NFE_RS_DIST_URL,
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
    tem_mais_lotes_rs,
    tratar_cstat_rs,
)
from app.services.captura.utils import (
    DocumentoBaixado,
    competencia_de_data,
    eh_xml_nfe_completo,
    extrair_chave_nfe,
    extrair_data_emissao_nfe,
    extrair_numero_nfe,
)
from app.services.certificados.mtls import CertificadoMtlsError, cliente_mtls

NS_NFE = "http://www.portalfiscal.inf.br/nfe"
NS_RS_WSDL = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeIntegracao"
RS_SOAP_ACTION = f"{NS_RS_WSDL}/nfeIntegracaoContab"
RS_CUF = "43"
RS_MODELS = ("55", "65")
RS_ACTORS = (
    ("3", "recebidas"),
    ("1", "emitidas"),
)


def _tipo_nsu(modelo: str, ator: str) -> str:
    return f"nfe_rs_{modelo}_{ator}"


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


def _filtros_rs(ator: str) -> tuple[str, str]:
    if ator == "1":
        return "7", "0"
    if ator == "9":
        return "7", "7"
    return "0", "7"


def _montar_dist_nfe_rs(cnpj_cliente: str, modelo: str, ator: str, ult_nsu: str) -> str:
    cnpj = re.sub(r"\D", "", cnpj_cliente)
    ind_emit, ind_dest = _filtros_rs(ator)
    return (
        f'<distNFeRS versao="1.00" xmlns="{NS_NFE}">'
        f"<tpAmb>{NFE_TP_AMB}</tpAmb>"
        f"<verAplic>{CLIENT_VERSION}</verAplic>"
        f"<cUF>{RS_CUF}</cUF>"
        f"<CNPJ>{cnpj}</CNPJ>"
        f"<mod>{modelo}</mod>"
        f"<solRel>"
        f"<indXML>1</indXML>"
        f"<indEmit>{ind_emit}</indEmit>"
        f"<indDest>{ind_dest}</indDest>"
        f"<ultNSU>{ult_nsu}</ultNSU>"
        "</solRel>"
        "</distNFeRS>"
    )


def _consultar_lote(
    client,
    cnpj: str,
    modelo: str,
    ator: str,
    ult_nsu: str,
    headers: dict[str, str],
) -> LoteDistContador:
    business = _montar_dist_nfe_rs(cnpj, modelo, ator, ult_nsu)
    envelope = montar_envelope_soap11(
        namespace=NS_RS_WSDL,
        operacao="nfeIntegracaoContab",
        parametro="nfeDadosMsgDownload",
        business_xml=business,
    )
    for tentativa, espera in enumerate(CAPTURA_RETRY_BACKOFF, start=1):
        try:
            response = client.post(
                NFE_RS_DIST_URL,
                content=envelope.encode("utf-8"),
                headers=headers,
            )
            response.raise_for_status()
            break
        except Exception as exc:
            if tentativa == len(CAPTURA_RETRY_BACKOFF):
                raise CertificadoMtlsError(f"Falha ao consultar NFe RS: {exc}") from exc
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
            tipo=TipoDocumento.NFE.value,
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


def capturar_nfe_rs_empresa(
    db: Session,
    empresa: Empresa,
    competencia: str,
    thumbprint: str,
    chaves_existentes: set[str],
    on_progress: Callable[[str], None] | None = None,
    on_documento: Callable[[DocumentoBaixado], None] | None = None,
    on_pulado: Callable[[str | None], None] | None = None,
) -> list[DocumentoBaixado]:
    from app.services.empresas.contador import executar_com_fallback_contador

    return executar_com_fallback_contador(
        db,
        empresa,
        _capturar_nfe_rs_empresa,
        competencia,
        chaves_existentes,
        on_progress=on_progress,
        on_documento=on_documento,
        on_pulado=on_pulado,
    )


def _capturar_nfe_rs_empresa(
    db: Session,
    empresa: Empresa,
    competencia: str,
    thumbprint: str,
    chaves_existentes: set[str],
    on_progress: Callable[[str], None] | None = None,
    on_documento: Callable[[DocumentoBaixado], None] | None = None,
    on_pulado: Callable[[str | None], None] | None = None,
) -> list[DocumentoBaixado]:
    if not thumbprint:
        raise CertificadoMtlsError("Certificado do contador não configurado.")

    cnpj = empresa.cnpj
    resultado: list[DocumentoBaixado] = []
    headers = headers_soap11(RS_SOAP_ACTION)

    with cliente_mtls(thumbprint, timeout=120) as client:
        for modelo, modelo_label in zip(RS_MODELS, ("NFe", "NFC-e")):
            for ator, ator_label in RS_ACTORS:
                chave_nsu = _tipo_nsu(modelo, ator)
                ult_nsu = _obter_nsu(db, empresa.id, chave_nsu)
                lotes = 0

                while lotes < CAPTURA_NFE_MAX_LOTES:
                    if on_progress:
                        on_progress(
                            f"RS {modelo_label} ({ator_label}) NSU {ult_nsu}…"
                        )
                    lote = _consultar_lote(client, cnpj, modelo, ator, ult_nsu, headers)
                    lotes += 1

                    prox = proximo_nsu_contador(lote)
                    if prox:
                        ult_nsu = _salvar_nsu(db, empresa.id, chave_nsu, prox)

                    acao = tratar_cstat_rs(lote, ult_nsu)
                    if acao == "parar":
                        break

                    _processar_lote(
                        lote,
                        resultado,
                        chaves_existentes,
                        on_documento,
                        on_pulado,
                    )

                    if not tem_mais_lotes_rs(lote, ult_nsu):
                        break

                    if CAPTURA_RS_INTERVALO_LOTES > 0:
                        time.sleep(CAPTURA_RS_INTERVALO_LOTES)

    return resultado
