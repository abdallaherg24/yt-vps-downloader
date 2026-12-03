@echo off
setlocal
cd /d "%~dp0"
set "PY_CMD="
py -3.11 --version >nul 2>&1 && set "PY_CMD=py -3.11"
if not defined PY_CMD python --version >nul 2>&1 && set "PY_CMD=python"
if not defined PY_CMD if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PY_CMD="%LOCALAPPDATA%\Programs\Python\Python311\python.exe""
if not defined PY_CMD if exist "%ProgramFiles%\Python311\python.exe" set "PY_CMD="%ProgramFiles%\Python311\python.exe""
if not defined PY_CMD (
    echo Python 3.11 was not found. Run setup_windows.ps1 first.
    pause
    exit /b 1
)
start "" /b cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:8080"
%PY_CMD% web_ui.py
if errorlevel 1 pause
