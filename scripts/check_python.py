"""Verifica versão do Python antes de iniciar o Central Fiscal."""

from __future__ import annotations

import sys


def main() -> int:
    v = sys.version_info
    print(f"Python {v.major}.{v.minor}.{v.micro}")

    if v < (3, 11):
        print(
            "ERRO: Python 3.11 ou superior é necessário.\n"
            "Instale em https://www.python.org/downloads/ e marque 'Add Python to PATH'."
        )
        return 1

    if v >= (3, 14):
        print(
            "AVISO: Python 3.14 detectado — use SQLAlchemy 2.0.51+ (incluído nesta versão).\n"
            "Se houver erro ao iniciar, instale Python 3.12: https://www.python.org/downloads/"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
