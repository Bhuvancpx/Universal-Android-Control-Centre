@echo off
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
%PY% -m venv .venv || goto err
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto err
echo.
echo Installation finished. Start the app with run.bat
pause
exit /b 0
:err
echo.
echo Installation failed. Install Python 3.10+ from python.org (tick "Add to PATH") and retry.
pause
exit /b 1
