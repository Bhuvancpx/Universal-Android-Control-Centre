@echo off
rem ---------------------------------------------------------------------------
rem  Launches RedmiA5 Control Center from the project's own .venv.
rem  Works when double-clicked; paths are relative to this file.
rem ---------------------------------------------------------------------------
setlocal EnableExtensions
cd /d "%~dp0"

set "PROJECT=%~dp0"
set "VENV_PY=%PROJECT%.venv\Scripts\python.exe"

if not exist "%VENV_PY%" (
    echo The virtual environment is missing - running the installer first...
    call "%~dp0install.bat" --no-pause
    if errorlevel 1 (
        pause
        exit /b 1
    )
)

"%VENV_PY%" -c "import PySide6" >nul 2>nul
if errorlevel 1 (
    echo PySide6 is missing from .venv - running the installer first...
    call "%~dp0install.bat" --no-pause
    if errorlevel 1 (
        pause
        exit /b 1
    )
)

echo Starting RedmiA5 Control Center...
"%VENV_PY%" "%PROJECT%main.py"
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
    echo.
    echo The application exited with code %RC%.
    echo Details are in %%APPDATA%%\UniversalAndroidControlCenter\app.log
    pause
)
exit /b %RC%
