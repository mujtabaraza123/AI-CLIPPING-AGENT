# Shared by the setup and start scripts.
$env:PYTHONUTF8 = "1"

function Update-Path {
    # Programs installed a moment ago are only visible after reading the setting again.
    $parts = @($env:Path) + [Environment]::GetEnvironmentVariable("Path", "User") + [Environment]::GetEnvironmentVariable("Path", "Machine")
    $parts += "$env:LOCALAPPDATA\Microsoft\WinGet\Links"
    $env:Path = (($parts -join ";") -split ";" | Where-Object { $_ } | Select-Object -Unique) -join ";"
}

function Test-FFmpeg {
    if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { return $false }
    if (-not (Get-Command ffprobe -ErrorAction SilentlyContinue)) { return $false }
    return [bool]((& ffmpeg -hide_banner -filters 2>$null) -match "\sass\s")
}
