@echo off
rem Opens the full Smart University app with the full sample database.
rem   start.bat          desktop app
rem   start.bat --web    web version on http://127.0.0.1:8000 (needs: pip install -e ".[web]")
rem Your changes are saved in database\my_university.db; delete it to start again from the full database.
cd /d "%~dp0"
if not exist "database\my_university.db" copy /y "database\smart_university.db" "database\my_university.db" >nul
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% -m app --db database\my_university.db %*
if errorlevel 1 pause
