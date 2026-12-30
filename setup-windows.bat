@echo off
rem Double-click this file once. It installs everything the clip agent needs. All of it is free.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\setup-windows.ps1"
set RESULT=%ERRORLEVEL%
if not defined CI pause
exit /b %RESULT%
