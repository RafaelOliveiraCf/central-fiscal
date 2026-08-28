"""Executa o conector local em segundo plano (Agendador de Tarefas do Windows)."""

from __future__ import annotations

import logging
import os
import socket
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.chdir(ROOT)

from dotenv import load_dotenv

load_dotenv(ROOT / ".env", override=False)
os.environ["RUNTIME_MODE"] = "agent"
os.environ.setdefault("HOST", "127.0.0.1")
os.environ.setdefault("AGENT_HOST", "127.0.0.1")
os.environ.setdefault("AGENT_PORT", "8765")

LOG_DIR = ROOT / "data"
LOG_DIR.mkdir(exist_ok=True)
LOG_FILE = LOG_DIR / "agente-servico.log"


def _configurar_log() -> logging.Logger:
    logger = logging.getLogger("central_fiscal.agent")
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    handler = RotatingFileHandler(
        LOG_FILE,
        maxBytes=2_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"),
    )
    logger.addHandler(handler)
    return logger


def _porta_em_uso(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        return sock.connect_ex((host, port)) == 0


def _aguardar_banco(logger: logging.Logger, tentativas: int = 12, intervalo: int = 5) -> bool:
    from sqlalchemy import text

    from app.config import DATABASE_URL, RUNTIME_MODE
    from app.database import engine, init_db

    for tentativa in range(1, tentativas + 1):
        try:
            init_db()
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            logger.info("Banco OK (%s)", DATABASE_URL.split("@")[-1] if "@" in DATABASE_URL else DATABASE_URL)
            logger.info("RUNTIME_MODE=%s", RUNTIME_MODE)
            return True
        except Exception as exc:
            logger.warning(
                "Banco indisponível (tentativa %s/%s): %s",
                tentativa,
                tentativas,
                exc,
            )
            if tentativa < tentativas:
                time.sleep(intervalo)
    return False


def main() -> int:
    logger = _configurar_log()
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("AGENT_PORT", "8765"))

    logger.info("Runner iniciado (pid=%s, pasta=%s)", os.getpid(), ROOT)

    if _porta_em_uso(host, port):
        logger.info("Conector já ativo em http://%s:%s — nada a fazer.", host, port)
        return 0

    if not _aguardar_banco(logger):
        logger.error("Desistindo: banco não respondeu após várias tentativas.")
        return 1

    import uvicorn

    logger.info("Iniciando conector em http://%s:%s", host, port)
    try:
        uvicorn.run(
            "app.main:app",
            host=host,
            port=port,
            log_level="info",
            log_config=None,
        )
    except Exception as exc:
        logger.exception("Conector encerrado com erro: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
