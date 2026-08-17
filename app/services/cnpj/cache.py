"""Cache local de consultas CNPJ (evita repetir chamadas à API)."""

from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app.config import DATA_DIR

_CACHE_FILE = DATA_DIR / "cnpj_cache.json"
_TTL_DIAS = 30


def _carregar() -> dict[str, Any]:
    if not _CACHE_FILE.is_file():
        return {}
    try:
        return json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _salvar(data: dict[str, Any]) -> None:
    _CACHE_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def obter(cnpj: str) -> dict[str, Any] | None:
    entrada = _carregar().get(cnpj)
    if not entrada:
        return None
    ts = float(entrada.get("ts", 0))
    if time.time() - ts > _TTL_DIAS * 86400:
        return None
    return entrada.get("dados")


def guardar(cnpj: str, dados_dict: dict[str, Any]) -> None:
    cache = _carregar()
    cache[cnpj] = {"ts": time.time(), "dados": dados_dict}
    _salvar(cache)
