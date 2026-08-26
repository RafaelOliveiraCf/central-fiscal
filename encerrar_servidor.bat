@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" exit /b 0
".venv\Scripts\python.exe" scripts\encerrar_servidor.py
exit /b %ERRORLEVEL%
