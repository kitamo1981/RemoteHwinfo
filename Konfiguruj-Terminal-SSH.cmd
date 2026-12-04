@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0konfiguruj-terminal-ssh.ps1" %*
exit /b %errorlevel%
