"""Consulta CNPJ com rotação entre APIs, cache e tolerância a limites."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Awaitable

import httpx

from app.config import (
    CNPJA_API_KEY,
    CNPJ_BRASILAPI_COOLDOWN_429,
    CNPJ_BRASILAPI_INTERVALO,
    CNPJ_CNPJA_COOLDOWN_429,
    CNPJ_RECEITAWS_COOLDOWN_429,
    CNPJ_RECEITAWS_INTERVALO,
    CNPJ_WS_COOLDOWN_429,
    CNPJ_WS_TOKEN,
    RECEITAWS_TOKEN,
)
from app.models.empresa import limpar_cnpj
from app.services.cnpj.cache import guardar as cache_guardar, obter as cache_obter
from app.services.cnpj.rate_limit import (
    provider_disponivel,
    registrar_chamada,
    registrar_cooldown,
    segundos_ate_liberar,
)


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


class CnpjRateLimitError(CnpjConsultaError):
    def __init__(self, provider_id: str, cooldown_seg: float, mensagem: str) -> None:
        self.provider_id = provider_id
        self.cooldown_seg = cooldown_seg
        super().__init__(mensagem)


@dataclass(frozen=True)
class _Provider:
    id: str
    nome: str
    func: Callable[[str], Awaitable[DadosCnpj | None]]
    intervalo_minimo: float = 0.0
    cooldown_429: float = 600.0
    requer_token: str | None = None

    def habilitado(self) -> bool:
        if not self.requer_token:
            return True
        from app.config import CNPJ_WS_TOKEN, CNPJA_API_KEY, RECEITAWS_TOKEN

        tokens = {
            "CNPJ_WS_TOKEN": CNPJ_WS_TOKEN,
            "CNPJA_API_KEY": CNPJA_API_KEY,
            "RECEITAWS_TOKEN": RECEITAWS_TOKEN,
        }
        return bool(tokens.get(self.requer_token, ""))


def validar_cnpj(cnpj: str) -> str:
    c = limpar_cnpj(cnpj)
    if len(c) != 14:
        raise CnpjConsultaError("CNPJ deve conter 14 dígitos.")
    if c == c[0] * 14:
        raise CnpjConsultaError("CNPJ inválido.")
    return c


def _dados_from_cache(raw: dict[str, Any]) -> DadosCnpj:
    raw_copy = dict(raw)
    raw_payload = raw_copy.pop("raw", {})
    return DadosCnpj(raw=raw_payload or {}, **raw_copy)


def _dados_to_cache(dados: DadosCnpj) -> dict[str, Any]:
    payload = asdict(dados)
    return payload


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
            raise CnpjRateLimitError(
                "cnpj_ws",
                CNPJ_WS_COOLDOWN_429,
                "Limite da API CNPJ.ws atingido.",
            )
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
    if not CNPJA_API_KEY:
        return None
    headers = {"Authorization": CNPJA_API_KEY}
    url = f"https://api.cnpja.com/office/{cnpj}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers=headers)
        if resp.status_code in (404, 400):
            return None
        if resp.status_code == 429:
            raise CnpjRateLimitError(
                "cnpja",
                CNPJ_CNPJA_COOLDOWN_429,
                "Limite da API CNPJa atingido.",
            )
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
            raise CnpjRateLimitError(
                "receitaws",
                CNPJ_RECEITAWS_COOLDOWN_429,
                "Limite da API ReceitaWS atingido.",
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


async def _consultar_brasilapi(cnpj: str) -> DadosCnpj | None:
    url = f"https://brasilapi.com.br/api/cnpj/v1/{cnpj}"
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.get(url)
        if resp.status_code == 404:
            return None
        if resp.status_code == 429:
            raise CnpjRateLimitError(
                "brasilapi",
                CNPJ_BRASILAPI_COOLDOWN_429,
                "Limite da Brasil API atingido.",
            )
        resp.raise_for_status()
        data = resp.json()

    cnae = data.get("cnae_fiscal")
    cod_mun = data.get("codigo_municipio_ibge") or data.get("codigo_municipio")

    return DadosCnpj(
        cnpj=cnpj,
        razao_social=data.get("razao_social", "") or data.get("nome", ""),
        nome_fantasia=data.get("nome_fantasia") or None,
        logradouro=data.get("logradouro"),
        numero=str(data.get("numero") or "") or None,
        complemento=data.get("complemento"),
        bairro=data.get("bairro"),
        municipio=data.get("municipio"),
        uf=data.get("uf"),
        cep=_limpar_cep(data.get("cep")),
        cnae=str(cnae) if cnae else None,
        situacao_cadastral=data.get("descricao_situacao_cadastral") or data.get("situacao_cadastral"),
        codigo_municipio=str(cod_mun) if cod_mun else None,
        api_fonte="brasilapi",
        raw=data,
    )


_PROVIDERS: tuple[_Provider, ...] = (
    _Provider(
        "cnpja",
        "CNPJa",
        _consultar_cnpja,
        intervalo_minimo=0.5,
        cooldown_429=CNPJ_CNPJA_COOLDOWN_429,
        requer_token="CNPJA_API_KEY",
    ),
    _Provider(
        "receitaws",
        "ReceitaWS",
        _consultar_receitaws,
        intervalo_minimo=CNPJ_RECEITAWS_INTERVALO,
        cooldown_429=CNPJ_RECEITAWS_COOLDOWN_429,
    ),
    _Provider(
        "brasilapi",
        "Brasil API",
        _consultar_brasilapi,
        intervalo_minimo=CNPJ_BRASILAPI_INTERVALO,
        cooldown_429=CNPJ_BRASILAPI_COOLDOWN_429,
    ),
    _Provider(
        "cnpj_ws",
        "CNPJ.ws",
        _consultar_cnpj_ws,
        intervalo_minimo=0.5,
        cooldown_429=CNPJ_WS_COOLDOWN_429,
    ),
)


def listar_providers_habilitados() -> list[str]:
    return [p.id for p in _PROVIDERS if p.habilitado()]


def _ordenar_providers(provider_preferido: str | None) -> list[_Provider]:
    habilitados = [p for p in _PROVIDERS if p.habilitado()]
    if not provider_preferido:
        return habilitados
    preferidos = [p for p in habilitados if p.id == provider_preferido]
    outros = [p for p in habilitados if p.id != provider_preferido]
    return preferidos + outros


async def _aguardar_provider(provider: _Provider, max_espera: float = 120.0) -> bool:
    inicio = time.monotonic()
    while True:
        restante = segundos_ate_liberar(
            provider.id, intervalo_minimo=provider.intervalo_minimo
        )
        if restante <= 0:
            return True
        if time.monotonic() - inicio + restante > max_espera:
            return False
        await asyncio.sleep(min(restante, 5.0))


async def _consultar_provider(provider: _Provider, cnpj: str) -> DadosCnpj | None:
    if not await _aguardar_provider(provider):
        raise CnpjRateLimitError(
            provider.id,
            segundos_ate_liberar(provider.id, intervalo_minimo=provider.intervalo_minimo),
            f"{provider.nome} em pausa — aguarde antes de nova consulta.",
        )
    registrar_chamada(provider.id)
    return await provider.func(cnpj)


async def consultar_cnpj(
    cnpj_input: str,
    *,
    provider_preferido: str | None = None,
) -> DadosCnpj:
    cnpj = validar_cnpj(cnpj_input)

    cached = cache_obter(cnpj)
    if cached:
        dados = _dados_from_cache(cached)
        if dados.razao_social:
            return dados

    providers = _ordenar_providers(provider_preferido)
    if not providers:
        raise CnpjConsultaError(
            "Nenhuma API de CNPJ configurada. Preencha as chaves no .env "
            "(CNPJa, ReceitaWS) ou use Brasil API / CNPJ.ws público."
        )

    erros: list[str] = []
    limites: list[str] = []

    for provider in providers:
        if not provider_disponivel(provider.id, intervalo_minimo=provider.intervalo_minimo):
            restante = int(
                segundos_ate_liberar(provider.id, intervalo_minimo=provider.intervalo_minimo)
            )
            if restante > 0:
                limites.append(f"{provider.nome}: aguardar {restante}s")
            continue

        try:
            resultado = await _consultar_provider(provider, cnpj)
            if resultado and resultado.razao_social:
                cache_guardar(cnpj, _dados_to_cache(resultado))
                return resultado
        except CnpjRateLimitError as exc:
            registrar_cooldown(exc.provider_id, exc.cooldown_seg)
            limites.append(f"{provider.nome}: limite ({int(exc.cooldown_seg)}s)")
        except httpx.HTTPError as exc:
            erros.append(f"{provider.nome}: conexão ({exc})")
        except Exception as exc:
            erros.append(f"{provider.nome}: {exc}")

    msg = "CNPJ não encontrado ou todas as APIs indisponíveis."
    if limites:
        msg += " Limites: " + "; ".join(limites[:4])
    if erros:
        msg += " Erros: " + "; ".join(erros[:4])
    raise CnpjConsultaError(msg)


def _limpar_cep(cep: str | None) -> str | None:
    if not cep:
        return None
    return re.sub(r"\D", "", str(cep))


def _extrair_inscricao_estadual(
    inscricoes: list[dict[str, Any]] | None,
    uf: str | None,
) -> tuple[str | None, str | None]:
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
