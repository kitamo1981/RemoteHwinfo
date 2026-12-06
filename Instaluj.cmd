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
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0zadanie-admin.ps1" -Install
if errorlevel 1 (
    echo Uwaga: nie udalo sie skonfigurowac automatycznego uruchamiania jako administrator.
    echo Panel nadal zadziala, a do pomiaru per SSD uzyj Uruchom-Admin.cmd.
)
echo Mozesz teraz otworzyc Uruchom.cmd.
pause
