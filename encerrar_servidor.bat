@echo off
cd /d "%~dp0"
title Central Fiscal - Encerrar Conector

echo Encerrando conector local...

if not exist ".venv\Scripts\python.exe" (
    echo Nenhum ambiente virtual encontrado.
    goto fim
)

".venv\Scripts\python.exe" scripts\encerrar_servidor.py

:fim
echo.
echo Pressione qualquer tecla para fechar...
pause >nul
