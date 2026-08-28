"""Instala o agente local Central Fiscal para iniciar automaticamente no Windows.

Uso (uma vez por PC):
  python scripts/instalar_agente.py install

Comandos:
  install    — prepara ambiente + registra início automático no login
  uninstall  — remove a tarefa agendada
  status     — mostra se a tarefa e o conector estão ativos
  start      — inicia o agente agora (sem reinstalar)
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASK_NAME = "CentralFiscalAgent"
DEFAULT_CLOUD = "https://central-fiscal-l7pj.onrender.com"
DEFAULT_PORT = 8765


def _exigir_windows() -> None:
    if sys.platform != "win32":
        print("ERRO: este instalador funciona apenas no Windows.")
        raise SystemExit(1)


def _python_sistema() -> list[str]:
    for candidato in (["py", "-3.12"], ["py", "-3"], ["python"]):
        try:
            subprocess.run(
                [*candidato, "-c", "import sys; assert sys.version_info >= (3, 11)"],
                cwd=ROOT,
                check=True,
                capture_output=True,
            )
            return candidato
        except (subprocess.CalledProcessError, OSError):
            continue
    print("ERRO: Python 3.11+ não encontrado. Instale em https://www.python.org/downloads/")
    raise SystemExit(1)


def _venv_python() -> Path:
    return ROOT / ".venv" / "Scripts" / "python.exe"


def _venv_pythonw() -> Path:
    return ROOT / ".venv" / "Scripts" / "pythonw.exe"


def _garantir_venv() -> Path:
    venv_py = _venv_python()
    if venv_py.is_file():
        return venv_py

    print("Criando ambiente virtual (.venv)...")
    sistema = _python_sistema()
    subprocess.run([*sistema, "-m", "venv", str(ROOT / ".venv")], cwd=ROOT, check=True)
    if not venv_py.is_file():
        print("ERRO: não foi possível criar .venv")
        raise SystemExit(1)
    return venv_py


def _garantir_dependencias(venv_py: Path) -> None:
    print("Verificando dependências...")
    subprocess.run([str(venv_py), "-m", "pip", "install", "--upgrade", "pip"], cwd=ROOT, check=True)
    subprocess.run(
        [str(venv_py), "-m", "pip", "install", "-r", "requirements.txt"],
        cwd=ROOT,
        check=True,
    )
    subprocess.run([str(venv_py), "scripts/verify_deps.py"], cwd=ROOT, check=True)


def _ler_env(chave: str) -> str:
    env_path = ROOT / ".env"
    if not env_path.is_file():
        return ""
    prefix = f"{chave}="
    for linha in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if linha.startswith(prefix):
            return linha[len(prefix) :].strip().strip('"').strip("'")
    return ""


def _definir_env(chave: str, valor: str) -> None:
    env_path = ROOT / ".env"
    linhas = env_path.read_text(encoding="utf-8", errors="replace").splitlines() if env_path.is_file() else []
    prefix = f"{chave}="
    atualizado = False
    novas: list[str] = []
    for linha in linhas:
        if linha.startswith(prefix):
            novas.append(f"{chave}={valor}")
            atualizado = True
        else:
            novas.append(linha)
    if not atualizado:
        novas.append(f"{chave}={valor}")
    env_path.write_text("\n".join(novas).rstrip() + "\n", encoding="utf-8")


def _garantir_env() -> None:
    env_path = ROOT / ".env"
    exemplo = ROOT / ".env.example"
    if not env_path.is_file() and exemplo.is_file():
        shutil.copy(exemplo, env_path)
        print("Arquivo .env criado a partir de .env.example")

    if not _ler_env("RUNTIME_MODE"):
        _definir_env("RUNTIME_MODE", "agent")
    if not _ler_env("CLOUD_ORIGIN"):
        _definir_env("CLOUD_ORIGIN", DEFAULT_CLOUD)
    if not _ler_env("AGENT_PORT"):
        _definir_env("AGENT_PORT", str(DEFAULT_PORT))
    if not _ler_env("AGENT_HOST"):
        _definir_env("AGENT_HOST", "127.0.0.1")
    if not _ler_env("LOCAL_AGENT_URL"):
        porta = _ler_env("AGENT_PORT") or str(DEFAULT_PORT)
        _definir_env("LOCAL_AGENT_URL", f"http://127.0.0.1:{porta}")

    if not _ler_env("DATABASE_URL") and not _ler_env("AGENT_USE_LOCAL_DB"):
        print("")
        print("Banco de dados do agente:")
        print("  [1] SQLite local (padrão — só este PC)")
        print("  [2] Supabase compartilhado (mesmo banco da nuvem)")
        escolha = input("Escolha [1/2] (Enter = 1): ").strip() or "1"
        if escolha == "2":
            url = input("Cole DATABASE_URL do Supabase (pooler :6543): ").strip()
            if url:
                _definir_env("DATABASE_URL", url)
                _definir_env("AGENT_USE_LOCAL_DB", "0")
            else:
                _definir_env("AGENT_USE_LOCAL_DB", "1")
        else:
            _definir_env("AGENT_USE_LOCAL_DB", "1")


def _bat_servico() -> Path:
    return ROOT / "scripts" / "agente-servico.bat"


def _comando_tarefa() -> str:
    return str(_bat_servico())


def _registrar_startup_pasta() -> None:
    appdata = os.environ.get("APPDATA", "").strip()
    if not appdata:
        return
    startup = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    if not startup.is_dir():
        return
    launcher = startup / "CentralFiscalAgent.bat"
    bat = _bat_servico()
    launcher.write_text(
        f'@echo off\r\ncall "{bat}"\r\n',
        encoding="utf-8",
    )
    print(f"Atalho de inicialização: {launcher}")


def _remover_startup_pasta() -> None:
    appdata = os.environ.get("APPDATA", "").strip()
    if not appdata:
        return
    launcher = (
        Path(appdata)
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
        / "CentralFiscalAgent.bat"
    )
    if launcher.is_file():
        launcher.unlink()
        print(f"Removido: {launcher}")


def _tarefa_existe() -> bool:
    resultado = subprocess.run(
        ["schtasks", "/Query", "/TN", TASK_NAME],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return resultado.returncode == 0


def _registrar_tarefa() -> None:
    bat = _bat_servico()
    if not bat.is_file():
        raise FileNotFoundError(f"Script do serviço não encontrado: {bat}")

    raiz = str(ROOT).replace("'", "''")
    bat_esc = str(bat).replace("'", "''")
    nome = TASK_NAME.replace("'", "''")

    ps_script = f"""
