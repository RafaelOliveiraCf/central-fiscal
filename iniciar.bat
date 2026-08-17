@echo off
chcp 65001 >nul
title Central Fiscal
cd /d "%~dp0"

echo ========================================
echo   Central Fiscal - Iniciando sistema...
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
".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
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
    echo Arquivo .env criado. Configure as chaves das APIs de CNPJ se necessario.
)

if not exist "data" mkdir data

echo Encerrando instancias anteriores...
call encerrar_servidor.bat
timeout /t 1 /nobreak >nul

for /f "delims=" %%p in ('.venv\Scripts\python.exe scripts\print_porta.py') do set PORTA=%%p
if not defined PORTA set PORTA=8000

echo.
echo Abrindo navegador em http://127.0.0.1:%PORTA%
start "" "http://127.0.0.1:%PORTA%"

echo Servidor rodando na porta %PORTA%. Feche esta janela para encerrar.
echo.
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port %PORTA% --reload

pause
