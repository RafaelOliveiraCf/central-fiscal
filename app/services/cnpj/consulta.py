"""Consulta CNPJ com fallback: CNPJ.ws → CNPJa → ReceitaWS."""

import re
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import CNPJA_API_KEY, CNPJ_WS_TOKEN, RECEITAWS_TOKEN
from app.models.empresa import limpar_cnpj


@dataclass
class DadosCnpj:
    cnpj: str
    razao_social: str
    nome_fantasia: str | None = None
    logradouro: str | None = None
    numero: str | None = None
    complemento: str | None = None
    bairro: str | None = None
    municipio: str | None = None
    uf: str | None = None
    cep: str | None = None
    cnae: str | None = None
    situacao_cadastral: str | None = None
    codigo_municipio: str | None = None
    inscricao_estadual: str | None = None
    situacao_inscricao_estadual: str | None = None
    api_fonte: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


class CnpjConsultaError(Exception):
    pass


def validar_cnpj(cnpj: str) -> str:
    c = limpar_cnpj(cnpj)
    if len(c) != 14:
        raise CnpjConsultaError("CNPJ deve conter 14 dígitos.")
    if c == c[0] * 14:
        raise CnpjConsultaError("CNPJ inválido.")
    return c


async def _consultar_cnpj_ws(cnpj: str) -> DadosCnpj | None:
    headers = {}
    if CNPJ_WS_TOKEN:
        headers["x_api_token"] = CNPJ_WS_TOKEN

    url = f"https://publica.cnpj.ws/cnpj/{cnpj}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers=headers)
        if resp.status_code == 404:
            return None
        if resp.status_code == 429:
            raise CnpjConsultaError("Limite da API CNPJ.ws atingido. Tente novamente em alguns minutos.")
        resp.raise_for_status()
        data = resp.json()

    estab = data.get("estabelecimento", {})
    cidade = estab.get("cidade", {}) or {}
    estado = estab.get("estado", {}) or {}
    atividade = estab.get("atividade_principal", {}) or {}

    situacao = estab.get("situacao_cadastral") or data.get("situacao_cadastral")
    if isinstance(situacao, dict):
        situacao = situacao.get("nome") or situacao.get("descricao")

    uf_sigla = estado.get("sigla")
    ie_numero, ie_situacao = _extrair_ie_cnpj_ws(estab, uf_sigla)

    return DadosCnpj(
        cnpj=cnpj,
        razao_social=data.get("razao_social", ""),
        nome_fantasia=estab.get("nome_fantasia") or data.get("nome_fantasia"),
        logradouro=estab.get("logradouro"),
        numero=estab.get("numero"),
        complemento=estab.get("complemento"),
        bairro=estab.get("bairro"),
        municipio=cidade.get("nome"),
        uf=estado.get("sigla"),
        cep=_limpar_cep(estab.get("cep")),
        cnae=str(atividade.get("id", "")) if atividade else None,
        situacao_cadastral=situacao,
        codigo_municipio=str(cidade.get("ibge_id", "")) if cidade.get("ibge_id") else None,
        inscricao_estadual=ie_numero,
        situacao_inscricao_estadual=ie_situacao,
        api_fonte="cnpj.ws",
        raw=data,
    )


async def _consultar_cnpja(cnpj: str) -> DadosCnpj | None:
    headers = {"Authorization": CNPJA_API_KEY} if CNPJA_API_KEY else {}
    url = f"https://api.cnpja.com/office/{cnpj}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers=headers)
        if resp.status_code in (404, 400):
            return None
        if resp.status_code == 429:
            raise CnpjConsultaError("Limite da API CNPJa atingido. Tente novamente em alguns minutos.")
        resp.raise_for_status()
        data = resp.json()

    company = data.get("company", data)
    address = data.get("address", {}) or {}
    status = data.get("status", {}) or {}
    main_activity = data.get("mainActivity", {}) or {}

    razao = company.get("name") if isinstance(company, dict) else data.get("name", "")
    if not razao and isinstance(company, dict):
        razao = company.get("razao_social", "")

    uf_sigla = address.get("state")
    ie_numero, ie_situacao = _extrair_ie_cnpja(data, uf_sigla)

    return DadosCnpj(
        cnpj=cnpj,
        razao_social=razao or data.get("razao_social", ""),
        nome_fantasia=data.get("alias") or data.get("nome_fantasia"),
        logradouro=address.get("street"),
        numero=address.get("number"),
        complemento=address.get("details"),
        bairro=address.get("district"),
        municipio=address.get("city"),
        uf=address.get("state"),
        cep=_limpar_cep(address.get("zip")),
        cnae=str(main_activity.get("id", "")) if main_activity else None,
        situacao_cadastral=status.get("text") or status.get("name"),
        codigo_municipio=str(address.get("municipality")) if address.get("municipality") else None,
        inscricao_estadual=ie_numero,
        situacao_inscricao_estadual=ie_situacao,
        api_fonte="cnpja",
        raw=data,
    )


