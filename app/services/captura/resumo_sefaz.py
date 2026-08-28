"""Resumo de consultas SEFAZ para diagnóstico quando a captura não encontra notas."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.models.captura import TipoDocumento
from app.models.empresa import Empresa, STATUS_CERTIFICADO_VALIDO


@dataclass
class ConsultaSefazResumo:
    rota: str
    cstat: str
    motivo: str
    docs_retornados: int = 0
    ult_nsu: str = ""


@dataclass
class ResumoCapturaVazia:
    resumos: list[ConsultaSefazResumo] = field(default_factory=list)
    tipos: list[str] = field(default_factory=list)
    competencia: str = ""


def registrar_consulta_sefaz(
    resumos: list[ConsultaSefazResumo] | None,
    *,
    rota: str,
    cstat: str,
    motivo: str,
    docs_retornados: int,
    ult_nsu: str,
) -> None:
    if resumos is None:
        return
    resumos.append(
        ConsultaSefazResumo(
            rota=rota,
            cstat=cstat or "—",
            motivo=(motivo or "").strip(),
            docs_retornados=docs_retornados,
            ult_nsu=ult_nsu or "",
        )
    )


def _rotulo_cstat(cstat: str) -> str:
    return {
        "117": "nenhum documento na distribuição",
        "137": "sem novos documentos",
        "138": "documentos localizados",
        "8002": "contador não autorizado",
    }.get(cstat, "consulta encerrada")


def formatar_resumo_sefaz(resumos: list[ConsultaSefazResumo], *, max_itens: int = 3) -> str:
    if not resumos:
        return ""
    partes: list[str] = []
    for item in resumos[:max_itens]:
        trecho = f"{item.rota} [{item.cstat}]: {_rotulo_cstat(item.cstat)}"
        if item.motivo and item.motivo.lower() not in trecho.lower():
            trecho += f" — {item.motivo}"
        partes.append(trecho)
    if len(resumos) > max_itens:
        partes.append(f"+{len(resumos) - max_itens} consulta(s)")
    return " | ".join(partes)


def montar_dicas_sem_documentos(
    empresa: Empresa,
    tipos: list[str],
    competencia: str,
    resumos: list[ConsultaSefazResumo] | None = None,
) -> str:
    """Sugestões quando a captura termina sem XMLs nem notas já existentes."""
    dicas: list[str] = []
    tem_cert = empresa.certificado_status in STATUS_CERTIFICADO_VALIDO
    uf = (empresa.uf or "").upper()
    tipos_set = set(tipos)

    if competencia:
        dicas.append(
            f"A coluna «Notas (comp.)» só conta documentos da competência {competencia}; "
            "notas de outros meses aparecem no dashboard após serem baixadas."
        )

    if TipoDocumento.NFSE.value in tipos_set and not tem_cert:
        dicas.append(
            "NFSe nacional exige e-CNPJ da empresa — instale o certificado e atualize em Certificados."
        )
    elif TipoDocumento.NFSE.value not in tipos_set and not tem_cert and uf in ("RS", "SC"):
        dicas.append(
            "Se as notas forem NFSe (serviço), marque «NFSe Nacional» após vincular o e-CNPJ da empresa."
        )

    if tipos_set.intersection(
        {TipoDocumento.NFE_RS.value, TipoDocumento.NFE_SC.value, TipoDocumento.NFE.value}
    ):
        if uf in ("RS", "SC"):
            dicas.append(
                f"Rotas {uf} usam o certificado do contador — confira autorização e-CAC "
                "«NF-e - Download XML para Contabilistas» para este CNPJ."
            )

    if resumos:
        cstats = {r.cstat for r in resumos}
        if "8002" in cstats:
            dicas.append(
                "SEFAZ retornou 8002: o contador ainda não está autorizado para baixar XML desta empresa."
            )
        elif cstats <= {"117", "137", ""}:
            dicas.append(
                "A SEFAZ não retornou NFe/NFC-e para este CNPJ — confirme se a empresa emite "
                "nota eletrônica estadual ou se as notas são apenas de serviço (NFSe)."
            )

    if not dicas:
        return "Nenhum documento novo encontrado na SEFAZ para os filtros selecionados."

    return "Nenhum documento novo encontrado. " + " ".join(dicas[:3])
