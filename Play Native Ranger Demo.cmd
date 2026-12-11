@echo off
cd /d "%~dp0"
python modding.py play native-ranger-demo
if errorlevel 1 pause