async def _consultar_receitaws(cnpj: str) -> DadosCnpj | None:
    headers = {}
    if RECEITAWS_TOKEN:
        headers["Authorization"] = f"Bearer {RECEITAWS_TOKEN}"

    url = f"https://www.receitaws.com.br/v1/cnpj/{cnpj}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers=headers)
        if resp.status_code == 404:
            return None
        if resp.status_code == 429:
            raise CnpjConsultaError(
                "Limite da API ReceitaWS atingido (3 consultas/min no plano gratuito). Aguarde 1 minuto."
            )
        resp.raise_for_status()
        data = resp.json()

    if data.get("status") == "ERROR":
        return None

    atividade = data.get("atividade_principal", [{}])
    if isinstance(atividade, list) and atividade:
        cnae_raw = atividade[0].get("code", "")
        cnae = re.sub(r"\D", "", cnae_raw)[:7] if cnae_raw else None
    else:
        cnae = None

    return DadosCnpj(
        cnpj=cnpj,
        razao_social=data.get("nome", ""),
        nome_fantasia=data.get("fantasia"),
        logradouro=data.get("logradouro"),
        numero=data.get("numero"),
        complemento=data.get("complemento"),
        bairro=data.get("bairro"),
        municipio=data.get("municipio"),
        uf=data.get("uf"),
        cep=_limpar_cep(data.get("cep")),
        cnae=cnae,
        situacao_cadastral=data.get("situacao"),
        api_fonte="receitaws",
        raw=data,
    )


def _limpar_cep(cep: str | None) -> str | None:
    if not cep:
        return None
    return re.sub(r"\D", "", str(cep))


def _extrair_inscricao_estadual(
    inscricoes: list[dict[str, Any]] | None,
    uf: str | None,
) -> tuple[str | None, str | None]:
    """Escolhe a IE do estado da empresa; prioriza inscrição ativa."""
    if not inscricoes:
        return None, None

    uf_alvo = (uf or "").upper()
    candidatas: list[tuple[str, bool, str]] = []
    for item in inscricoes:
        if not isinstance(item, dict):
            continue
        numero = str(item.get("inscricao_estadual") or "").strip()
        if not numero:
            continue
        estado = item.get("estado") or {}
        sigla = str(estado.get("sigla") or "").upper()
        ativo = bool(item.get("ativo"))
        candidatas.append((sigla, ativo, numero))

    if not candidatas:
        return None, None

    def situacao_label(ativo: bool) -> str:
        return "Ativa" if ativo else "Inativa"

    for sigla, ativo, numero in candidatas:
        if sigla == uf_alvo and ativo:
            return numero, situacao_label(ativo)
    for sigla, ativo, numero in candidatas:
        if sigla == uf_alvo:
            return numero, situacao_label(ativo)
    for sigla, ativo, numero in candidatas:
        if ativo:
            return numero, situacao_label(ativo)

    sigla, ativo, numero = candidatas[0]
    return numero, situacao_label(ativo)


def _extrair_ie_cnpj_ws(estab: dict[str, Any], uf: str | None) -> tuple[str | None, str | None]:
    return _extrair_inscricao_estadual(estab.get("inscricoes_estaduais"), uf)


def _extrair_ie_cnpja(data: dict[str, Any], uf: str | None) -> tuple[str | None, str | None]:
    registrations = data.get("registrations") or data.get("inscricoes_estaduais")
    if isinstance(registrations, list):
        normalizadas: list[dict[str, Any]] = []
        for item in registrations:
            if not isinstance(item, dict):
                continue
            estado = item.get("state") or item.get("estado") or {}
            normalizadas.append(
                {
                    "inscricao_estadual": item.get("number")
                    or item.get("inscricao_estadual")
                    or item.get("ie"),
                    "ativo": item.get("enabled", item.get("ativo", True)),
                    "estado": {
                        "sigla": estado.get("abbreviation") or estado.get("sigla") or estado,
                    },
                }
            )
        return _extrair_inscricao_estadual(normalizadas, uf)
    return None, None


async def consultar_cnpj(cnpj_input: str) -> DadosCnpj:
    cnpj = validar_cnpj(cnpj_input)
    erros: list[str] = []

    for nome, func in [
        ("CNPJ.ws", _consultar_cnpj_ws),
        ("CNPJa", _consultar_cnpja),
        ("ReceitaWS", _consultar_receitaws),
    ]:
        try:
            resultado = await func(cnpj)
            if resultado and resultado.razao_social:
                return resultado
        except CnpjConsultaError:
            raise
        except httpx.HTTPError as e:
            erros.append(f"{nome}: erro de conexão ({e})")
        except Exception as e:
            erros.append(f"{nome}: {e}")

    msg = "CNPJ não encontrado nas APIs consultadas."
    if erros:
        msg += " Detalhes: " + "; ".join(erros)
    raise CnpjConsultaError(msg)
