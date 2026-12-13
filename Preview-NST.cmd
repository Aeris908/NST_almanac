@echo off
cd /d "%~dp0"
python -B preview_local.py
if errorlevel 1 pause
