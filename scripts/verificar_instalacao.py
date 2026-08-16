#!/usr/bin/env python3
"""Verifica instalação e pré-requisitos do Central Fiscal (CLI doctor)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database import SessionLocal, init_db
from app.services.sistema.validacoes import obter_diagnostico

_NIVEL_ICONE = {"ok": "[OK]", "aviso": "[!!]", "erro": "[XX]"}


def main() -> int:
    print("Central Fiscal — verificação de instalação\n")
    print(f"Pasta do projeto: {ROOT}\n")

    if sys.version_info < (3, 11):
        print("[XX] Python 3.11+ é necessário.")
        return 1

    venv_python = ROOT / ".venv" / "Scripts" / "python.exe"
    if venv_python.is_file():
        print(f"[OK] Ambiente virtual: {venv_python.relative_to(ROOT)}")
    else:
        print("[!!] Ambiente virtual não encontrado — execute iniciar.bat")

    init_db()
    db = SessionLocal()
    try:
        resultado = obter_diagnostico(db)
    finally:
        db.close()

    print(f"\n{resultado.resumo}\n")
    for item in resultado.itens:
        icone = _NIVEL_ICONE.get(item.nivel, "[--]")
        print(f"{icone} {item.titulo}")
        print(f"    {item.descricao}")
        if item.acao:
            print(f"    -> {item.acao}")
        if item.link:
            print(f"    -> {item.link}")
        print()

    if any(i.nivel == "erro" for i in resultado.itens):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
