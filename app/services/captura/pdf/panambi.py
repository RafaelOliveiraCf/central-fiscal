"""Geração de DANFSe (layout nacional NFS-e) a partir do XML Panambi/Atende.Net."""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from app.services.captura.utils import (
    eh_xml_nfse_panambi,
    normalizar_texto_nfse,
    parse_xml_panambi,
)

logger = logging.getLogger(__name__)


@dataclass
class ItemServicoPanambi:
    codigo: str = ""
    descritivo: str = ""
    aliquota: str = ""
    valor_tributavel: str = ""
    valor_iss: str = ""
    codigo_nbs: str = ""
    codigo_local_prestacao: str = ""
    situacao_tributaria: str = ""
    tributa_municipio_prestador: str = ""
    tributa_municipio_tomador: str = ""


@dataclass
class IbscbsTotaisPanambi:
    v_tot_nf: str = ""
    v_ibs_tot: str = ""
    v_ibs_uf: str = ""
    v_ibs_mun: str = ""
    v_cbs: str = ""


@dataclass
class DadosNfsePanambi:
    numero: str = ""
    serie: str = ""
    data_emissao: str = ""
    hora_emissao: str = ""
    data_fato: str = ""
    situacao: str = ""
    codigo_verificador: str = ""
    chave_nacional: str = ""
    link_autenticidade: str = ""
    valor_total: str = ""
    valor_desconto: str = ""
    valor_ir: str = ""
    valor_inss: str = ""
    valor_pis: str = ""
    valor_cofins: str = ""
    valor_csll: str = ""
    observacao: str = ""
    prestador_cnpj: str = ""
    prestador_cidade_cod: str = ""
    tomador_tipo: str = ""
    tomador_cnpj: str = ""
    tomador_razao: str = ""
    tomador_fantasia: str = ""
    tomador_ie: str = ""
    tomador_email: str = ""
    tomador_logradouro: str = ""
    tomador_numero: str = ""
    tomador_complemento: str = ""
    tomador_bairro: str = ""
    tomador_cep: str = ""
    tomador_cidade: str = ""
    tomador_uf: str = ""
    itens: list[ItemServicoPanambi] = field(default_factory=list)
    ibscbs_totais: IbscbsTotaisPanambi | None = None


def _tag(elem: ET.Element) -> str:
    return elem.tag.split("}")[-1].lower()


def _texto(elem: ET.Element | None) -> str:
    if elem is None or not elem.text:
        return ""
    return elem.text.strip()


def _filhos_map(pai: ET.Element) -> dict[str, str]:
    resultado: dict[str, str] = {}
    for filho in pai:
        if len(list(filho)) == 0:
            resultado[_tag(filho)] = _texto(filho)
    return resultado


def _buscar_texto(pai: ET.Element, nome_tag: str) -> str:
    nome = nome_tag.lower()
    for elem in pai.iter():
        if _tag(elem) == nome:
            return _texto(elem)
    return ""


def _formatar_codigo_lc116(codigo: str) -> str:
    digitos = re.sub(r"\D", "", codigo or "")
    if len(digitos) == 6:
        return f"{digitos[:2]}.{digitos[2:4]}.{digitos[4:6]}"
    if len(digitos) == 4:
        return f"{digitos[:2]}.{digitos[2:4]}"
    return codigo


def _parse_ibscbs_panambi(root: ET.Element) -> IbscbsTotaisPanambi | None:
    tot_cibs = None
    for elem in root.iter():
        if _tag(elem) == "totcibs":
            tot_cibs = elem
            break
    if tot_cibs is None:
        return None

    totais = IbscbsTotaisPanambi(
        v_tot_nf=_buscar_texto(tot_cibs, "vTotNF"),
        v_ibs_tot=_buscar_texto(tot_cibs, "vIBSTot"),
        v_ibs_uf=_buscar_texto(tot_cibs, "vIBSUF"),
        v_ibs_mun=_buscar_texto(tot_cibs, "vIBSMun"),
        v_cbs=_buscar_texto(tot_cibs, "vCBS"),
    )
    if not any(
        (
            totais.v_tot_nf,
            totais.v_ibs_tot,
            totais.v_ibs_uf,
            totais.v_ibs_mun,
            totais.v_cbs,
        )
    ):
        return None
    return totais


