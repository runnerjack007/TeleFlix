@echo off
rem Opens TeleFlix, starting its server first if it isn't running (see windows\launcher.py).
rem The first time, it runs install.ps1 to set TeleFlix up in this folder.
cd /d "%~dp0"
if not exist ".venv\Lib\site-packages\uvicorn\__init__.py" (
    echo TeleFlix isn't set up in this folder yet. Running the installer...
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
    if errorlevel 1 pause
    exit /b
)
start "" ".venv\Scripts\pythonw.exe" "%~dp0windows\launcher.py" %*
