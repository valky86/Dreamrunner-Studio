@echo off
setlocal enabledelayedexpansion
title Stop Dreamrunner Studio

echo =====================================================================
echo                     STOP DREAMRUNNER STUDIO
echo       Releasing Port 8090 and Stopping Hanging Server Processes
echo =====================================================================
echo.
echo [*] Checking for processes listening on Port 8090...

set "FOUND=0"
for /f "tokens=5" %%a in ('netstat -ano -p tcp ^| findstr ":8090" ^| findstr "LISTENING"') do (
    set "PID=%%a"
    if defined PID (
        if not "!PID!"=="0" (
            echo [*] Found Dreamrunner process with PID !PID! on port 8090.
            echo [*] Terminating process !PID!...
            taskkill /F /PID !PID! >nul 2>&1
            if !errorlevel! equ 0 (
                echo [OK] Successfully stopped process !PID!.
            ) else (
                echo [*] Retrying with PowerShell force-kill...
                powershell -NoProfile -ExecutionPolicy Bypass -Command "Stop-Process -Id !PID! -Force -ErrorAction SilentlyContinue" >nul 2>&1
            )
            set "FOUND=1"
        )
    )
)

timeout /t 1 /nobreak >nul 2>&1

if "!FOUND!"=="0" (
    echo [*] No active server was found listening on port 8090.
) else (
    echo [*] Termination signal sent.
)

echo.
echo [*] Verifying port 8090 status...
netstat -ano -p tcp | findstr ":8090" | findstr "LISTENING" >nul 2>&1
if %errorlevel% equ 0 (
    echo [!] Warning: Port 8090 still appears to be occupied.
    echo [*] Attempting deep cleanup of python processes running run.py...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process -Filter \"Name LIKE 'python%%'\" | Where-Object { $_.CommandLine -like '*run.py*' } | ForEach-Object { Write-Host ('Stopping PID: ' + $_.ProcessId); Stop-Process -Id $_.ProcessId -Force }"
) else (
    echo [OK] Port 8090 is completely free!
    echo [OK] You can now safely launch Dreamrunner via Launch_Dreamrunner.bat.
)

echo.
echo =====================================================================
pause
