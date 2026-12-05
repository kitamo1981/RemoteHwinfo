@echo off
setlocal
cd /d "%~dp0" || exit /b 1
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~dp0Uruchom.cmd' -WorkingDirectory '%~dp0' -Verb RunAs"
