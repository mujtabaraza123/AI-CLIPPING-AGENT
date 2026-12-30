# Called by start-windows.bat.
Set-Location (Join-Path $PSScriptRoot "..")
. (Join-Path $PSScriptRoot "common-windows.ps1")
if (-not (Test-Path ".venv\Scripts\clipagent.exe")) {
    Write-Host "The clip agent is not installed yet. Double-click setup-windows.bat first." -ForegroundColor Red
    exit 1
}
Update-Path
Write-Host "Starting. Your browser opens in a moment. Keep this window open; closing it stops the clip agent."
& .venv\Scripts\clipagent.exe start
exit $LASTEXITCODE
