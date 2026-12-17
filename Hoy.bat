@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Falta instalar el entorno de Python. Revisa README.md.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m scripts.course_review --inventory-only
".venv\Scripts\python.exe" main.py web
if errorlevel 1 pause
