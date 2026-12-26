@echo off
cd /d "%~dp0"
set "PYEXE=%~dp0portable\python313\python.exe"
if not exist "%PYEXE%" set "PYEXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PYEXE%" (
    echo Download the portable release or build the source checkout first.
    pause
    exit /b 1
)

echo TraceDelta API example - local test servers only
"%PYEXE%" "%~dp0scripts\api_example.py"
pause
