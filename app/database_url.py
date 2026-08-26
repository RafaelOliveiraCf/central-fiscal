"""Normaliza DATABASE_URL para conexões Supabase a partir de hosts externos (ex.: Render)."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

_DIRECT_SUPABASE_RE = re.compile(
    r"^db\.(?P<ref>[a-z0-9]+)\.supabase\.co$",
    re.IGNORECASE,
)


def _garantir_driver_psycopg2(url: str) -> str:
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return url


def _adicionar_sslmode(url: str) -> str:
    parsed = urlparse(url)
    if "supabase" not in (parsed.hostname or ""):
        return url
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    if "sslmode" not in params:
        params["sslmode"] = "require"
    return urlunparse(parsed._replace(query=urlencode(params)))


def normalize_database_url(
    url: str,
    *,
    pooler_region: str | None = None,
    pooler_port: int | None = None,
) -> str:
    """
    Converte host direto db.<ref>.supabase.co (IPv6) para o pooler Supavisor (IPv4).

    Render e outros PaaS frequentemente não alcançam o endpoint direto do Supabase.
    """
    if not url.startswith("postgresql"):
        return url

    url = _garantir_driver_psycopg2(url)
    parsed = urlparse(url)
    host = parsed.hostname or ""
    match = _DIRECT_SUPABASE_RE.match(host)
    if not match:
        return _adicionar_sslmode(url)

    project_ref = match.group("ref")
    region = (pooler_region or "us-east-1").strip()
    port = pooler_port or 6543
    pooler_host = f"aws-0-{region}.pooler.supabase.com"

    username = parsed.username or "postgres"
    if not username.startswith("postgres."):
        username = f"postgres.{project_ref}"

    password = parsed.password or ""
    netloc = f"{username}:{password}@{pooler_host}:{port}"
    path = parsed.path or "/postgres"

    converted = urlunparse(
        (
            parsed.scheme,
            netloc,
            path,
            parsed.params,
            parsed.query,
            parsed.fragment,
        )
    )
    return _adicionar_sslmode(converted)
