@echo off
rem Double-click this file to start the clip agent. Closing this window stops it.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\start-windows.ps1"
set RESULT=%ERRORLEVEL%
if not defined CI pause
exit /b %RESULT%