$ErrorActionPreference = 'Stop'
$action = New-ScheduledTaskAction -Execute '{bat_esc}' -WorkingDirectory '{raiz}'
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$trigger.Delay = 'PT30S'
$settings = New-ScheduledTaskSettingsSet `
  -AllowStartIfOnBatteries `
  -DontStopIfGoingOnBatteries `
  -StartWhenAvailable `
  -RestartCount 10 `
  -RestartInterval (New-TimeSpan -Minutes 1) `
  -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName '{nome}' -Action $action -Trigger $trigger -Settings $settings `
  -Description 'Agente local Central Fiscal (porta 8765)' -Force | Out-Null
"""
    print("Registrando início automático no login do Windows (aguarda 30s após logon)...")
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        return
    except subprocess.CalledProcessError as exc:
        print("AVISO: PowerShell falhou, tentando schtasks...")
        if exc.stderr:
            print(exc.stderr.strip())

    subprocess.run(
        [
            "schtasks",
            "/Create",
            "/TN",
            TASK_NAME,
            "/TR",
            f'"{bat}"',
            "/SC",
            "ONLOGON",
            "/DELAY",
            "0000:30",
            "/RL",
            "LIMITED",
            "/F",
        ],
        cwd=ROOT,
        check=True,
    )


def _remover_tarefa() -> None:
    if _tarefa_existe():
        subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"], check=True)
        print(f"Tarefa '{TASK_NAME}' removida.")
    else:
        print("Nenhuma tarefa agendada encontrada.")


def _iniciar_agente_agora() -> None:
    bat = _bat_servico()
    if not bat.is_file():
        raise FileNotFoundError(f"Script do serviço não encontrado: {bat}")
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    subprocess.Popen(
        ["cmd.exe", "/c", str(bat)],
        cwd=ROOT,
        creationflags=flags,
    )


def _iniciar_tarefa() -> None:
    if _tarefa_existe():
        subprocess.run(["schtasks", "/Run", "/TN", TASK_NAME], check=False)
    _iniciar_agente_agora()


def _porta_ativa(porta: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        return sock.connect_ex(("127.0.0.1", porta)) == 0


def _health_ok(porta: int) -> bool:
    url = f"http://127.0.0.1:{porta}/local/health"
    try:
        with urllib.request.urlopen(url, timeout=3) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError, TimeoutError):
        return False


def cmd_install() -> int:
    _exigir_windows()
    print("=" * 50)
    print("  Central Fiscal — Instalação do agente local")
    print("=" * 50)
    print(f"  Pasta: {ROOT}")
    print("")

    venv_py = _garantir_venv()
    _garantir_dependencias(venv_py)
    _garantir_env()
    (ROOT / "data").mkdir(exist_ok=True)

    _registrar_tarefa()
    _registrar_startup_pasta()
    print("")
    print("Iniciando agente...")
    _iniciar_tarefa()

    porta = int(_ler_env("AGENT_PORT") or DEFAULT_PORT)
    for _ in range(15):
        if _health_ok(porta):
            break
        time.sleep(1)

    print("")
    if _health_ok(porta):
        print(f"OK — Conector ativo em http://127.0.0.1:{porta}/local/health")
    else:
        print("AVISO — Agente registrado, mas health ainda não respondeu.")
        print(f"       Verifique o log: {ROOT / 'data' / 'agente-servico.log'}")

    print("")
    print("Instalação concluída.")
    print(f"  • Inicia automaticamente ao ligar o PC (tarefa: {TASK_NAME} + pasta Inicializar)")
    print(f"  • Site na nuvem: {_ler_env('CLOUD_ORIGIN') or DEFAULT_CLOUD}")
    print("  • Não é necessário abrir iniciar.bat — o agente roda em segundo plano")
    print("  • Diagnóstico: python scripts/instalar_agente.py status")
    print(f"  • Para remover: python scripts/instalar_agente.py uninstall")
    return 0


def cmd_uninstall() -> int:
    _exigir_windows()
    _remover_tarefa()
    _remover_startup_pasta()
    return 0


def _tail_log(linhas: int = 12) -> str:
    log = ROOT / "data" / "agente-servico.log"
    if not log.is_file():
        return ""
    texto = log.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(texto[-linhas:])


def cmd_status() -> int:
    _exigir_windows()
    porta = int(_ler_env("AGENT_PORT") or DEFAULT_PORT)
    tarefa = _tarefa_existe()
    ativo = _health_ok(porta)
    startup = (
        Path(os.environ.get("APPDATA", ""))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
        / "CentralFiscalAgent.bat"
    )

    print(f"Tarefa agendada ({TASK_NAME}): {'sim' if tarefa else 'não'}")
    print(f"Pasta Inicializar: {'sim' if startup.is_file() else 'não'}")
    print(f"Conector http://127.0.0.1:{porta}: {'online' if ativo else 'offline'}")
    print(f"Log: {ROOT / 'data' / 'agente-servico.log'}")
    if not ativo:
        trecho = _tail_log()
        if trecho:
            print("")
            print("Últimas linhas do log:")
            print(trecho)
        print("")
        print("Para iniciar agora: python scripts/instalar_agente.py start")
    return 0 if ativo else 1


def cmd_start() -> int:
    _exigir_windows()
    if not _venv_python().is_file():
        print("ERRO: execute install primeiro.")
        return 1
    _iniciar_agente_agora()
    porta = int(_ler_env("AGENT_PORT") or DEFAULT_PORT)
    for _ in range(10):
        if _health_ok(porta):
            print(f"Conector online: http://127.0.0.1:{porta}/local/health")
            return 0
        time.sleep(1)
    print("Agente iniciado; aguarde alguns segundos e rode status.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Instalador do agente local Central Fiscal")
    parser.add_argument(
        "acao",
        nargs="?",
        default="install",
        choices=("install", "uninstall", "status", "start"),
        help="install (padrão), uninstall, status ou start",
    )
    args = parser.parse_args()

    if args.acao == "install":
        return cmd_install()
    if args.acao == "uninstall":
        return cmd_uninstall()
    if args.acao == "status":
        return cmd_status()
    if args.acao == "start":
        return cmd_start()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
