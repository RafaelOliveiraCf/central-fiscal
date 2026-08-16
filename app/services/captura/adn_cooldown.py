"""Cooldown persistente do ADN — sobrevive a reinícios do servidor."""

from __future__ import annotations

import re
import time

from app.config import DATA_DIR

_COOLDOWN_GLOBAL = DATA_DIR / "adn_cooldown_until.txt"


def _arquivo_cooldown(cnpj: str | None = None):
    if not cnpj:
        return _COOLDOWN_GLOBAL
    cnpj_limpo = re.sub(r"\D", "", cnpj)
    if not cnpj_limpo:
        return _COOLDOWN_GLOBAL
    return DATA_DIR / f"adn_cooldown_{cnpj_limpo}.txt"


def cooldown_ativo(cnpj: str | None = None) -> float:
    """Retorna segundos restantes de cooldown (0 se liberado)."""
    try:
        ate = float(_arquivo_cooldown(cnpj).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0.0
    restante = ate - time.time()
    return max(0.0, restante)


def registrar_cooldown(segundos: float, cnpj: str | None = None) -> float:
    """Registra pausa; retorna duração aplicada."""
    duracao = max(0.0, segundos)
    ate = time.time() + duracao
    _arquivo_cooldown(cnpj).write_text(str(ate), encoding="utf-8")
    return duracao


def aguardar_cooldown(
    on_progress=None,
    cnpj: str | None = None,
    *,
    global_tambem: bool = True,
) -> None:
    while True:
        restante = cooldown_ativo(cnpj)
        if global_tambem:
            restante = max(restante, cooldown_ativo())
        if restante <= 0:
            return
        if on_progress:
            if cnpj:
                on_progress(
                    f"ADN: intervalo mínimo para este CNPJ — aguardando {int(restante)}s…"
                )
            else:
                on_progress(f"ADN em pausa global — aguardando {int(restante)}s…")
        time.sleep(min(restante, 15.0))


def limpar_cooldown(cnpj: str | None = None) -> None:
    try:
        _arquivo_cooldown(cnpj).unlink(missing_ok=True)
    except OSError:
        pass
