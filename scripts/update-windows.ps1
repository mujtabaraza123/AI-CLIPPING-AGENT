# Called by update-windows.bat. ASCII only (Windows PowerShell 5.1).
# Two ways to use it:
#   1. In the folder where the clip agent is installed: downloads the newest version and installs it.
#   2. In a freshly unzipped new version: asks for the old folder and updates that one. This is for the first update.
# Never changed: config.toml, secrets, data. They are also copied to the folder "backups" first.
param(
    [string]$Old = "",      # the installed clip agent
    [string]$New = "",      # an unzipped new version; empty: this folder, or download
    [switch]$Yes            # do not ask
)
$ProgressPreference = "SilentlyContinue"  # its bar makes downloads many times slower
$Link = "https://github.com/mujtabaraza123/AI-CLIPPING-AGENT/archive/refs/heads/ai-agent-development.zip"
$Here = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$ProgramFolders = @("clipagent", "scripts", "docs", "tests")
$script:Replaced = $false
$script:Backup = ""

function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }

function Copy-Folder($from, $to, $options) {
    # robocopy is part of Windows and copes with long names. Results from 8 up are failures.
    & robocopy $from $to /R:2 /W:2 /NFL /NDL /NJH /NJS /NP $options | Out-Null
    return $LASTEXITCODE -lt 8
}

function Restore-Program {
    Say "Putting the old version back ..." "Yellow"
    foreach ($name in $ProgramFolders) {
        $saved = Join-Path $script:Backup "program\$name"
        if (Test-Path $saved) { [void](Copy-Folder $saved (Join-Path $Old $name) @("/MIR")) }
    }
    Get-ChildItem (Join-Path $script:Backup "program") -File -Force | Copy-Item -Destination $Old -Force
    # The new version may have prepared the database for itself. Nothing was added to it, so the copy is complete.
    if ($script:Database) {
        Get-ChildItem (Split-Path $script:Database) -Filter "clipagent.db*" | Remove-Item -Force
        Get-ChildItem (Join-Path $script:Backup "database") -File | Copy-Item -Destination (Split-Path $script:Database) -Force
    }
}

function Stop-Update($message) {
    Write-Host ""
    if ($script:Replaced) { Restore-Program }
    Say "UPDATE STOPPED: $message" "Red"
    Say "Your settings, videos and clips are unchanged."
    exit 1
}

function Find-Program($folder) {
    # Unzipping often makes a folder inside a folder of the same name.
    if (-not $folder -or -not (Test-Path -LiteralPath $folder)) { return $null }
    foreach ($place in @($folder) + @(Get-ChildItem -LiteralPath $folder -Directory -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })) {
        if ((Test-Path -LiteralPath (Join-Path $place "clipagent\cli.py")) -and (Test-Path -LiteralPath (Join-Path $place "pyproject.toml"))) {
            return (Resolve-Path -LiteralPath $place).Path
        }
    }
    return $null
}

function Test-Installed($folder) {
    return $folder -and ((Test-Path -LiteralPath (Join-Path $folder ".venv")) -or (Test-Path -LiteralPath (Join-Path $folder "data")))
}

function Find-Old {
    $places = @((Split-Path $Here), (Split-Path (Split-Path $Here)))
    foreach ($name in @("MyDocuments", "Desktop")) { $places += [Environment]::GetFolderPath($name) }
    $places += Join-Path $env:USERPROFILE "Downloads"
    foreach ($place in ($places | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -Unique)) {
        foreach ($folder in Get-ChildItem -LiteralPath $place -Directory -ErrorAction SilentlyContinue) {
            $found = Find-Program $folder.FullName
            if ($found -and $found -ne $Here -and (Test-Installed $found)) { $found }
        }
    }
}

