"""Verifica versão do Python antes de iniciar o Central Fiscal."""

from __future__ import annotations

import sys


def main() -> int:
    v = sys.version_info
    print(f"Python {v.major}.{v.minor}.{v.micro}")

    if v < (3, 11):
        print(
            "ERRO: Python 3.11 ou superior é necessário.\n"
            "Instale Python 3.12 em https://www.python.org/downloads/\n"
            "e marque 'Add Python to PATH'."
        )
        return 1

    if v >= (3, 14):
        print(
            "ERRO: Python 3.14 não é suportado pelo Central Fiscal.\n"
            "Instale Python 3.12 em https://www.python.org/downloads/\n"
            "Marque 'Add Python to PATH', apague a pasta .venv e rode iniciar.bat de novo.\n"
            "Ou, se já tem 3.12: py -3.12 -m venv .venv"
        )
        return 1

    if v >= (3, 13):
        print(
            "AVISO: Python 3.13 — se houver erro ao iniciar, use Python 3.12."
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