def _parse_nfse_panambi(xml_bytes: bytes) -> DadosNfsePanambi | None:
    root = parse_xml_panambi(xml_bytes)
    if root is None:
        return None

    dados = DadosNfsePanambi()
    dados.ibscbs_totais = _parse_ibscbs_panambi(root)

    for elem in root.iter():
        tag = _tag(elem)
        if tag == "nf":
            m = _filhos_map(elem)
            dados.numero = m.get("numero_nfse", "")
            dados.serie = m.get("serie_nfse", "")
            dados.data_emissao = m.get("data_nfse", "")
            dados.hora_emissao = m.get("hora_nfse", "")
            dados.data_fato = m.get("data_fato", "")
            dados.situacao = normalizar_texto_nfse(m.get("situacao_descricao_nfse", ""))
            dados.codigo_verificador = m.get("cod_verificador_autenticidade", "")
            dados.chave_nacional = m.get("chave_acesso_nfse_nacional", "")
            dados.link_autenticidade = m.get("link_nfse", "")
            dados.valor_total = m.get("valor_total", m.get("vtotnf", ""))
            dados.valor_desconto = m.get("valor_desconto", "")
            dados.valor_ir = m.get("valor_ir", "")
            dados.valor_inss = m.get("valor_inss", "")
            dados.valor_pis = m.get("valor_pis", "")
            dados.valor_cofins = m.get("valor_cofins", "")
            dados.valor_csll = m.get("valor_contribuicao_social", "")
            obs = m.get("observacao", "")
            dados.observacao = "" if obs in ("0", "") else normalizar_texto_nfse(obs)
        elif tag == "prestador":
            m = _filhos_map(elem)
            dados.prestador_cnpj = m.get("cpfcnpj", "")
            dados.prestador_cidade_cod = m.get("cidade", "")
        elif tag == "tomador":
            m = _filhos_map(elem)
            dados.tomador_tipo = m.get("tipo", "")
            dados.tomador_cnpj = m.get("cpfcnpj", "")
            dados.tomador_razao = normalizar_texto_nfse(m.get("nome_razao_social", ""))
            dados.tomador_fantasia = normalizar_texto_nfse(
                m.get("sobrenome_nome_fantasia", "")
            )
            dados.tomador_ie = m.get("ie", "")
            dados.tomador_email = m.get("email", "")
            dados.tomador_logradouro = normalizar_texto_nfse(m.get("logradouro", ""))
            dados.tomador_numero = m.get("numero_residencia", "")
            dados.tomador_complemento = normalizar_texto_nfse(m.get("complemento", ""))
            dados.tomador_bairro = normalizar_texto_nfse(m.get("bairro", ""))
            dados.tomador_cep = m.get("cep", "")
            dados.tomador_cidade = m.get("cidade", "")
            dados.tomador_uf = m.get("estado", "")
        elif tag == "lista":
            m = _filhos_map(elem)
            if m.get("descritivo") or m.get("codigo_item_lista_servico"):
                dados.itens.append(
                    ItemServicoPanambi(
                        codigo=m.get("codigo_item_lista_servico", ""),
                        descritivo=normalizar_texto_nfse(m.get("descritivo", "")),
                        aliquota=m.get("aliquota_item_lista_servico", ""),
                        valor_tributavel=m.get("valor_tributavel", ""),
                        valor_iss=m.get("valor_issrf", ""),
                        codigo_nbs=m.get("codigo_nbs", ""),
                        codigo_local_prestacao=m.get(
                            "codigo_local_prestacao_servico", ""
                        ),
                        situacao_tributaria=m.get("situacao_tributaria", ""),
                        tributa_municipio_prestador=m.get(
                            "tributa_municipio_prestador", ""
                        ),
                        tributa_municipio_tomador=m.get(
                            "tributa_municipio_tomador", ""
                        ),
                    )
                )

    if not dados.numero:
        return None
    return dados


def _linha_endereco(dados: DadosNfsePanambi) -> str:
    partes = [
        dados.tomador_logradouro,
        dados.tomador_numero,
        dados.tomador_complemento,
        dados.tomador_bairro,
    ]
    texto = ", ".join(p for p in partes if p and p not in ("0", "sn", "SN"))
    if dados.tomador_cep:
        texto += f" — CEP {dados.tomador_cep}"
    if dados.tomador_uf:
        texto += f" — {dados.tomador_uf}"
    return texto


def _trib_issqn_panambi(situacao_tributaria: str) -> str:
    mapa = {
        "0": "Operacao Tributavel",
        "1": "Operacao Tributavel",
        "2": "Imunidade",
        "3": "Exportacao de Servico",
        "4": "Nao Incidencia",
    }
    return mapa.get((situacao_tributaria or "0").strip(), "Operacao Tributavel")


def _retencao_issqn_panambi(valor_iss: str) -> str:
    if valor_iss not in ("", "0", "0,00"):
        return "Retido pelo Tomador"
    return "Nao Retido"


def _mun_incidencia_panambi(item: ItemServicoPanambi | None, dados: DadosNfsePanambi) -> str:
    if item and item.tributa_municipio_prestador.upper() == "S":
        return "Panambi/RS"
    if item and item.tributa_municipio_tomador.upper() == "S" and dados.tomador_uf:
        return dados.tomador_uf
    return "Panambi/RS"