function Get-Size($folder) {
    if (-not (Test-Path -LiteralPath $folder)) { return 0 }
    $sum = (Get-ChildItem -LiteralPath $folder -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum
    if ($sum) { return $sum } else { return 0 }
}

function Get-Marks {
    # Fingerprints of the files that must not change. They are compared, never shown.
    $files = @(Join-Path $Old "config.toml")
    if (Test-Path (Join-Path $Old "secrets")) { $files += @(Get-ChildItem (Join-Path $Old "secrets") -File -Force -Recurse | ForEach-Object { $_.FullName }) }
    return ($files | Where-Object { Test-Path -LiteralPath $_ } | Sort-Object | ForEach-Object { "$_ " + (Get-FileHash -LiteralPath $_).Hash }) -join "`n"
}

function Get-Counts {
    if (-not (Test-Path -LiteralPath $script:Database)) { return "no videos yet" }
    return "$(& $Python (Join-Path $New 'scripts\count_data.py') $script:Database)".Trim()
}

Say "Clip agent update" "Cyan"

# ------------------------------------------------------------------ which folder is updated
if (-not $Old -and (Test-Installed $Here)) { $Old = $Here }
if (-not $Old) {
    if (-not $New) { $New = $Here }
    foreach ($found in @(Find-Old)) {
        Write-Host "`nFound your clip agent here:`n  $found"
        if ((Read-Host "Update this one? Type y or n") -match "^[yY]") { $Old = $found; break }
    }
    if (-not $Old) {
        Write-Host "`nDrag your OLD clip agent folder (the one you use now) into this window, then press Enter."
        $Old = (Read-Host "Old folder").Trim().Trim('"').Trim("'")
    }
}
$Old = Find-Program $Old
if (-not (Test-Installed $Old)) { Stop-Update "There is no installed clip agent in that folder." }
if (-not $New -and $Old -ne $Here) { $New = $Here }
if (Test-Path (Join-Path $Old ".git")) { Stop-Update "This folder came from Git. Update it with: git pull" }
Write-Host "`nUpdating: $Old"
$Python = Join-Path $Old ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) { Stop-Update "The program parts are missing. Run setup-windows.bat in that folder first." }

$running = @(Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith((Join-Path $Old ".venv"), [StringComparison]::OrdinalIgnoreCase) })
if ($running.Count) { Stop-Update "The clip agent is running. Close its black window, wait a moment, and try again." }

# ------------------------------------------------------------------ the new version
if (-not $New) {
    Write-Host "`nStep 1 of 4: downloading the new version"
    $temporary = Join-Path ([IO.Path]::GetTempPath()) ("clipagent-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
    New-Item -ItemType Directory $temporary | Out-Null
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest $Link -OutFile (Join-Path $temporary "new.zip") -UseBasicParsing -ErrorAction Stop
        Expand-Archive (Join-Path $temporary "new.zip") (Join-Path $temporary "new") -ErrorAction Stop
    } catch {
        Stop-Update "The download failed. Check your internet connection. ($($_.Exception.Message))"
    }
    $New = Join-Path $temporary "new"
} else {
    Write-Host "`nStep 1 of 4: using the new version in $New"
}
$New = Find-Program $New
if (-not $New -or -not (Test-Path (Join-Path $New "scripts\count_data.py"))) { Stop-Update "The new version is incomplete. Download it again." }

