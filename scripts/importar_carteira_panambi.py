#!/usr/bin/env python3
"""CLI: importa carteira Panambi (Relatorio.xlsx) e vincula cadastros às empresas."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database import SessionLocal, init_db
from app.services.empresas.lote import importar_panambi_pos_cadastro


def main() -> int:
    parser = argparse.ArgumentParser(description="Importar carteira Panambi (Relatorio.xlsx)")
    parser.add_argument(
        "arquivo",
        type=Path,
        help="Caminho do Relatorio.xlsx exportado da prefeitura",
    )
    args = parser.parse_args()

    if not args.arquivo.is_file():
        print(f"Arquivo não encontrado: {args.arquivo}", file=sys.stderr)
        return 1

    init_db()
    db = SessionLocal()
    try:
        resultado = importar_panambi_pos_cadastro(db, args.arquivo.read_bytes())
    except ValueError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()

    print(
        f"Panambi: {resultado.vinculados} vinculado(s), "
        f"{resultado.atualizados} atualizado(s), "
        f"{resultado.sem_vinculo} sem vínculo, "
        f"{resultado.ambiguos} ambíguo(s), "
        f"{resultado.inativos_ignorados} inativo(s) ignorado(s)."
    )
    for linha in resultado.linhas:
        if linha.status not in ("Vinculado", "Atualizado"):
            print(f"  L{linha.linha} [{linha.status}] {linha.razao_social}: {linha.mensagem}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
