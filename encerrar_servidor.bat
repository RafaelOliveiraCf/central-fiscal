@echo off
chcp 65001 >nul
cd /d "%~dp0"
".venv\Scripts\python.exe" scripts\encerrar_servidor.py
exit /b %ERRORLEVEL%
