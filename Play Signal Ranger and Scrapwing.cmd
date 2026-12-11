@echo off
cd /d "%~dp0"
python modding.py play signal-and-scrapwing
if errorlevel 1 pause
