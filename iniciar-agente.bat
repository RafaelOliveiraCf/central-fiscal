@echo off
REM Inicia o agente em segundo plano (sem abrir janela do servidor).
cd /d "%~dp0"
set "PYCMD=python"
where py >nul 2>&1 && py -3.12 -c "pass" >nul 2>&1 && set "PYCMD=py -3.12"
%PYCMD% scripts\instalar_agente.py start
exit /b %ERRORLEVEL%
