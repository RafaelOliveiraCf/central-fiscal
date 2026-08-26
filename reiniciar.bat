@echo off
cd /d "%~dp0"
title Central Fiscal - Reiniciar Conector

set "RUNTIME_MODE=agent"
set "AGENT_PORT=8765"
set "HOST=127.0.0.1"
set "CLOUD_ORIGIN=https://central-fiscal-l7pj.onrender.com"

echo ========================================
echo   Central Fiscal - Reiniciando conector
echo ========================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo ERRO: Ambiente virtual nao encontrado. Execute iniciar.bat primeiro.
    goto fim
)

for /f "delims=" %%i in ('".venv\Scripts\python.exe" scripts\read_env_var.py CLOUD_ORIGIN') do set "CLOUD_ORIGIN=%%i"
if not defined CLOUD_ORIGIN set "CLOUD_ORIGIN=https://central-fiscal-l7pj.onrender.com"

call "%~dp0encerrar_servidor.bat"
timeout /t 1 /nobreak >nul

echo Iniciando http://127.0.0.1:%AGENT_PORT%
start "" "%CLOUD_ORIGIN%"

".venv\Scripts\python.exe" scripts\start_agent.py

:fim
echo.
echo Pressione qualquer tecla para fechar...
pause >nul
