@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Central Fiscal - Conector Local
cd /d "%~dp0"

REM === Modo conector: definir ANTES de qualquer script Python ===
set "RUNTIME_MODE=agent"
set "AGENT_PORT=8765"
set "HOST=127.0.0.1"
set "CLOUD_ORIGIN=https://central-fiscal-l7pj.onrender.com"

echo ========================================
echo   Central Fiscal - Conector Local
echo   Porta %AGENT_PORT% (certificados, captura, arquivos)
echo ========================================
echo.

set "PYCMD=python"
where py >nul 2>&1
if not errorlevel 1 (
    py -3.12 -c "pass" >nul 2>&1
    if not errorlevel 1 set "PYCMD=py -3.12"
)

%PYCMD% scripts\check_python.py
if errorlevel 1 (
    echo.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Criando ambiente virtual...
    %PYCMD% -m venv .venv
    if errorlevel 1 (
        echo ERRO: Python nao encontrado. Instale Python 3.12 em https://python.org
        pause
        exit /b 1
    )
)

echo Instalando dependencias...
".venv\Scripts\python.exe" -m pip install -q --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo ERRO: Falha ao instalar dependencias.
    echo Tente: .venv\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)

".venv\Scripts\python.exe" scripts\verify_deps.py
if errorlevel 1 (
    pause
    exit /b 1
)

if not exist ".env" (
    if exist ".env.example" copy .env.example .env >nul
    echo Arquivo .env criado. Ajuste DATABASE_URL se for usar Supabase compartilhado.
)

if not exist "data" mkdir data

REM Le CLOUD_ORIGIN do .env sem sobrescrever RUNTIME_MODE
if exist ".env" (
    for /f "usebackq eol=# tokens=1,* delims==" %%a in (`findstr /b /i "CLOUD_ORIGIN=" .env 2^>nul`) do (
        set "CLOUD_ORIGIN=%%b"
    )
)

echo Encerrando instancias anteriores do conector...
call encerrar_servidor.bat
timeout /t 1 /nobreak >nul

echo.
echo Conector local: http://127.0.0.1:%AGENT_PORT%
echo Sistema na nuvem: %CLOUD_ORIGIN%
echo.
start "" "%CLOUD_ORIGIN%"

".venv\Scripts\python.exe" scripts\start_agent.py
set "EXITCODE=%ERRORLEVEL%"

if not "%EXITCODE%"=="0" (
    echo.
    echo O conector nao iniciou. Veja a mensagem de erro acima.
    pause
    exit /b %EXITCODE%
)

pause
endlocal
