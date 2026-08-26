@echo off
cd /d "%~dp0"
title Central Fiscal - Instalar agente automatico

echo ========================================
echo   Central Fiscal - Instalacao do agente
echo   (inicia automaticamente com o Windows)
echo ========================================
echo.

if not exist "scripts\instalar_agente.py" (
    echo ERRO: Execute este arquivo na raiz do projeto.
    goto fim
)

set "PYCMD=python"
where py >nul 2>&1 && py -3.12 -c "pass" >nul 2>&1 && set "PYCMD=py -3.12"

%PYCMD% scripts\instalar_agente.py install
goto fim

:fim
echo.
pause
