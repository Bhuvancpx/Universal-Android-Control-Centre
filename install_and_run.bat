@echo off
rem Installs (only if needed) and then launches RedmiA5 Control Center.
setlocal EnableExtensions
cd /d "%~dp0"

call "%~dp0install.bat" --no-pause
if errorlevel 1 (
    echo.
    echo Setup failed - the application was not started.
    pause
    exit /b 1
)

echo.
call "%~dp0run.bat"
exit /b %ERRORLEVEL%
