@echo off
rem Double-click this file to update the clip agent. Your settings, secrets, videos and clips are kept and backed up.
rem The first time: run it from the NEW folder. It asks for your old folder and updates that one.
cd /d "%~dp0"
rem This block is read as a whole before it runs, because the update also replaces this file.
(
  powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\update-windows.ps1" %*
  if errorlevel 1 (
    if not defined CI pause
    exit /b 1
  ) else (
    if not defined CI pause
    exit /b 0
  )
)
