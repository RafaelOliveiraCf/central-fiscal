@echo off
REM Inicia o conector local em segundo plano (Agendador de Tarefas / Inicializar).
cd /d "%~dp0\.."

set "RUNTIME_MODE=agent"
set "HOST=127.0.0.1"
set "AGENT_HOST=127.0.0.1"
set "AGENT_PORT=8765"
set "CLOUD_ORIGIN=https://central-fiscal-l7pj.onrender.com"

if not exist ".venv\Scripts\pythonw.exe" (
    echo [%date% %time%] ERRO: .venv nao encontrado. Execute instalar-agente.bat.>> "data\agente-servico.log"
    exit /b 1
)

if not exist ".env" (
    if exist ".env.example" copy /Y ".env.example" ".env" >nul
)

if not exist "data" mkdir data

for /f "delims=" %%i in ('".venv\Scripts\python.exe" scripts\read_env_var.py AGENT_PORT 2^>nul') do set "AGENT_PORT=%%i"
for /f "delims=" %%i in ('".venv\Scripts\python.exe" scripts\read_env_var.py CLOUD_ORIGIN 2^>nul') do set "CLOUD_ORIGIN=%%i"

".venv\Scripts\pythonw.exe" "%~dp0agent_service_runner.py"
