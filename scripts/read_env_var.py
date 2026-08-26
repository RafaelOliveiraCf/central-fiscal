"""Le uma variavel do .env para scripts .bat (stdout = valor ou vazio)."""

from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) < 2:
        return 1

    nome = sys.argv[1].strip()
    env_path = Path(__file__).resolve().parents[1] / ".env"
    if not env_path.is_file():
        return 0

    for linha in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        texto = linha.strip()
        if not texto or texto.startswith("#"):
            continue
        if "=" not in texto:
            continue
        chave, valor = texto.split("=", 1)
        if chave.strip().lower() == nome.lower():
            print(valor.strip().strip('"').strip("'"), end="")
            return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
