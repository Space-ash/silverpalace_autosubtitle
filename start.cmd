@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\spas.exe" (
    start "" ".venv\Scripts\spas.exe"
    exit /b
)
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
uv sync --locked
if errorlevel 1 (
    echo Setup failed. See README.md for requirements.
    pause
    exit /b 1
)
start "" ".venv\Scripts\spas.exe"
