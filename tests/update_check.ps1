# Run by GitHub on a real Windows computer: the owner's first update.
# An installation of the version the owner has (from a ZIP, without an update script) gets the version in this folder.
$ErrorActionPreference = "Stop"
$new = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$base = Join-Path $env:RUNNER_TEMP "My Videos"   # with a space, as in real life
$version = "03d823e"
New-Item -ItemType Directory $base -Force | Out-Null

function Test-That($condition, $what) { if ($condition) { Write-Host "ok: $what" } else { throw "FAILED: $what" } }

Push-Location $new
$full = (git rev-parse $version).Trim()
git archive --format=zip --prefix=AI-CLIPPING-AGENT-ai-agent-development/ -o (Join-Path $base "old.zip") $full
git archive --format=zip --prefix=AI-CLIPPING-AGENT-ai-agent-development/ -o (Join-Path $base "new.zip") HEAD
Pop-Location
Expand-Archive (Join-Path $base "old.zip") (Join-Path $base "old")
Expand-Archive (Join-Path $base "new.zip") (Join-Path $base "new")
$old = Join-Path $base "old\AI-CLIPPING-AGENT-ai-agent-development"
$newer = Join-Path $base "new\AI-CLIPPING-AGENT-ai-agent-development"
Test-That (-not (Test-Path "$old\update-windows.bat")) "the old version has no update script"

Write-Host "--- install the old version and use it"
Push-Location $old
cmd /c setup-windows.bat | Out-Host
Test-That ($LASTEXITCODE -eq 0) "the old setup works"
. .\scripts\common-windows.ps1
Update-Path
ffmpeg -v error -f lavfi -i testsrc2=s=640x360:r=25 -t 20 -pix_fmt yuv420p "$base\film.mp4"
$agent = "$old\.venv\Scripts\clipagent.exe"
& $agent authorize own_file --holder Me --evidence "I filmed it myself" | Out-Host
& $agent add "$base\film.mp4" --auth 1 | Out-Host
$ErrorActionPreference = "Continue"   # the program writes its log to the error channel
& $agent worker --once
& $agent approve 1 youtube
& $agent worker --once
$ErrorActionPreference = "Stop"
Add-Content config.toml "`n# my own note"
New-Item -ItemType Directory secrets -Force | Out-Null
Set-Content secrets\youtube_token.json '{"pretend": "not a real token"}'
Set-Content old_part.txt "left alone"
$clip = Get-ChildItem data\clips\*.mp4
Test-That ($clip.Count -eq 1) "the old version made a clip"
$before = Get-FileHash config.toml, secrets\youtube_token.json, $clip.FullName | ForEach-Object Hash
Pop-Location

Write-Host "--- it must refuse while the program is running"
$running = Start-Process $agent -ArgumentList "worker" -WorkingDirectory $old -PassThru -WindowStyle Hidden
Start-Sleep 4
Push-Location $newer
cmd /c update-windows.bat -Old "$old" | Out-Host
Test-That ($LASTEXITCODE -ne 0) "refused while running"
taskkill /PID $running.Id /T /F | Out-Null
Start-Sleep 2

Write-Host "--- a broken new version is taken back"
$broken = Join-Path $base "broken"
Copy-Item $newer $broken -Recurse
Set-Content "$broken\pyproject.toml" "this is not valid"
cmd /c update-windows.bat -Old "$old" -New "$broken" | Out-Host
Test-That ($LASTEXITCODE -ne 0) "the broken version is refused"
Test-That (-not (Test-Path "$old\clipagent\models.py")) "the old program is back"
Test-That ((& $agent --version) -match "\d") "the old program still runs"

Write-Host "--- the first update, by double click in the new folder: it finds the old one and asks"
"y" | cmd /c update-windows.bat | Out-Host
Test-That ($LASTEXITCODE -eq 0) "the update finished"
Pop-Location
Push-Location $old
$after = Get-FileHash config.toml, secrets\youtube_token.json, $clip.FullName | ForEach-Object Hash
Test-That (-not (Compare-Object $before $after)) "settings, secrets and clip are unchanged"
Test-That (Test-Path clipagent\models.py) "the new program is there"
Test-That (Test-Path update-windows.bat) "from now on there is an update script"
Test-That (Test-Path old_part.txt) "other files are left alone"
$backup = Get-ChildItem backups | Sort-Object Name | Select-Object -Last 1 -ExpandProperty FullName
foreach ($part in "config.toml", "secrets\youtube_token.json", "data\clipagent.db", "data\clips\$($clip.Name)", "program\clipagent\cli.py") {
    Test-That (Test-Path (Join-Path $backup $part)) "backup has $part"
}
$ErrorActionPreference = "Continue"
$status = (& $agent clips) -join "`n"
Test-That ($status -match "rendered") "the clip is still listed"
Test-That ((& $agent status) -join "`n" -match "dry_run_ok") "the post is still on record"
& $agent add "$base\film.mp4" --auth 1
Test-That ($LASTEXITCODE -eq 2) "the same film is recognised, not added twice"

Write-Host "--- the next update, by double click in the installed folder, downloads the newest version"
cmd /c update-windows.bat | Out-Host
$result = $LASTEXITCODE
if (Test-Path clipagent\models.py) { Test-That ($result -eq 0) "the second update finished" }
Test-That (-not (Compare-Object $before (Get-FileHash config.toml, secrets\youtube_token.json, $clip.FullName | ForEach-Object Hash))) "still unchanged"
exit 0
