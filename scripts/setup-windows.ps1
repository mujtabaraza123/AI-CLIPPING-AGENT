# Called by setup-windows.bat. Safe to run again: finished steps are skipped. ASCII only (Windows PowerShell 5.1).
Set-Location (Join-Path $PSScriptRoot "..")
. (Join-Path $PSScriptRoot "common-windows.ps1")

function Stop-Setup($message) {
    Write-Host ""
    Write-Host "SETUP STOPPED: $message" -ForegroundColor Red
    exit 1
}

function Install-Free($id, $name, $link) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Stop-Setup "$name is missing and Windows cannot install it by itself. Install it from $link and run this again."
    }
    Write-Host "Installing $name (free) ..."
    winget install --exact --id $id --source winget --accept-package-agreements --accept-source-agreements --disable-interactivity | Out-Host
    Update-Path
}

function Find-Python {
    # Exactly 3.13: every part of the program has a ready-made package for it.
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $found = & py -3.13 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $found) { return "$found".Trim() }
    }
    foreach ($place in @("$env:LOCALAPPDATA\Programs\Python\Python313\python.exe", "$env:ProgramFiles\Python313\python.exe")) {
        if (Test-Path $place) { return $place }
    }
    $any = Get-Command python -ErrorAction SilentlyContinue
    if ($any) {
        $version = & $any.Source -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ("$version".Trim() -eq "3.13") { return $any.Source }
    }
    return $null
}

Write-Host "Clip agent setup. This takes about 5 to 30 minutes, depending on your internet connection." -ForegroundColor Cyan
Write-Host "You always see what is happening. If nothing new appears for more than 2 minutes, something is wrong."
Update-Path

Write-Host "`nStep 1 of 4: Python"
$python = Find-Python
if (-not $python) {
    Install-Free "Python.Python.3.13" "Python" "https://www.python.org/downloads/"
    $python = Find-Python
}
if (-not $python) { Stop-Setup "Python 3.13 was not found. Restart the computer and run this again." }
Write-Host "Using $python"

Write-Host "`nStep 2 of 4: FFmpeg (video tool)"
if (-not (Test-FFmpeg)) {
    Install-Free "Gyan.FFmpeg" "FFmpeg" "https://www.gyan.dev/ffmpeg/builds/"
    if (-not (Test-FFmpeg)) { Stop-Setup "FFmpeg was not found. Restart the computer and run this again." }
}
if (-not (Get-Command deno -ErrorAction SilentlyContinue) -and (Get-Command winget -ErrorAction SilentlyContinue)) {
    Install-Free "DenoLand.Deno" "Deno (helps with some YouTube videos)" "https://deno.com"
}

Write-Host "`nStep 3 of 4: the clip agent"
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    & $python -m venv .venv
    if ($LASTEXITCODE -ne 0) { Stop-Setup "The program folder could not be prepared. Is the disk full?" }
}
& .venv\Scripts\python.exe scripts\install_parts.py
if ($LASTEXITCODE -ne 0) { Stop-Setup "Downloading the program parts failed. Check your internet connection and run this again." }
if (-not (Test-Path "config.toml")) { Copy-Item "config.example.toml" "config.toml" }

Write-Host "`nStep 4 of 4: speech recognition model"
if ($env:CLIPAGENT_UPDATE) {
    if (-not $env:CI) { & .venv\Scripts\clipagent.exe models }
} elseif (-not $env:CI) {
    $answer = Read-Host "Will you use videos in Urdu? This downloads 1.6 GB more, once. Type y or n"
    if ($answer -match "^[yY]") { & .venv\Scripts\clipagent.exe models --urdu } else { & .venv\Scripts\clipagent.exe models }
}

Write-Host "`nChecking everything. This takes about a minute."
& .venv\Scripts\clipagent.exe doctor
if ($LASTEXITCODE -ne 0) { Stop-Setup "Something is missing. See the lines marked PROBLEM above." }
Write-Host "`nSETUP FINISHED. Now double-click start-windows.bat" -ForegroundColor Green
exit 0
