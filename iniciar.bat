@echo off
cd /d "%~dp0"
title Central Fiscal - Conector Local

set "RUNTIME_MODE=agent"
set "AGENT_PORT=8765"
set "HOST=127.0.0.1"
set "CLOUD_ORIGIN=https://central-fiscal-l7pj.onrender.com"

echo ========================================
echo   Central Fiscal - Conector Local
echo   Porta %AGENT_PORT%
echo ========================================
echo.

if not exist "scripts\check_python.py" (
    echo ERRO: Pasta incorreta. Execute iniciar.bat na raiz do projeto.
    goto fim
)

set "PYCMD=python"
where py >nul 2>&1 && py -3.12 -c "pass" >nul 2>&1 && set "PYCMD=py -3.12"

echo Verificando Python...
%PYCMD% scripts\check_python.py
if errorlevel 1 goto fim

if not exist ".venv\Scripts\python.exe" (
    echo Criando ambiente virtual...
    %PYCMD% -m venv .venv
    if errorlevel 1 (
        echo ERRO: Nao foi possivel criar .venv. Instale Python 3.12.
        goto fim
    )
)

echo Instalando dependencias...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto fim
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo ERRO: Falha no pip install.
    goto fim
)

".venv\Scripts\python.exe" scripts\verify_deps.py
if errorlevel 1 goto fim

if not exist ".env" (
    if exist ".env.example" copy /Y ".env.example" ".env" >nul
    echo Arquivo .env criado.
)

if not exist "data" mkdir data

for /f "delims=" %%i in ('".venv\Scripts\python.exe" scripts\read_env_var.py CLOUD_ORIGIN') do set "CLOUD_ORIGIN=%%i"
if not defined CLOUD_ORIGIN set "CLOUD_ORIGIN=https://central-fiscal-l7pj.onrender.com"

echo Encerrando instancias anteriores...
call "%~dp0encerrar_servidor.bat"
timeout /t 1 /nobreak >nul

echo.
echo Conector: http://127.0.0.1:%AGENT_PORT%
echo Nuvem:    %CLOUD_ORIGIN%
echo.
start "" "%CLOUD_ORIGIN%"

".venv\Scripts\python.exe" scripts\start_agent.py
goto fim

:fim
echo.
echo Pressione qualquer tecla para fechar...
pause >nul
