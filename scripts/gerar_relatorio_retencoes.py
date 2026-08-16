"""Gera relatório Excel de retenções (Fase 4 — CLI)."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.database import SessionLocal, init_db
from app.services.relatorios.retencoes import gerar_relatorio_retencoes_excel


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Gera relatório Excel de retenções por empresa e competência.",
    )
    parser.add_argument("--empresa", type=int, help="ID da empresa (opcional)")
    parser.add_argument("--competencia", help="Competência MM/AAAA (opcional)")
    parser.add_argument(
        "--ano",
        type=int,
        help="Ano inteiro (opcional, ignorado se --competencia informada)",
    )
    parser.add_argument(
        "-o",
        "--output",
        help="Arquivo de saída .xlsx (padrão: nome automático na pasta atual)",
    )
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        ano = args.ano
        if args.competencia and not ano:
            ano = None
        elif not args.competencia and not ano:
            ano = datetime.now().year

        conteudo, nome = gerar_relatorio_retencoes_excel(
            db,
            empresa_id=args.empresa,
            competencia=args.competencia or None,
            ano=ano,
        )
        destino = Path(args.output) if args.output else Path(nome)
        destino.write_bytes(conteudo)
        print(f"Relatório gerado: {destino.resolve()}")
        return 0
    except ValueError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
