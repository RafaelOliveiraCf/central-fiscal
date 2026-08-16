"""Geração de DANFSe nacional com retenções federais (tribFed) do XML."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pynfse_nacional.pdf_generator import NFSeData

_TP_RET_PIS_COFINS = {
    "1": "Retido",
    "2": "Nao Retido",
}

_TP_RET_ISSQN_RETIDO = frozenset({"2", "3"})


def _tag_valor(xml: str, tag: str) -> Decimal | None:
    match = re.search(rf"<(?:\w+:)?{re.escape(tag)}>([0-9.,]+)</", xml)
    if not match:
        return None
    texto = match.group(1).replace(",", ".")
    try:
        return Decimal(texto)
    except InvalidOperation:
        return None


def _tag_texto(xml: str, tag: str) -> str:
    match = re.search(rf"<(?:\w+:)?{re.escape(tag)}>([^<]+)</", xml)
    return match.group(1).strip() if match else ""


def _decimal_str(valor: Decimal | None) -> str:
    if valor is None or valor == 0:
        return ""
    return format(valor.quantize(Decimal("0.01")), "f")


def aplicar_retencoes_nfse(data: NFSeData, xml_content: str) -> None:
    """Preenche tribFed e totais de retenção ausentes no parse_nfse da biblioteca."""
    irrf = _tag_valor(xml_content, "vRetIRRF")
    csll = _tag_valor(xml_content, "vRetCSLL")
    inss = _tag_valor(xml_content, "vRetINSS")
    pis_ret = _tag_valor(xml_content, "vRetPIS")
    cofins_ret = _tag_valor(xml_content, "vRetCOFINS")

    pis = _tag_valor(xml_content, "vPis") or pis_ret
    cofins = _tag_valor(xml_content, "vCofins") or cofins_ret

    if irrf is not None:
        data.irrf = _decimal_str(irrf)
    if inss is not None:
        data.cp = _decimal_str(inss)
    if csll is not None:
        data.csll = _decimal_str(csll)
    if pis is not None:
        data.pis = _decimal_str(pis)
    if cofins is not None:
        data.cofins = _decimal_str(cofins)

    tp_ret_pis_cofins = _tag_texto(xml_content, "tpRetPisCofins")
    if tp_ret_pis_cofins:
        data.retencao_pis_cofins = _TP_RET_PIS_COFINS.get(
            tp_ret_pis_cofins, tp_ret_pis_cofins
        )

    total_fed = _tag_valor(xml_content, "vTotTribFed")
    if total_fed is None:
        componentes = [v for v in (irrf, inss, csll, pis, cofins) if v is not None and v > 0]
        if componentes:
            total_fed = sum(componentes, Decimal("0"))
    if total_fed is not None and total_fed > 0:
        data.total_trib_federal = _decimal_str(total_fed)

    soma_irrf_cp_csll = sum(
        (v for v in (irrf, inss, csll) if v is not None and v > 0),
        Decimal("0"),
    )
    if soma_irrf_cp_csll > 0:
        data.irrf_cp_csll_retidos = _decimal_str(soma_irrf_cp_csll)

    if tp_ret_pis_cofins == "1":
        soma_pis_cofins = sum(
            (v for v in (pis, cofins) if v is not None and v > 0),
            Decimal("0"),
        )
        if soma_pis_cofins > 0:
            data.pis_cofins_retidos = _decimal_str(soma_pis_cofins)

    tp_ret_issqn = _tag_texto(xml_content, "tpRetISSQN")
    issqn = _tag_valor(xml_content, "vISSQN")
    if tp_ret_issqn in _TP_RET_ISSQN_RETIDO and issqn is not None and issqn > 0:
        data.issqn_retido = _decimal_str(issqn)


def gerar_danfse_nacional(xml_content: str) -> bytes:
    """Gera PDF da NFS-e nacional com retenções federais extraídas do XML."""
    from pynfse_nacional.pdf_generator import generate_danfse_pdf, parse_nfse_xml

    nfse_data = parse_nfse_xml(xml_content)
    aplicar_retencoes_nfse(nfse_data, xml_content)
    return generate_danfse_pdf(nfse_data)
