@echo off
cd /d "%~dp0"
where pythonw.exe >nul 2>nul
if errorlevel 1 (
    python content_editor.py
    if errorlevel 1 pause
) else (
    start "" pythonw.exe "%~dp0content_editor.py"
)

