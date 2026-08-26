@echo off
chcp 65001 >nul
title Central Fiscal - Reiniciar Conector
cd /d "%~dp0"

echo ========================================
echo   Central Fiscal - Reiniciando conector
echo ========================================
echo.

set "RUNTIME_MODE=agent"
set "AGENT_PORT=8765"
set "HOST=127.0.0.1"
set "CLOUD_ORIGIN=https://central-fiscal-l7pj.onrender.com"
if exist ".env" (
    for /f "usebackq tokens=1,* delims==" %%a in (`findstr /b /i "CLOUD_ORIGIN=" .env 2^>nul`) do set "CLOUD_ORIGIN=%%b"
)

call encerrar_servidor.bat
timeout /t 1 /nobreak >nul

echo Iniciando conector em http://127.0.0.1:%AGENT_PORT%
start "" "%CLOUD_ORIGIN%"

".venv\Scripts\python.exe" -m uvicorn app.main:app --host %HOST% --port %AGENT_PORT%
