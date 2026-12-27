@echo off
setlocal EnableExtensions
title PiScaleMC Universal Launcher (Windows)

set "SCRIPT_DIR=%~dp0"
set "REPO_ROOT=%SCRIPT_DIR%.."
set "PS_SCRIPT=%REPO_ROOT%\deploy\build-and-run-windows.ps1"

:menu
echo.
echo ========================================
echo   PiScaleMC Universal Launcher (Windows)
echo ========================================
echo   [1] Start Server (auto-RAM)
echo   [2] Open Offline Telemetry Dashboard
echo   [3] Build Plugin + Check JDK 21
echo   [4] Hardware Check Only
echo   [5] Exit
set /p "CHOICE=Choose an option [1-5]: "

if "%CHOICE%"=="1" (
  powershell -ExecutionPolicy Bypass -File "%PS_SCRIPT%" -Run -Engine folia -Profile vanilla-faithful -Gc auto
  pause
  goto menu
)
if "%CHOICE%"=="2" (
  echo Starting dashboard at http://127.0.0.1:8765/ (Ctrl+C to stop)...
  py -3 "%REPO_ROOT%\benchmark\serve_dashboard.py" --telemetry "%REPO_ROOT%\local-server\plugins\PiScaleMC\telemetry.json" --results-dir "%REPO_ROOT%\benchmark\results" --port 8765
  pause
  goto menu
)
if "%CHOICE%"=="3" (
  powershell -ExecutionPolicy Bypass -File "%PS_SCRIPT%" -Build
  pause
  goto menu
)
if "%CHOICE%"=="4" (
  powershell -ExecutionPolicy Bypass -File "%PS_SCRIPT%" -CheckOnly
  pause
  goto menu
)
if "%CHOICE%"=="5" (
  exit /b 0
)
echo Invalid choice "%CHOICE%" - enter 1-5.
goto menu