def _montar_nfse_data_nacional(
    dados: DadosNfsePanambi,
    *,
    emit_nome: str = "",
) -> object:
    """Mapeia XML Panambi para NFSeData do layout nacional (pynfse-nacional)."""
    from pynfse_nacional.pdf_generator import IBSCBSTotals, NFSeData

    item = dados.itens[0] if dados.itens else None
    competencia = dados.data_fato or dados.data_emissao
    dh_emissao = f"{dados.data_emissao} {dados.hora_emissao}".strip()

    tomador_cnpj = ""
    tomador_cpf = ""
    if dados.tomador_tipo.upper() == "J":
        tomador_cnpj = dados.tomador_cnpj
    else:
        tomador_cpf = dados.tomador_cnpj

    iss_retido = item.valor_iss if item else "0,00"

    info_parts = []
    if dados.observacao:
        info_parts.append(dados.observacao)
    if dados.codigo_verificador:
        info_parts.append(f"Cód. verificação municipal: {dados.codigo_verificador}")
    if dados.link_autenticidade:
        info_parts.append(f"Autenticidade: {dados.link_autenticidade}")

    ibscbs_totals = None
    if dados.ibscbs_totais:
        ibscbs_totals = IBSCBSTotals(
            v_tot_nf=dados.ibscbs_totais.v_tot_nf,
            v_ibs_tot=dados.ibscbs_totais.v_ibs_tot,
            v_ibs_uf=dados.ibscbs_totais.v_ibs_uf,
            v_ibs_mun=dados.ibscbs_totais.v_ibs_mun,
            v_cbs=dados.ibscbs_totais.v_cbs,
        )

    return NFSeData(
        chave_acesso=dados.chave_nacional or dados.codigo_verificador,
        numero_nfse=dados.numero,
        competencia=competencia,
        data_hora_emissao=dh_emissao,
        serie_dps=dados.serie,
        emit_cnpj=dados.prestador_cnpj,
        emit_nome=emit_nome,
        emit_municipio="Panambi",
        emit_uf="RS",
        toma_cnpj=tomador_cnpj,
        toma_cpf=tomador_cpf,
        toma_nome=dados.tomador_razao or dados.tomador_fantasia,
        toma_email=dados.tomador_email,
        toma_endereco=_linha_endereco(dados),
        toma_municipio=dados.tomador_cidade,
        toma_uf=dados.tomador_uf,
        toma_cep=dados.tomador_cep,
        cod_trib_nac=_formatar_codigo_lc116(item.codigo) if item else "",
        cod_trib_mun=item.codigo if item else "",
        descricao_servico=item.descritivo if item else "",
        local_prestacao=item.codigo_local_prestacao if item else "",
        nbs=item.codigo_nbs if item else "",
        trib_issqn=_trib_issqn_panambi(item.situacao_tributaria if item else "0"),
        mun_incidencia=_mun_incidencia_panambi(item, dados),
        pais_resultado="Brasil",
        regime_especial="Nenhum",
        valor_servico=dados.valor_total,
        desconto_incond=dados.valor_desconto or "0,00",
        bc_issqn=(item.valor_tributavel if item else dados.valor_total) or "",
        aliquota=item.aliquota if item else "",
        retencao_issqn=_retencao_issqn_panambi(iss_retido),
        issqn_apurado=iss_retido or "0,00",
        irrf=dados.valor_ir or "0,00",
        cp=dados.valor_inss or "0,00",
        csll=dados.valor_csll or "0,00",
        pis=dados.valor_pis or "0,00",
        cofins=dados.valor_cofins or "0,00",
        valor_liquido=dados.valor_total,
        info_complementar="\n".join(info_parts),
        ibscbs_totals=ibscbs_totals,
    )


def gerar_pdf_nfse_panambi(
    xml_bytes: bytes,
    *,
    emit_nome: str = "",
) -> bytes | None:
    """
    Gera DANFSe no layout do portal nacional (DANFSe v1.0) a partir do XML Panambi.

    O XML municipal traz a chave nacional (`chave_acesso_nfse_nacional`); os campos
    são mapeados para o gerador oficial do pynfse-nacional.
    """
    if not eh_xml_nfse_panambi(xml_bytes):
        return None

    dados = _parse_nfse_panambi(xml_bytes)
    if not dados:
        return None

    try:
        from pynfse_nacional.pdf_generator import generate_danfse_pdf
    except ImportError:
        logger.warning(
            'pynfse-nacional[pdf] não instalado — instale com: pip install "pynfse-nacional[pdf]"'
        )
        return None

    try:
        nfse_data = _montar_nfse_data_nacional(dados, emit_nome=emit_nome)
        pdf_bytes = generate_danfse_pdf(nfse_data)
    except Exception as exc:
        logger.warning("Falha ao gerar DANFSe nacional a partir do XML Panambi: %s", exc)
        return None

    if pdf_bytes and pdf_bytes.lstrip(b"\xef\xbb\xbf").startswith(b"%PDF"):
        return pdf_bytes
    return None
