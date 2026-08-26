# Instala o agente Central Fiscal para iniciar automaticamente no login do Windows.
# Execute como Administrador: powershell -ExecutionPolicy Bypass -File scripts\instalar-servico-agente.ps1

$ErrorActionPreference = "Stop"
$Raiz = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Python = Join-Path $Raiz ".venv\Scripts\python.exe"
$LogDir = Join-Path $Raiz "data"
$LogOut = Join-Path $LogDir "agente-servico.log"
$LogErr = Join-Path $LogDir "agente-servico-erro.log"
$NomeTarefa = "CentralFiscalAgent"
$Usuario = $env:USERNAME

if (-not (Test-Path $Python)) {
    Write-Host "ERRO: Ambiente virtual nao encontrado. Execute iniciar.bat primeiro." -ForegroundColor Red
    exit 1
}

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$Comando = "cd /d `"$Raiz`" && set RUNTIME_MODE=agent&& set AGENT_PORT=8765&& set HOST=127.0.0.1&& set CLOUD_ORIGIN=https://central-fiscal-l7pj.onrender.com&& `"$Python`" -m uvicorn app.main:app --host 127.0.0.1 --port 8765 >> `"$LogOut`" 2>> `"$LogErr`""

$Acao = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c $Comando" -WorkingDirectory $Raiz
$Gatilho = New-ScheduledTaskTrigger -AtLogOn -User $Usuario
$Config = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName $NomeTarefa -Action $Acao -Trigger $Gatilho -Settings $Config -Description "Agente local Central Fiscal (porta 8765)" -Force | Out-Null

Write-Host ""
Write-Host "Tarefa '$NomeTarefa' registrada para iniciar no login de $Usuario." -ForegroundColor Green
Write-Host "Iniciando agente agora..."
Start-ScheduledTask -TaskName $NomeTarefa
Start-Sleep -Seconds 3
Write-Host "Teste: http://127.0.0.1:8765/local/health"
Write-Host "Logs: $LogOut"
