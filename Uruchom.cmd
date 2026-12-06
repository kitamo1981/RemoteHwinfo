@echo off
setlocal
cd /d "%~dp0" || goto :fail
if not exist "instalacja.ps1" (
    echo Brak instalacja.ps1. Rozpakuj ponownie caly Stan-PC.zip.
    goto :fail
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0instalacja.ps1"
if errorlevel 1 goto :fail
if /i "%~1"=="--install" exit /b 0

if /i "%~1"=="--help" goto :console
if /i "%~1"=="-h" goto :console
if "%~1"=="" (
    if exist "%~dp0zadanie-admin.ps1" (
        powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0zadanie-admin.ps1" -Run >nul 2>&1
        if not errorlevel 1 exit /b 0
    )
)
start "" ".venv\Scripts\pythonw.exe" -X utf8 windows_tray.py %*
if errorlevel 1 goto :fail
exit /b 0

:console
".venv\Scripts\python.exe" -X utf8 monitor.py %*
if errorlevel 1 goto :fail
exit /b 0

:fail
echo.
echo Panel nie zostal uruchomiony.
pause
exit /b 1
