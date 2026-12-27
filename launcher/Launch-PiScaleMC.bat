@echo off
setlocal EnableExtensions
title PiScaleMC Control Panel (Windows)

set "SCRIPT_DIR=%~dp0"
set "MANAGER=%SCRIPT_DIR%manage_server.py"

where py >nul 2>nul
if %ERRORLEVEL%==0 (
  py -3 "%MANAGER%" %*
  exit /b %ERRORLEVEL%
)

where python >nul 2>nul
if %ERRORLEVEL%==0 (
  python "%MANAGER%" %*
  exit /b %ERRORLEVEL%
)

echo [launcher][ERROR] Python 3 was not found.
echo Install Python 3 from https://www.python.org/downloads/ (or: winget install Python.Python.3.12).
pause
exit /b 1
