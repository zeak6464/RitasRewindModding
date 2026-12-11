@echo off
cd /d "%~dp0"
where pythonw.exe >nul 2>nul
if errorlevel 1 (
    python mod_manager.py
    if errorlevel 1 pause
) else (
    start "" pythonw.exe "%~dp0mod_manager.py"
)
