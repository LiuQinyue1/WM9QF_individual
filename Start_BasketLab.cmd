@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" -B manage.py runhttps %*
if errorlevel 1 (
    pause
    exit /b 1
)
