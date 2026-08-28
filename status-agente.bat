@echo off
cd /d "%~dp0"
title Central Fiscal - Status do agente
set "PYCMD=python"
where py >nul 2>&1 && py -3.12 -c "pass" >nul 2>&1 && set "PYCMD=py -3.12"
%PYCMD% scripts\instalar_agente.py status
echo.
pause
