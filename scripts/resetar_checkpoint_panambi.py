"""Reinicia checkpoint nfse_panambi para revarrer do número 1."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database import SessionLocal, init_db
from app.services.captura.nfse_panambi import resetar_checkpoint_panambi


def main() -> int:
    parser = argparse.ArgumentParser(description="Resetar checkpoint NFSe Panambi")
    parser.add_argument(
        "--empresa-id",
        type=int,
        action="append",
        dest="empresa_ids",
        help="ID da empresa (pode repetir). Se omitido, reseta todas.",
    )
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        total = resetar_checkpoint_panambi(db, empresa_ids=args.empresa_ids)
        alvo = (
            f"empresa(s) {args.empresa_ids}"
            if args.empresa_ids
            else "todas as empresas"
        )
        print(f"Checkpoint Panambi reiniciado para {total} registro(s) — {alvo}.")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
