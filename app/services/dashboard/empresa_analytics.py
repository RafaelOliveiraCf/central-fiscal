"""Métricas analíticas por empresa para o dashboard (notas/mês, faturamento, retenções)."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime

from sqlalchemy.orm import Session

from app.config import DOCUMENTOS_FISCAIS_DIR
from app.models.captura import DocumentoFiscal, PapelNota, TipoDocumento
from app.models.empresa import Empresa
from app.services.auth.scope import empresas_query, ids_empresas_usuario, obter_empresa
from app.utils.formatadores import label_tipo_documento, formatar_moeda_br

_MESES = (
    "Jan", "Fev", "Mar", "Abr", "Mai", "Jun",
    "Jul", "Ago", "Set", "Out", "Nov", "Dez",
)

_TAG_FATURAMENTO = {
    TipoDocumento.NFSE.value: ("vServ", "vLiq", "vTotNF"),
    TipoDocumento.NFSE_PANAMBI.value: ("ValorServicos", "ValorLiquidoNfse", "vServ"),
    TipoDocumento.NFE.value: ("vNF",),
    TipoDocumento.NFCE.value: ("vNF",),
    TipoDocumento.CTE.value: ("vTPrest", "vRec"),
}

_TAGS_RETENCAO_TOTAL = ("vTotalRet",)
_TAGS_RETENCAO_DETALHE = (
    ("vRetIRRF", "IRRF"),
    ("vRetCSLL", "CSLL"),
    ("vRetPIS", "PIS"),
    ("vRetCOFINS", "COFINS"),
    ("vRetINSS", "INSS"),
)


def _mes_competencia(competencia: str | None) -> int | None:
    if not competencia or "/" not in competencia:
        return None
    parte = competencia.split("/", 1)[0].strip()
    if not parte.isdigit():
        return None
    mes = int(parte)
    return mes if 1 <= mes <= 12 else None


def _ano_competencia(competencia: str | None) -> int | None:
    if not competencia or "/" not in competencia:
        return None
    parte = competencia.split("/", 1)[1].strip()
    if not parte.isdigit():
        return None
    return int(parte)


def _mes_documento(doc: DocumentoFiscal) -> int | None:
    mes = _mes_competencia(doc.competencia)
    if mes is not None:
        return mes
    if doc.data_emissao:
        return doc.data_emissao.month
    return None


def _ano_documento(doc: DocumentoFiscal) -> int | None:
    ano = _ano_competencia(doc.competencia)
    if ano is not None:
        return ano
    if doc.data_emissao:
        return doc.data_emissao.year
    return None


def _extrair_valor(xml: str, tags: tuple[str, ...]) -> float:
    for tag in tags:
        match = re.search(rf"<(?:\w+:)?{re.escape(tag)}>([0-9.,]+)</", xml)
        if match:
            texto = match.group(1).replace(",", ".")
            try:
                return float(texto)
            except ValueError:
                continue
    return 0.0


def _extrair_retencoes(xml: str) -> tuple[float, dict[str, float]]:
    detalhe: dict[str, float] = {}
    for tag, rotulo in _TAGS_RETENCAO_DETALHE:
        valor = _extrair_valor(xml, (tag,))
        if valor > 0:
            detalhe[rotulo] = detalhe.get(rotulo, 0.0) + valor

    total_ret = _extrair_valor(xml, _TAGS_RETENCAO_TOTAL)
    total_fed = _extrair_valor(xml, ("vTotTribFed",))
    total_mun = _extrair_valor(xml, ("vTotTribMun",))
    iss = _extrair_valor(xml, ("vISSQN",))

    tem_federal = any(
        detalhe.get(chave, 0) > 0
        for chave in ("IRRF", "CSLL", "PIS", "COFINS", "INSS")
    )

    if not tem_federal:
        referencia_fed = total_ret if total_ret > 0 else total_fed
        if referencia_fed > 0:
            pis = _extrair_valor(xml, ("vPis",))
            cofins = _extrair_valor(xml, ("vCofins",))
            soma_pis_cofins = round(pis + cofins, 2)
            if soma_pis_cofins > 0 and abs(soma_pis_cofins - referencia_fed) < 0.05:
                if pis > 0:
                    detalhe["PIS"] = pis
                if cofins > 0:
                    detalhe["COFINS"] = cofins
            elif total_fed > 0:
                detalhe["Tributos federais"] = total_fed
            elif total_ret > 0:
                detalhe["Outros"] = total_ret

    iss_retido = (
        re.search(r"<(?:\w+:)?tpRetISSQN>1</", xml) is not None
        and total_mun > 0
        and iss > 0
        and abs(iss - total_mun) < 0.05
    )
    if iss_retido:
        detalhe["ISS"] = detalhe.get("ISS", 0.0) + iss
    elif total_mun > 0 and "ISS" not in detalhe:
        detalhe["Tributos municipais"] = detalhe.get("Tributos municipais", 0.0) + total_mun

    if detalhe:
        total = round(sum(detalhe.values()), 2)
    else:
        total = 0.0

    return total, detalhe


def _valor_documento(xml: str, tipo: str) -> float:
    tags = _TAG_FATURAMENTO.get(tipo, ())
    return _extrair_valor(xml, tags)


def _faturamento_documento(doc: DocumentoFiscal, xml: str) -> float:
    if doc.papel != PapelNota.PRESTADOR.value:
        return 0.0
    return _valor_documento(xml, doc.tipo)


def _volume_recebido_documento(doc: DocumentoFiscal, xml: str) -> float:
    if doc.papel != PapelNota.TOMADOR.value:
        return 0.0
    return _valor_documento(xml, doc.tipo)


def listar_empresas_dashboard(db: Session) -> list[dict]:
    empresas = empresas_query(db).order_by(Empresa.razao_social).all()
    return [
        {
            "id": e.id,
            "razao_social": e.razao_social,
            "cnpj": e.cnpj,
        }
        for e in empresas
    ]


def ranking_faturamento_empresas(
    db: Session,
    ano: int | None = None,
    limite: int = 8,
) -> list[dict]:
    """Ranking de empresas por faturamento (notas emitidas / prestador) no ano."""
    ano_ref = ano or datetime.now().year
    nomes = {
        e.id: e.razao_social
        for e in empresas_query(db).all()
    }
    empresa_ids = set(nomes)
    totais: dict[int, dict[str, float | int]] = defaultdict(
        lambda: {"faturamento": 0.0, "notas_emitidas": 0}
    )

    documentos = (
        db.query(DocumentoFiscal)
        .filter(
            DocumentoFiscal.papel == PapelNota.PRESTADOR.value,
            DocumentoFiscal.empresa_id.in_(empresa_ids),
        )
        .all()
    )

    for doc in documentos:
        if _ano_documento(doc) != ano_ref:
            continue
        if not doc.caminho_xml:
            continue
        caminho = DOCUMENTOS_FISCAIS_DIR / doc.caminho_xml
        if not caminho.is_file():
            continue
        try:
            xml = caminho.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        valor = _faturamento_documento(doc, xml)
        if valor <= 0:
            continue

        totais[doc.empresa_id]["faturamento"] += valor
        totais[doc.empresa_id]["notas_emitidas"] += 1

    ranking = sorted(
        totais.items(),
        key=lambda item: item[1]["faturamento"],
        reverse=True,
    )[:limite]

    return [
        {
            "empresa_id": empresa_id,
            "razao_social": nomes.get(empresa_id, "—"),
            "faturamento": round(dados["faturamento"], 2),
            "faturamento_fmt": formatar_moeda_br(dados["faturamento"]),
            "notas_emitidas": int(dados["notas_emitidas"]),
        }
        for empresa_id, dados in ranking
        if dados["faturamento"] > 0
    ]


def analisar_empresa(db: Session, empresa_id: int, ano: int | None = None) -> dict | None:
    empresa = obter_empresa(db, empresa_id)
    if not empresa:
        return None

    ano_ref = ano or datetime.now().year
    documentos = (
        db.query(DocumentoFiscal)
        .filter(DocumentoFiscal.empresa_id == empresa_id)
        .all()
    )

    notas_por_mes = [0] * 12
    notas_por_tipo: dict[str, int] = defaultdict(int)
    faturamento_por_mes = [0.0] * 12
    volume_recebido_por_mes = [0.0] * 12
    volume_por_mes = [0.0] * 12
    retencoes_por_mes = [0.0] * 12
    retencoes_detalhe: dict[str, float] = defaultdict(float)

    total_notas_ano = 0
    faturamento_anual = 0.0
    volume_recebido_anual = 0.0
    volume_total_anual = 0.0
    retencoes_anuais = 0.0
    xmls_lidos = 0
    xmls_ausentes = 0

    for doc in documentos:
        if _ano_documento(doc) != ano_ref:
            continue

        mes = _mes_documento(doc)
        if mes is None:
            continue

        idx = mes - 1
        notas_por_mes[idx] += 1
        notas_por_tipo[doc.tipo] += 1
        total_notas_ano += 1

        if not doc.caminho_xml:
            xmls_ausentes += 1
            continue

        caminho = DOCUMENTOS_FISCAIS_DIR / doc.caminho_xml
        if not caminho.is_file():
            xmls_ausentes += 1
            continue

        try:
            xml = caminho.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            xmls_ausentes += 1
            continue

        xmls_lidos += 1
        faturamento = _faturamento_documento(doc, xml)
        volume_recebido = _volume_recebido_documento(doc, xml)
        volume_doc = faturamento + volume_recebido

        if faturamento > 0:
            faturamento_anual += faturamento
            faturamento_por_mes[idx] += faturamento
        if volume_recebido > 0:
            volume_recebido_anual += volume_recebido
            volume_recebido_por_mes[idx] += volume_recebido
        if volume_doc > 0:
            volume_total_anual += volume_doc
            volume_por_mes[idx] += volume_doc

        total_doc_ret, retencoes = _extrair_retencoes(xml)
        if total_doc_ret > 0:
            retencoes_anuais += total_doc_ret
            retencoes_por_mes[idx] += total_doc_ret
            for chave, valor in retencoes.items():
                retencoes_detalhe[chave] += valor

    tipos_ordenados = sorted(
        (
            {
                "tipo": tipo,
                "label": label_tipo_documento(tipo),
                "total": qtd,
            }
            for tipo, qtd in notas_por_tipo.items()
        ),
        key=lambda item: item["total"],
        reverse=True,
    )

    retencoes_lista = [
        {"label": label, "valor": round(valor, 2)}
        for label, valor in sorted(
            retencoes_detalhe.items(),
            key=lambda item: item[1],
            reverse=True,
        )
        if valor > 0
    ]

    return {
        "empresa": {
            "id": empresa.id,
            "razao_social": empresa.razao_social,
            "cnpj": empresa.cnpj,
        },
        "ano": ano_ref,
        "meses": list(_MESES),
        "notas_por_mes": notas_por_mes,
        "notas_por_tipo": tipos_ordenados,
        "total_notas_ano": total_notas_ano,
        "faturamento_anual": round(faturamento_anual, 2),
        "volume_recebido_anual": round(volume_recebido_anual, 2),
        "volume_total_anual": round(volume_total_anual, 2),
        "faturamento_por_mes": [round(v, 2) for v in faturamento_por_mes],
        "volume_recebido_por_mes": [round(v, 2) for v in volume_recebido_por_mes],
        "volume_por_mes": [round(v, 2) for v in volume_por_mes],
        "retencoes_anuais": round(retencoes_anuais, 2),
        "retencoes_por_mes": [round(v, 2) for v in retencoes_por_mes],
        "retencoes_detalhe": retencoes_lista,
        "meta": {
            "xmls_lidos": xmls_lidos,
            "xmls_ausentes": xmls_ausentes,
            "tem_emitidas": faturamento_anual > 0,
            "tem_recebidas": volume_recebido_anual > 0,
            "volume_nota": (
                "Volume financeiro soma valores dos XMLs: emitidas (prestador) "
                "e recebidas (tomador)."
            ),
        },
    }
