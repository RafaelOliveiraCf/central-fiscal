"""Inicia o conector local (modo agent) com mensagens de erro claras."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    os.environ.setdefault("RUNTIME_MODE", "agent")

    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("AGENT_PORT", "8765"))

    try:
        from sqlalchemy import text

        from app.config import DATABASE_URL, RUNTIME_MODE
        from app.database import engine, init_db

        if RUNTIME_MODE != "agent":
            print(f"AVISO: RUNTIME_MODE={RUNTIME_MODE!r} — esperado 'agent'.")

        print(f"Banco: {DATABASE_URL.split('@')[-1] if '@' in DATABASE_URL else DATABASE_URL}")

        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        print("")
        print("ERRO: não foi possível preparar o conector local.")
        print(f"  {exc}")
        print("")
        print("Correções comuns:")
        print("  1. Banco local: no .env defina AGENT_USE_LOCAL_DB=1 (ou remova DATABASE_URL)")
        print("  2. Supabase: use o pooler aws-0-us-east-1.pooler.supabase.com:6543")
        print("  3. Apague .venv e execute iniciar.bat de novo após instalar Python 3.12")
        return 1

    import uvicorn

    print("")
    print(f"Conector ativo em http://{host}:{port}")
    print("Mantenha esta janela aberta enquanto usar o site na nuvem.")
    print("")

    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
