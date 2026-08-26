"""Relatório Excel de retenções por empresa e competência."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font
from sqlalchemy.orm import Session

from app.config import DOCUMENTOS_FISCAIS_DIR
from app.models.captura import DocumentoFiscal
from app.models.empresa import Empresa, formatar_cnpj
from app.services.auth.scope import empresas_query, obter_empresa
from app.services.dashboard.empresa_analytics import (
    _ano_documento,
    _extrair_retencoes,
    _valor_documento,
)
from app.utils.formatadores import label_tipo_documento

TRIBUTOS = ("IRRF", "CSLL", "PIS", "COFINS", "INSS", "ISS")
TRIBUTOS_EXCEL = (*TRIBUTOS, "Outros", "Total")


@dataclass
class LinhaRetencao:
    empresa_id: int
    razao_social: str
    cnpj: str
    competencia: str
    tipo: str
    tipo_label: str
    numero: str
    chave_acesso: str
    papel: str
    valor_documento: float
    tributos: dict[str, float] = field(default_factory=dict)

    @property
    def total_retencoes(self) -> float:
        return round(sum(self.tributos.values()), 2)


def _normalizar_competencia(valor: str | None) -> str | None:
    if not valor:
        return None
    texto = valor.strip()
    if re.fullmatch(r"\d{2}/\d{4}", texto):
        return texto
    return None


def _mapear_tributos(detalhe: dict[str, float]) -> dict[str, float]:
    resultado = {t: 0.0 for t in TRIBUTOS}
    outros = 0.0
    for chave, valor in detalhe.items():
        if valor <= 0:
            continue
        if chave in resultado:
            resultado[chave] += valor
        elif chave in ("Tributos federais", "Tributos municipais", "Outros", "Total retido"):
            outros += valor
        else:
            outros += valor
    if outros > 0:
        resultado["Outros"] = round(outros, 2)
    return {k: round(v, 2) for k, v in resultado.items() if v > 0}


def coletar_linhas_retencoes(
    db: Session,
    *,
    empresa_id: int | None = None,
    competencia: str | None = None,
    ano: int | None = None,
    apenas_com_retencao: bool = True,
) -> list[LinhaRetencao]:
    competencia_ref = _normalizar_competencia(competencia)
    if competencia and not competencia_ref:
        raise ValueError("Competência inválida. Use o formato MM/AAAA.")

    empresas = {e.id: e for e in empresas_query(db).all()}
    empresa_ids = list(empresas)

    query = db.query(DocumentoFiscal)
    if empresa_id is not None:
        if empresa_id not in empresas:
            raise ValueError("Empresa não encontrada.")
        query = query.filter(DocumentoFiscal.empresa_id == empresa_id)
    elif empresa_ids:
        query = query.filter(DocumentoFiscal.empresa_id.in_(empresa_ids))
    else:
        return []
    documentos = query.order_by(
        DocumentoFiscal.empresa_id,
        DocumentoFiscal.competencia,
        DocumentoFiscal.id,
    ).all()

    linhas: list[LinhaRetencao] = []

    for doc in documentos:
        if competencia_ref and doc.competencia != competencia_ref:
            continue
        if ano is not None and _ano_documento(doc) != ano:
            continue

        empresa = empresas.get(doc.empresa_id)
        if not empresa:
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

        total_ret, detalhe = _extrair_retencoes(xml)
        tributos = _mapear_tributos(detalhe)
        if apenas_com_retencao and total_ret <= 0 and not tributos:
            continue

        linhas.append(
            LinhaRetencao(
                empresa_id=doc.empresa_id,
                razao_social=empresa.razao_social,
                cnpj=formatar_cnpj(empresa.cnpj),
                competencia=doc.competencia or "—",
                tipo=doc.tipo,
                tipo_label=label_tipo_documento(doc.tipo),
                numero=doc.numero or "—",
                chave_acesso=doc.chave_acesso,
                papel=doc.papel,
                valor_documento=round(_valor_documento(xml, doc.tipo), 2),
                tributos=tributos,
            )
        )

    return linhas


def _agregar_resumo(linhas: list[LinhaRetencao]) -> list[dict]:
    grupos: dict[tuple[int, str, str], dict] = {}

    for linha in linhas:
        chave = (linha.empresa_id, linha.razao_social, linha.competencia)
        if chave not in grupos:
            grupos[chave] = {
                "empresa_id": linha.empresa_id,
                "razao_social": linha.razao_social,
                "cnpj": linha.cnpj,
                "competencia": linha.competencia,
                "qtd_notas": 0,
                "valor_documentos": 0.0,
                **{t: 0.0 for t in TRIBUTOS_EXCEL},
            }
        item = grupos[chave]
        item["qtd_notas"] += 1
        item["valor_documentos"] += linha.valor_documento
        for trib, valor in linha.tributos.items():
            item[trib] = item.get(trib, 0.0) + valor
        item["Total"] = round(
            sum(item.get(t, 0.0) for t in (*TRIBUTOS, "Outros")),
            2,
        )

    resultado = sorted(
        grupos.values(),
        key=lambda r: (r["razao_social"], r["competencia"]),
    )
    for item in resultado:
        item["valor_documentos"] = round(item["valor_documentos"], 2)
        for trib in (*TRIBUTOS, "Outros", "Total"):
            item[trib] = round(item.get(trib, 0.0), 2)
    return resultado


def _escrever_cabecalho(ws, colunas: list[str]) -> None:
    ws.append(colunas)
    for cell in ws[1]:
        cell.font = Font(bold=True)


def _ajustar_larguras(ws, larguras: dict[str, float]) -> None:
    for col, width in larguras.items():
        ws.column_dimensions[col].width = width


def gerar_relatorio_retencoes_excel(
    db: Session,
    *,
    empresa_id: int | None = None,
    competencia: str | None = None,
    ano: int | None = None,
) -> tuple[bytes, str]:
    linhas = coletar_linhas_retencoes(
        db,
        empresa_id=empresa_id,
        competencia=competencia,
        ano=ano,
        apenas_com_retencao=True,
    )
    if not linhas:
        raise ValueError("Nenhuma retenção encontrada para os filtros informados.")

    resumo = _agregar_resumo(linhas)
    wb = Workbook()

    ws_resumo = wb.active
    ws_resumo.title = "Resumo"
    cols_resumo = [
        "Empresa",
        "CNPJ",
        "Competência",
        "Qtd notas",
        "Valor documentos",
        *TRIBUTOS_EXCEL,
    ]
    _escrever_cabecalho(ws_resumo, cols_resumo)
    for item in resumo:
        ws_resumo.append([
            item["razao_social"],
            item["cnpj"],
            item["competencia"],
            item["qtd_notas"],
            item["valor_documentos"],
            *[item.get(t, 0.0) for t in TRIBUTOS_EXCEL],
        ])

    ws_det = wb.create_sheet("Notas")
    cols_det = [
        "Empresa",
        "CNPJ",
        "Competência",
        "Tipo",
        "Número",
        "Chave",
        "Papel",
        "Valor documento",
        *TRIBUTOS_EXCEL,
    ]
    _escrever_cabecalho(ws_det, cols_det)
    for linha in linhas:
        ws_det.append([
            linha.razao_social,
            linha.cnpj,
            linha.competencia,
            linha.tipo_label,
            linha.numero,
            linha.chave_acesso,
            linha.papel,
            linha.valor_documento,
            *[linha.tributos.get(t, 0.0) for t in TRIBUTOS],
            linha.tributos.get("Outros", 0.0),
            linha.total_retencoes,
        ])

    _ajustar_larguras(ws_resumo, {
        "A": 36, "B": 20, "C": 12, "D": 10, "E": 16,
        "F": 12, "G": 12, "H": 12, "I": 12, "J": 12, "K": 12, "L": 12,
    })
    _ajustar_larguras(ws_det, {
        "A": 32, "B": 20, "C": 12, "D": 12, "E": 12, "F": 44, "G": 12, "H": 14,
        "I": 12, "J": 12, "K": 12, "L": 12, "M": 12, "N": 12, "O": 12,
    })

    buf = BytesIO()
    wb.save(buf)

    nome = _nome_arquivo(empresa_id, competencia, ano, db)
    return buf.getvalue(), nome


def _nome_arquivo(
    empresa_id: int | None,
    competencia: str | None,
    ano: int | None,
    db: Session,
) -> str:
    partes = ["retencoes"]
    if empresa_id:
        emp = obter_empresa(db, empresa_id, ativo=None)
        if emp:
            sufixo = re.sub(r"\W+", "_", emp.razao_social[:20]).strip("_").lower()
            if sufixo:
                partes.append(sufixo)
    if competencia:
        partes.append(competencia.replace("/", "-"))
    elif ano:
        partes.append(str(ano))
    else:
        partes.append(datetime.now().strftime("%Y%m%d"))
    return "-".join(partes) + ".xlsx"
