@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    python -m venv .venv || goto fail
)
.venv\Scripts\python.exe -m pip install -r requirements.txt || goto fail
.venv\Scripts\python.exe setup_demo.py || goto fail
echo Open http://127.0.0.1:5000 in your browser.
.venv\Scripts\python.exe run.py
exit /b
:fail
echo Setup failed. Check Python installation and internet access for dependencies.
pause
exit /b 1
