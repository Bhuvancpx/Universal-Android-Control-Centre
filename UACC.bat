@echo off
setlocal EnableDelayedExpansion

:: UACC - Universal Android Control Centre
:: One-click launcher for the application
:: Finds Python, creates/repairs venv, installs dependencies if needed, launches main.py

set "SCRIPT_DIR=%~dp0"
set "PROJECT_DIR=%SCRIPT_DIR%"
set "VENV_DIR=%PROJECT_DIR%.venv"
set "PYTHON="
set "PY_VERSION_OK=0"
set "DEPS_UP_TO_DATE=0"
set "ERROR_MSG="

:: ------------------------------------------------------------------
:: Step 1: Find Python (try py launcher first, then python on PATH)
:: ------------------------------------------------------------------
where py >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    for /f "tokens=1 delims= " %%P in ('where py') do (
        if not defined PYTHON (
            set "PYTHON=%%P"
        )
    )
)

if not defined PYTHON (
    where python >nul 2>&1
    if %ERRORLEVEL% EQU 0 (
        for /f "tokens=1 delims= " %%P in ('where python') do (
            if not defined PYTHON (
                set "PYTHON=%%P"
            )
        )
    )
)

if not defined PYTHON (
    set "ERROR_MSG=Python not found. Install Python 3.10+ from https://python.org and try again."
    goto :error
)

:: ------------------------------------------------------------------
:: Step 2: Check Python version (need 3.10+)
:: ------------------------------------------------------------------
for /f "tokens=2" %%V in ('"%PYTHON%" --version 2^>^&1') do set "PY_VERSION=%%V"

:: Extract major.minor from version string like "Python 3.12.0"
:: offset 7 skips "Python " so token 1 is the major and token 2 the minor version
for /f "tokens=1,2 delims=." %%A in ("%PY_VERSION:~7,5%") do (
    set "PY_MAJOR=%%A"
    set "PY_MINOR=%%B"
)

if %PY_MAJOR% LSS 3 (
    set "ERROR_MSG=Python 3.x is required. Found Python %PY_VERSION%."
    goto :error
)
if %PY_MAJOR% EQU 3 (
    if %PY_MINOR% LSS 10 (
        set "ERROR_MSG=Python 3.10 or later is required. Found Python %PY_VERSION%."
        goto :error
    )
)

set "PY_VERSION_OK=1"

:: ------------------------------------------------------------------
:: Step 3: Check or create virtual environment
:: ------------------------------------------------------------------
if exist "%VENV_DIR%\Scripts\python.exe" (
    :: venv exists — check if it's usable
    "%VENV_DIR%\Scripts\python.exe" --version >nul 2>&1
    if %ERRORLEVEL% NEQ 0 (
        echo [UACC] Virtual environment is broken. Recreating...
        rd /s /q "%VENV_DIR%" >nul 2>&1
        goto :create_venv
    )
    goto :check_deps
)

:create_venv
echo [UACC] Creating virtual environment...
"%PYTHON%" -m venv "%VENV_DIR%" >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    set "ERROR_MSG=Failed to create virtual environment. Check Python permissions."
    goto :error
)
echo [UACC] Virtual environment created.

:: ------------------------------------------------------------------
:: Step 4: Check if dependencies are installed
:: ------------------------------------------------------------------
:check_deps
"%VENV_DIR%\Scripts\python.exe" -c "import PySide6" >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    echo [UACC] Dependencies satisfied.
    goto :run
)

:: ------------------------------------------------------------------
:: Step 5: Install dependencies
:: ------------------------------------------------------------------
echo [UACC] Installing dependencies...
if not exist "%PROJECT_DIR%requirements.txt" (
    set "ERROR_MSG=requirements.txt not found in project directory."
    goto :error
)

"%VENV_DIR%\Scripts\pip.exe" install -r "%PROJECT_DIR%requirements.txt" >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    set "ERROR_MSG=Failed to install dependencies. Check your internet connection and requirements.txt."
    goto :error
)
echo [UACC] Dependencies installed.

:: ------------------------------------------------------------------
:: Step 6: Run the application
:: ------------------------------------------------------------------
:run
echo [UACC] Starting Universal Android Control Centre...
"%VENV_DIR%\Scripts\python.exe" "%PROJECT_DIR%main.py"
set "EXIT_CODE=%ERRORLEVEL%"

if %EXIT_CODE% EQU 0 (
    echo.
    echo [UACC] Application exited normally.
) else (
    echo.
    echo [UACC] Application exited with code %EXIT_CODE%.
)

pause
exit /b %EXIT_CODE%

:: ------------------------------------------------------------------
:: Error handler
:: ------------------------------------------------------------------
:error
echo.
echo ================================================
echo  UACC - Launch Error
echo ================================================
echo.
echo %ERROR_MSG%
echo.
echo Troubleshooting:
echo   - Install Python 3.10+ from https://python.org
echo   - Run install.bat manually to set up the environment
echo   - Check that requirements.txt exists in the project folder
echo.
pause
exit /b 1
