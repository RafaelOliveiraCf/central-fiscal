@echo off
chcp 65001 >nul
title Central Fiscal - Agente Local
cd /d "%~dp0"

echo ========================================
echo   Central Fiscal - Agente Local
echo   Porta 8765 (conector para modo cloud)
echo ========================================
echo.

set "RUNTIME_MODE=agent"
set "AGENT_PORT=8765"
set "HOST=127.0.0.1"

set "PYCMD=python"
where py >nul 2>&1
if not errorlevel 1 (
    py -3.12 -c "pass" >nul 2>&1
    if not errorlevel 1 set "PYCMD=py -3.12"
)

if not exist ".venv\Scripts\python.exe" (
    echo ERRO: Ambiente virtual nao encontrado. Execute iniciar.bat primeiro.
    pause
    exit /b 1
)

if not exist "data" mkdir data

echo Agente em http://127.0.0.1:%AGENT_PORT%
echo Mantenha esta janela aberta enquanto usar o site na nuvem.
echo.
".venv\Scripts\python.exe" -m uvicorn app.main:app --host %HOST% --port %AGENT_PORT%

pause
