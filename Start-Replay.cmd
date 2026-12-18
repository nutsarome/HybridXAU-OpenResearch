@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Please see RUNBOOK.md to install Python dependencies first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -B -m src.launcher
if errorlevel 1 pause
