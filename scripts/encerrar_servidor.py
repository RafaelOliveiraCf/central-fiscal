"""Encerra todas as instâncias do servidor Central Fiscal (uvicorn)."""

from __future__ import annotations

import re
import socket
import subprocess
import sys
import time
from pathlib import Path

PROJETO = Path(__file__).resolve().parent.parent
PORTAS_PADRAO = (8765, 8000, 8001)
PORTAS_FALLBACK = (8765,) + tuple(range(8000, 8010))


def _pids_por_porta(porta: int) -> set[int]:
    pids: set[int] = set()
    try:
        resultado = subprocess.run(
            ["netstat", "-ano"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return pids

    padrao = re.compile(rf"127\.0\.0\.1:{porta}\s+\S+\s+LISTENING\s+(\d+)")
    for linha in resultado.stdout.splitlines():
        match = padrao.search(linha)
        if match:
            pids.add(int(match.group(1)))
    return pids


def _pids_uvicorn_projeto() -> set[int]:
    pids: set[int] = set()
    projeto = str(PROJETO).replace("'", "''")
    consulta = (
        f"CommandLine like '%CENTRAL FISCAL%' and "
        f"CommandLine like '%uvicorn%' and Name='python.exe'"
    )
    try:
        resultado = subprocess.run(
            ["wmic", "process", "where", consulta, "get", "ProcessId"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return pids

    for linha in resultado.stdout.splitlines():
        linha = linha.strip()
        if linha.isdigit():
            pids.add(int(linha))
    return pids


def _matar_pid(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True,
            check=False,
        )
        return True
    except OSError:
        return False


def porta_livre(porta: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        return sock.connect_ex((host, porta)) != 0


def escolher_porta(preferidas: tuple[int, ...] = PORTAS_PADRAO) -> int:
    for porta in PORTAS_FALLBACK:
        if porta_livre(porta):
            return porta
    return preferidas[0]


def encerrar_servidor(*, portas: tuple[int, ...] = PORTAS_PADRAO) -> list[int]:
    """Encerra uvicorn do projeto e processos nas portas configuradas."""
    encerrados: list[int] = []
    for _ in range(3):
        alvos: set[int] = set()
        alvos.update(_pids_uvicorn_projeto())
        for porta in portas:
            alvos.update(_pids_por_porta(porta))

        for pid in sorted(alvos):
            if pid not in encerrados and _matar_pid(pid):
                encerrados.append(pid)

        if not alvos:
            break
        time.sleep(1)

    if encerrados:
        time.sleep(2)
    return encerrados


def main() -> int:
    encerrados = encerrar_servidor()
    if encerrados:
        print(f"Encerrados {len(encerrados)} processo(s): {', '.join(map(str, encerrados))}")
    else:
        print("Nenhuma instancia do servidor encontrada.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
