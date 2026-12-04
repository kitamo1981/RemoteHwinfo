@echo off
setlocal
if not exist "%~dp0Uruchom.cmd" (
    echo Brak Uruchom.cmd. Rozpakuj ponownie caly Stan-PC.zip.
    pause
    exit /b 1
)
call "%~dp0Uruchom.cmd" --install
if errorlevel 1 exit /b 1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0instaluj-host-ssh.ps1"
if errorlevel 1 exit /b 1
echo Mozesz teraz otworzyc Uruchom.cmd.
pause
