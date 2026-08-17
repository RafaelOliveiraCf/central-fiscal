"""Controle de intervalo e cooldown das APIs de CNPJ."""

from __future__ import annotations

import time
from pathlib import Path

from app.config import DATA_DIR

_COOLDOWN_DIR = DATA_DIR / "cnpj_api"
_COOLDOWN_DIR.mkdir(parents=True, exist_ok=True)


def _path(provider_id: str, suffix: str) -> Path:
    safe = provider_id.replace("/", "_")
    return _COOLDOWN_DIR / f"{safe}_{suffix}.txt"


def cooldown_restante(provider_id: str) -> float:
    path = _path(provider_id, "cooldown")
    try:
        ate = float(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0.0
    return max(0.0, ate - time.time())


def registrar_cooldown(provider_id: str, segundos: float) -> None:
    ate = time.time() + max(0.0, segundos)
    _path(provider_id, "cooldown").write_text(str(ate), encoding="utf-8")


def intervalo_restante(provider_id: str, intervalo_minimo: float) -> float:
    if intervalo_minimo <= 0:
        return 0.0
    path = _path(provider_id, "ultimo")
    try:
        ultimo = float(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0.0
    restante = intervalo_minimo - (time.time() - ultimo)
    return max(0.0, restante)


def registrar_chamada(provider_id: str) -> None:
    _path(provider_id, "ultimo").write_text(str(time.time()), encoding="utf-8")


def provider_disponivel(provider_id: str, *, intervalo_minimo: float = 0.0) -> bool:
    return cooldown_restante(provider_id) <= 0 and intervalo_restante(
        provider_id, intervalo_minimo
    ) <= 0


def segundos_ate_liberar(provider_id: str, *, intervalo_minimo: float = 0.0) -> float:
    return max(
        cooldown_restante(provider_id),
        intervalo_restante(provider_id, intervalo_minimo),
    )
