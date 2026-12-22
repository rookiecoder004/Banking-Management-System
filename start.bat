@echo off
setlocal
cd /d "%~dp0"

set "PY_CMD="
where python >nul 2>nul && set "PY_CMD=python"
if not defined PY_CMD (
    where py >nul 2>nul && set "PY_CMD=py -3"
)

if not defined PY_CMD (
    echo [Aurora Bank] Error: Python 3.9+ is required but was not found in PATH.
    echo Please install Python from https://www.python.org/downloads/ and check "Add Python to PATH".
    pause
    exit /b 1
)

echo [Aurora Bank] Starting server at http://127.0.0.1:8000 ...
start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8000"
%PY_CMD% run.py %*

if errorlevel 1 (
    echo.
    echo [Aurora Bank] Server exited with an error.
    pause
)
