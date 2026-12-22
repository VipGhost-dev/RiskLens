@echo off
setlocal
cd /d "%~dp0"
title RiskLens - Local Analysis

where git >nul 2>&1
if errorlevel 1 (
    echo ERROR: Git is not installed or missing from PATH.
    echo Install Git for Windows and reopen this file.
    pause
    exit /b 1
)

set "RISK_PY_COMMAND=py -3"
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
if errorlevel 1 (
    python -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
    if errorlevel 1 (
        echo ERROR: Python 3.12 or newer is required.
        echo Install Python 3.12, 3.13 or a newer supported version.
        pause
        exit /b 1
    )
    set "RISK_PY_COMMAND=python"
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating local Python environment...
    %RISK_PY_COMMAND% -m venv .venv
    if errorlevel 1 goto failed
)

".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
if errorlevel 1 (
    echo ERROR: Existing .venv is broken or uses Python older than 3.12.
    echo Rename the .venv folder manually and try again.
    pause
    exit /b 1
)

if not exist ".venv\.ready-0120" (
    echo Installing dependencies...
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
    type nul > ".venv\.ready-0120"
)

echo Preparing demonstration repository...
".venv\Scripts\python.exe" scripts\create_demo_repo.py
if errorlevel 1 goto failed

echo.
echo Open http://127.0.0.1:8000 in your browser.
echo To stop the application, press Ctrl+C in this window.
".venv\Scripts\python.exe" -m risklens.launcher
if errorlevel 1 goto failed
pause
exit /b %errorlevel%

:failed
echo.
echo Setup failed. Check the error above, Python, Git and the internet connection.
pause
exit /b 1
