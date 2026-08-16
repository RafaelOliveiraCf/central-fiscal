@echo off
chcp 65001 >nul
title Central Fiscal - Reiniciar
cd /d "%~dp0"

echo ========================================
echo   Central Fiscal - Reiniciando servidor
echo ========================================
echo.

call encerrar_servidor.bat
timeout /t 1 /nobreak >nul

for /f "delims=" %%p in ('.venv\Scripts\python.exe scripts\print_porta.py') do set PORTA=%%p
if not defined PORTA set PORTA=8000

echo Iniciando servidor limpo em http://127.0.0.1:%PORTA%
start "" "http://127.0.0.1:%PORTA%"

".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port %PORTA% --reload