# ------------------------------------------------------------------ backup
Write-Host "`nStep 2 of 4: backup"
Push-Location $Old
$data = "$(& $Python -c 'from clipagent.config import load_settings; print(load_settings().home)' 2>$null)".Trim()
Pop-Location
if (-not $data) { $data = Join-Path $Old "data" }
$script:Database = Join-Path $data "clipagent.db"
$marks = Get-Marks
$counts = Get-Counts
$script:Backup = Join-Path $Old ("backups\" + (Get-Date -Format "yyyy-MM-dd_HH-mm-ss"))
New-Item -ItemType Directory (Join-Path $script:Backup "program") -Force | Out-Null
$ok = $true
if (Test-Path (Join-Path $Old "config.toml")) { Copy-Item (Join-Path $Old "config.toml") $script:Backup }
if (Test-Path (Join-Path $Old "secrets")) {
    # /COPY:DATS keeps the rule that only you may read these files.
    $ok = Copy-Folder (Join-Path $Old "secrets") (Join-Path $script:Backup "secrets") @("/E", "/COPY:DATS")
}
foreach ($name in $ProgramFolders) { if (Test-Path (Join-Path $Old $name)) { $ok = (Copy-Folder (Join-Path $Old $name) (Join-Path $script:Backup "program\$name") @("/E", "/XD", "__pycache__")) -and $ok } }
Get-ChildItem $Old -File -Force | Where-Object { $_.Name -ne "config.toml" -and $_.Name -ne "setup-log.txt" } | Copy-Item -Destination (Join-Path $script:Backup "program")
if (Test-Path -LiteralPath $script:Database) {
    New-Item -ItemType Directory (Join-Path $script:Backup "database") | Out-Null
    Get-ChildItem $data -Filter "clipagent.db*" | Copy-Item -Destination (Join-Path $script:Backup "database")
}
$skip = @()
if (Test-Path $data) {
    $size = Get-Size $data
    $drive = New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($script:Backup))
    $room = $drive.AvailableFreeSpace - 3GB
    if ($size -gt $room) { $skip = @("/XD", (Join-Path $data "sources"), (Join-Path $data "work")); $size -= (Get-Size (Join-Path $data "sources")) + (Get-Size (Join-Path $data "work")) }
    if ($size -gt $room) { Stop-Update "There is not enough free disk space for the backup ($([math]::Round($size / 1GB, 1)) GB are needed)." }
    Write-Host ("  copying your videos, clips and records ({0:N1} GB)" -f ($size / 1GB))
    $ok = (Copy-Folder $data (Join-Path $script:Backup "data") (@("/E", "/XD", (Join-Path $Old "backups")) + $skip)) -and $ok
    if ($skip.Count) { Say "  The disk is too full to copy the original videos, too. The update does not touch them." "Yellow" }
}
if (-not $ok) { Stop-Update "The backup is not complete. Is the disk full, or is a file open in another program?" }
Say "  saved in $($script:Backup)" "Green"

# ------------------------------------------------------------------ replace the program, nothing else
Write-Host "`nStep 3 of 4: the new version"
$script:Replaced = $true
foreach ($name in $ProgramFolders) {
    if (-not (Copy-Folder (Join-Path $New $name) (Join-Path $Old $name) @("/MIR", "/XD", "__pycache__"))) { Stop-Update "The folder $name could not be replaced." }
}
[void](Copy-Folder (Join-Path $New ".streamlit") (Join-Path $Old ".streamlit") @("/E", "/XF", "secrets.toml"))
try {
    Get-ChildItem $New -File -Force | Where-Object { $_.Name -ne "config.toml" } | Copy-Item -Destination $Old -Force -ErrorAction Stop
} catch { Stop-Update "A file could not be replaced. ($($_.Exception.Message))" }

Write-Host "`nStep 4 of 4: the program parts"
$env:CLIPAGENT_UPDATE = "1"
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Old "scripts\setup-windows.ps1") | Out-Host
if ($LASTEXITCODE -ne 0) { Stop-Update "The new version could not be set up. See above." }

# ------------------------------------------------------------------ is everything still there?
if ((Get-Marks) -ne $marks) { Stop-Update "A settings file changed during the update. Look into $($script:Backup)." }
$now = Get-Counts
if ($now -ne $counts) { Stop-Update "The records differ: before '$counts', now '$now'." }
Write-Host ""
Say "UPDATE FINISHED" "Green"
Say "Checked: your settings and secrets are the same as before. Kept: $now."
Say "Backup: $($script:Backup)"
if ($Old -ne $Here) { Say "Keep using your old folder: $Old`nThe new folder is not needed any more." }
Say "Now double-click start-windows.bat in $Old"
exit 0
