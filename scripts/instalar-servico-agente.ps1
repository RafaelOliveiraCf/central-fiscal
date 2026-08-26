# Instala o agente Central Fiscal para iniciar automaticamente no login do Windows.
# Execute: powershell -ExecutionPolicy Bypass -File scripts\instalar-servico-agente.ps1
#
# Preferencial: use instalar-agente.bat (instalador Python completo).

$ErrorActionPreference = "Stop"
$Raiz = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Python = Join-Path $Raiz ".venv\Scripts\python.exe"

if (-not (Test-Path $Python)) {
    Write-Host "Ambiente virtual nao encontrado. Executando instalador completo..." -ForegroundColor Yellow
    & python "$Raiz\scripts\instalar_agente.py" install
    exit $LASTEXITCODE
}

& $Python "$Raiz\scripts\instalar_agente.py" install
exit $LASTEXITCODE
