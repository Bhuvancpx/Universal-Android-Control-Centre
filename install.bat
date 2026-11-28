@echo off
rem ---------------------------------------------------------------------------
rem  RedmiA5 Control Center - installer
rem  * works when double-clicked: everything is relative to this file's folder
rem  * never installs packages globally: all packages go into .venv
rem  * an existing .venv is reused, never deleted or recreated
rem  * no exact PySide6 pin, so a wheel that matches the installed Python is used
rem ---------------------------------------------------------------------------
setlocal EnableExtensions
cd /d "%~dp0"

set "NO_PAUSE="
if /i "%~1"=="--no-pause" set "NO_PAUSE=1"

set "PROJECT=%~dp0"
set "VENV=%PROJECT%.venv"
set "VENV_PY=%PROJECT%.venv\Scripts\python.exe"

echo ===============================================================
echo  RedmiA5 Control Center - installation
echo  Project: %PROJECT%
echo ===============================================================
echo.

rem ---------- 1. find the system Python (used only to create the venv)
set "SYS_PY="
py -3 --version >nul 2>nul && set "SYS_PY=py -3"
if not defined SYS_PY python --version >nul 2>nul && set "SYS_PY=python"
if not defined SYS_PY call :fail "Python was not found. Install Python 3.10 or newer from python.org and tick 'Add python.exe to PATH'."

for /f "delims=" %%v in ('%SYS_PY% -c "import sys;print(sys.version.split()[0])" 2^>nul') do set "PYVER=%%v"
%SYS_PY% -c "import sys;raise SystemExit(0 if sys.version_info >= (3,10) else 3)"
if errorlevel 1 call :fail "Python %PYVER% is too old. Install Python 3.10 or newer."
echo [1/6] System Python %PYVER% found (%SYS_PY%). No packages will be installed into it.

rem ---------- 2. reuse or create the virtual environment
if exist "%VENV_PY%" (
    echo [2/6] Reusing the existing virtual environment: %VENV%
) else (
    echo [2/6] Creating the virtual environment: %VENV%
    %SYS_PY% -m venv "%VENV%"
    if errorlevel 1 call :fail "Could not create the virtual environment. Check that the folder is writable."
)
"%VENV_PY%" -c "import sys;print('      venv Python', sys.version.split()[0])"
if errorlevel 1 call :fail "The virtual environment in .venv is broken. Delete the .venv folder and run install.bat again."

rem ---------- 3. pip inside the venv only
echo [3/6] Upgrading pip inside the venv...
"%VENV_PY%" -m pip install --upgrade pip --disable-pip-version-check
if errorlevel 1 echo       warning: pip upgrade failed - continuing with the pip already inside .venv

rem ---------- 4. dependencies (already installed versions are kept)
echo.
echo [4/6] Installing requirements.txt ...
"%VENV_PY%" -m pip install -r "%PROJECT%requirements.txt" --disable-pip-version-check
if errorlevel 1 (
    echo       Requirements install failed. Retrying with a direct PySide6 install...
    "%VENV_PY%" -m pip install "PySide6>=6.8" --disable-pip-version-check
    if errorlevel 1 call :fail "Dependency installation failed. Check your internet connection and the messages above."
)

rem ---------- 5. verify the GUI toolkit actually imports
echo.
echo [5/6] Verifying the GUI toolkit...
"%VENV_PY%" -c "import PySide6,sys;print('      PySide6',PySide6.__version__,'on Python',sys.version.split()[0])"
if errorlevel 1 call :fail "PySide6 does not import in .venv. Delete the .venv folder and run install.bat again."

rem ---------- 6. verify the application itself imports
echo [6/6] Verifying that the application modules import...
"%VENV_PY%" -c "import core.adb, core.diagnostics_engine, core.report, core.apps, ui.main_window;print('      application modules imported successfully')"
if errorlevel 1 call :fail "The application modules failed to import. See the error above."

echo.
echo ===============================================================
echo  Installation complete.
echo  Start the app by double-clicking run.bat
echo ===============================================================
if not defined NO_PAUSE pause
exit /b 0

:fail
echo.
echo [ERROR] %~1
echo.
if not defined NO_PAUSE pause
exit /b 1
