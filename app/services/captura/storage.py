"""Organização de arquivos XML/PDF por empresa, competência, modelo e papel."""

import re
from pathlib import Path

from app.config import DOCUMENTOS_FISCAIS_DIR
from app.models.captura import PapelNota, TipoDocumento

_CARACTERES_INVALIDOS = re.compile(r'[<>:"/\\|?*]')

_MODELOS: dict[str, str] = {
    TipoDocumento.NFSE.value: "NFSe",
    TipoDocumento.NFE.value: "NFe",
    TipoDocumento.NFCE.value: "NFCe",
    TipoDocumento.CTE.value: "CTe",
}

_PAPEIS = {PapelNota.PRESTADOR.value, PapelNota.TOMADOR.value}


def sanitizar_nome_pasta(nome: str) -> str:
    """Remove caracteres inválidos para pastas no Windows."""
    limpo = _CARACTERES_INVALIDOS.sub("", (nome or "").strip())
    limpo = re.sub(r"\s+", " ", limpo)
    return limpo[:120] or "Sem nome"


def _parse_competencia(competencia: str) -> tuple[str, str]:
    """Retorna (ano, mês) a partir de MM/AAAA."""
    partes = (competencia or "").strip().split("/")
    if len(partes) != 2 or not partes[0].isdigit() or not partes[1].isdigit():
        raise ValueError(f"Competência inválida: {competencia!r}. Use MM/AAAA.")
    mes = f"{int(partes[0]):02d}"
    ano = partes[1]
    return ano, mes


def _normalizar_papel(papel: str) -> str:
    valor = (papel or PapelNota.TOMADOR.value).strip().lower()
    return valor if valor in _PAPEIS else PapelNota.TOMADOR.value


def _normalizar_modelo(tipo: str) -> str:
    valor = (tipo or "").strip().lower()
    return _MODELOS.get(valor, sanitizar_nome_pasta(valor) or "Outros")


def diretorio_competencia(
    nome_empresa: str,
    competencia: str,
    tipo: str,
    papel: str,
) -> Path:
    """Documentos Fiscais/{empresa}/{ano}/{mês}/{modelo}/{prestador|tomador}/"""
    ano, mes = _parse_competencia(competencia)
    base = (
        DOCUMENTOS_FISCAIS_DIR
        / sanitizar_nome_pasta(nome_empresa)
        / ano
        / mes
        / _normalizar_modelo(tipo)
        / _normalizar_papel(papel)
    )
    base.mkdir(parents=True, exist_ok=True)
    return base


def diretorio_xml(
    nome_empresa: str,
    competencia: str,
    tipo: str,
    papel: str,
) -> Path:
    pasta = diretorio_competencia(nome_empresa, competencia, tipo, papel) / "xml"
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def diretorio_pdf(
    nome_empresa: str,
    competencia: str,
    tipo: str,
    papel: str,
) -> Path:
    pasta = diretorio_competencia(nome_empresa, competencia, tipo, papel) / "pdf"
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def salvar_xml(
    nome_empresa: str,
    competencia: str,
    chave: str,
    conteudo: bytes,
    papel: str = PapelNota.TOMADOR.value,
    tipo: str = TipoDocumento.NFSE.value,
) -> Path:
    destino = diretorio_xml(nome_empresa, competencia, tipo, papel) / f"{chave}.xml"
    destino.write_bytes(conteudo)
    return destino


def salvar_pdf(
    nome_empresa: str,
    competencia: str,
    chave: str,
    conteudo: bytes,
    papel: str = PapelNota.TOMADOR.value,
    tipo: str = TipoDocumento.NFSE.value,
) -> Path:
    destino = diretorio_pdf(nome_empresa, competencia, tipo, papel) / f"{chave}.pdf"
    destino.write_bytes(conteudo)
    return destino


def salvar_xml_e_pdf(
    nome_empresa: str,
    competencia: str,
    chave: str,
    xml_bytes: bytes,
    pdf_bytes: bytes | None,
    papel: str = PapelNota.TOMADOR.value,
    tipo: str = TipoDocumento.NFSE.value,
) -> tuple[Path, Path | None]:
    """Grava XML e PDF no mesmo par de pastas (xml/ e pdf/)."""
    caminho_xml = salvar_xml(nome_empresa, competencia, chave, xml_bytes, papel, tipo)
    caminho_pdf = None
    if pdf_bytes:
        caminho_pdf = salvar_pdf(nome_empresa, competencia, chave, pdf_bytes, papel, tipo)
    return caminho_xml, caminho_pdf


def caminho_relativo(caminho: Path) -> str:
    try:
        return str(caminho.relative_to(DOCUMENTOS_FISCAIS_DIR))
    except ValueError:
        return str(caminho)
