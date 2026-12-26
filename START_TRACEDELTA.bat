@echo off
setlocal
cd /d "%~dp0"
title TraceDelta
if not exist "%~dp0portable\vendor-windows-x64" (
    if exist "%~dp0.venv\Scripts\python.exe" (
        "%~dp0.venv\Scripts\python.exe" -m tracedelta.cli serve --binary "%~dp0bin\fixture.exe"
        exit /b
    )
    echo Source checkout detected. Download the portable release for one-click use, or run scripts\setup.ps1 first.
    pause
    exit /b 1
)
echo Starting TraceDelta portable edition...
echo.
py -3.13 -I -X utf8 -c "import sys,sysconfig; assert sys.version_info[:2]==(3,13) and sysconfig.get_platform()=='win-amd64' and not sysconfig.get_config_var('Py_GIL_DISABLED')" >nul 2>&1
if not errorlevel 1 goto pylauncher
python -I -X utf8 -c "import sys,sysconfig; assert sys.version_info[:2]==(3,13) and sysconfig.get_platform()=='win-amd64' and not sysconfig.get_config_var('Py_GIL_DISABLED')" >nul 2>&1
if not errorlevel 1 goto pathpython
set "PYTHON_EXE=%LocalAppData%\Programs\Python\Python313\python.exe"
if exist "%PYTHON_EXE%" (
    "%PYTHON_EXE%" -I -X utf8 -c "import sys,sysconfig; assert sys.version_info[:2]==(3,13) and sysconfig.get_platform()=='win-amd64' and not sysconfig.get_config_var('Py_GIL_DISABLED')" >nul 2>&1
    if not errorlevel 1 goto directpython
)
set "PYTHON_EXE=%ProgramFiles%\Python313\python.exe"
if exist "%PYTHON_EXE%" (
    "%PYTHON_EXE%" -I -X utf8 -c "import sys,sysconfig; assert sys.version_info[:2]==(3,13) and sysconfig.get_platform()=='win-amd64' and not sysconfig.get_config_var('Py_GIL_DISABLED')" >nul 2>&1
    if not errorlevel 1 goto directpython
)
set "PYTHON_EXE=%~dp0portable\python313\python.exe"
if exist "%PYTHON_EXE%" (
    echo Using the bundled portable Python 3.13 runtime.
    goto directpython
)
echo Could not find standard 64-bit Python 3.13 or the included portable runtime.
echo Re-extract the entire ZIP. No Go installation is needed.
goto fail
:pylauncher
py -3.13 -I -S -B -X utf8 "%~dp0start_tracedelta.py" %*
if errorlevel 1 goto fail
exit /b 0
:pathpython
python -I -S -B -X utf8 "%~dp0start_tracedelta.py" %*
if errorlevel 1 goto fail
exit /b 0
:directpython
"%PYTHON_EXE%" -I -S -B -X utf8 "%~dp0start_tracedelta.py" %*
if errorlevel 1 goto fail
exit /b 0
:fail
echo.
echo TraceDelta stopped. Send a screenshot of the error above for help.
pause
exit /b 1
