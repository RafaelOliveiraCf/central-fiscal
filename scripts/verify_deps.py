"""Confere dependências críticas após pip install."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    runtime = os.getenv("RUNTIME_MODE", "full").strip().lower()

    try:
        import sqlalchemy
    except ImportError as exc:
        print(f"ERRO: SQLAlchemy não instalado — {exc}")
        return 1

    try:
        import uvicorn
    except ImportError as exc:
        print(f"ERRO: uvicorn não instalado — {exc}")
        return 1

    parts = sqlalchemy.__version__.split(".")
    major = int(parts[0])
    minor = int(parts[1])
    patch = int(parts[2].split("dev")[0].split("rc")[0]) if len(parts) > 2 else 0
    if major < 2 or (major == 2 and minor == 0 and patch < 51):
        print(
            f"ERRO: SQLAlchemy {sqlalchemy.__version__} é incompatível.\n"
            "Execute: .venv\\Scripts\\python.exe -m pip install -U \"sqlalchemy>=2.0.51,<2.1\""
        )
        return 1

    try:
        if runtime == "agent":
            from app.routers import local_agent  # noqa: F401
            from app.main import app  # noqa: F401
        else:
            from app.main import app  # noqa: F401
    except Exception as exc:
        print(f"ERRO ao importar o sistema: {exc}")
        return 1

    print(f"Dependências OK (SQLAlchemy {sqlalchemy.__version__}, modo={runtime})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
