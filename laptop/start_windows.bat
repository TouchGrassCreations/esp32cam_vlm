@echo off
REM Run from anywhere: jump to the repo root so the `laptop` package imports.
cd /d "%~dp0.."

REM Use the project virtualenv if there is one.
if exist ".venv\Scripts\activate.bat" call ".venv\Scripts\activate.bat"

python -m uvicorn laptop.app:app --host 0.0.0.0 --port 8000
pause
