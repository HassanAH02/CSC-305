@echo off
cd /d "%~dp0"
python Smart_University_Resource_Optimizer.py
if errorlevel 1 py Smart_University_Resource_Optimizer.py
pause
