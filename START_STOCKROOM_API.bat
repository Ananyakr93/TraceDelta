@echo off
setlocal
cd /d "%~dp0"
set "PYEXE=%~dp0portable\python313\python.exe"
if not exist "%PYEXE%" set "PYEXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PYEXE%" (
    echo Download the portable release or build the source checkout first.
    pause
    exit /b 1
)

title Stockroom - independent TraceDelta test API
echo Starting independent Stockroom inventory versions...
echo This needs the bundled Python and Git installed on your computer.
echo Wait for the six addresses. Keep this window open.
"%PYEXE%" -B -X utf8 "%~dp0examples\stockroom_api\run_stockroom.py" --run "%~dp0examples\stockroom_api\run" --base-port 19121
echo Stockroom stopped.
pause
