"""Traduz mensagens técnicas de captura para português claro."""

from __future__ import annotations

import re

_REGRAS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"consumo indevido|cstat.?656|656", re.I),
        "A SEFAZ limitou as consultas (consumo indevido). Aguarde cerca de 1 hora e tente novamente.",
    ),
    (
        re.compile(r"429|rate.?limit|too many requests|limite.*requis", re.I),
        "O portal fiscal limitou o número de consultas. A captura fará uma pausa e tentará de novo.",
    ),
    (
        re.compile(r"ssl|certificate verify|certificado.*inv[aá]lido|certificado.*expir", re.I),
        "Problema no certificado digital. Verifique validade, token conectado e vínculo com a empresa.",
    ),
    (
        re.compile(r"timeout|timed out|time out", re.I),
        "A consulta demorou demais e foi interrompida. Verifique internet e tente novamente.",
    ),
    (
        re.compile(r"connection refused|connection reset|network|sem conex|unreachable", re.I),
        "Sem conexão com o servidor fiscal. Verifique internet, firewall e proxy.",
    ),
    (
        re.compile(r"401|403|unauthorized|forbidden|acesso negado", re.I),
        "Acesso negado pelo portal fiscal. Confira certificado, credenciais Panambi ou permissões do e-CAC.",
    ),
    (
        re.compile(r"sem certificado|certificado.*n[aã]o encontrado|thumbprint", re.I),
        "Certificado digital não encontrado ou não vinculado à empresa.",
    ),
    (
        re.compile(r"panambi|atende\.net", re.I),
        "Falha na consulta Panambi. Configure usuário e senha em Certificados → Panambi.",
    ),
    (
        re.compile(r"adn|nfse nacional", re.I),
        "Falha na consulta NFSe Nacional (ADN). Verifique certificado da empresa e limites do portal.",
    ),
    (
        re.compile(r"nfe|nfce|sefaz", re.I),
        "Falha na consulta NFe/NFC-e. Verifique certificado e aguarde se a SEFAZ estiver limitando consultas.",
    ),
    (
        re.compile(r"cte|conhecimento", re.I),
        "Falha na consulta CTe. Verifique certificado da empresa e conexão com a SEFAZ.",
    ),
]


def humanizar_erro_captura(mensagem: str) -> str:
    """Retorna mensagem mais clara para exibição na UI, preservando contexto útil."""
    texto = (mensagem or "").strip()
    if not texto:
        return "Ocorreu um erro desconhecido na captura."

    if texto.startswith("Erro inesperado na captura:"):
        causa = texto.split(":", 1)[1].strip()
        return humanizar_erro_captura(causa)

    partes = [p.strip() for p in re.split(r"\s*\|\s*", texto) if p.strip()]
    if len(partes) > 1:
        return " | ".join(humanizar_erro_captura(p) for p in partes)

    for padrao, traducao in _REGRAS:
        if padrao.search(texto):
            if ":" in texto and len(texto) < 180:
                return texto
            return traducao

    if len(texto) > 220:
        return texto[:217].rstrip() + "…"
    return texto
