@echo off
setlocal
title Dreamrunner Studio Environment Setup
cd /d "%~dp0"

echo =====================================================================
echo              DREAMRUNNER STUDIO VIRTUAL ENVIRONMENT SETUP
echo =====================================================================
echo.

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [!] Error: Python 3.10+ is required but not found in PATH.
    pause
    exit /b 1
)

if not exist "%~dp0.venv\Scripts\python.exe" (
    echo [*] Creating virtual environment (.venv)...
    python -m venv .venv
    if %errorlevel% neq 0 (
        echo [!] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

echo [*] Upgrading pip...
"%~dp0.venv\Scripts\python.exe" -m pip install --upgrade pip

echo [*] Installing dependencies from requirements.txt...
"%~dp0.venv\Scripts\python.exe" -m pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo [!] Failed to install dependencies.
    pause
    exit /b 1
)

if not exist "%~dp0config.json" (
    echo [*] Initializing config.json from config.example.json...
    copy "%~dp0config.example.json" "%~dp0config.json" >nul
)

echo [*] Running environment pre-flight check...
"%~dp0.venv\Scripts\python.exe" dreamrunner_cli.py doctor

echo.
echo =====================================================================
echo [*] Setup completed!
echo [*] Configure your LLM API key in config.json or the Web UI, then
echo     double-click Launch_Dreamrunner.bat to start.
echo =====================================================================
pause
