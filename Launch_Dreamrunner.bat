@echo off
setlocal
title Dreamrunner Studio
cd /d "%~dp0"

echo =====================================================================
echo                     DREAMRUNNER STUDIO
echo       Autonomous AI Director, Continuous BGM ^& Kinetic Typography
echo =====================================================================
echo.

set "PYTHON_EXE="

rem 1. Check local virtual environment (.venv)
if exist "%~dp0.venv\Scripts\python.exe" (
    set "PYTHON_EXE=%~dp0.venv\Scripts\python.exe"
    echo [*] Using local virtual environment [.venv]
    goto :run
)

rem 2. Check system Python
where python >nul 2>nul
if %errorlevel% equ 0 (
    set "PYTHON_EXE=python"
    echo [*] Using system Python
    goto :run
)

echo [!] Error: Python 3.10+ was not found on your system!
echo     Please install Python 3.10+ or run setup_env.bat first.
pause
exit /b 1

:run
echo [*] Starting Dreamrunner Studio server (Port 8090)...
"%PYTHON_EXE%" run.py %*
if %errorlevel% neq 0 (
    echo.
    echo [!] Server exited with code %errorlevel%.
    pause
)
