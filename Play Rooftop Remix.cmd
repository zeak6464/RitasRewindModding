@echo off
cd /d "%~dp0"
python modding.py play rooftop-remix
if errorlevel 1 pause
