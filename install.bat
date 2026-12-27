@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3.11 or newer from python.org, then run this file again.
  pause
  exit /b 1
)
py -3 -c "import sys; sys.exit(sys.version_info < (3,11))"
if errorlevel 1 (
  echo Python 3.11 or newer is required.
  pause
  exit /b 1
)
py -3 -m venv .venv
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pip install --disable-pip-version-check rlbot==2.0.0b58 rlbot_flatbuffers==0.19.0
if errorlevel 1 goto failed
echo.
echo Done. Run demo.bat to see the page without the game, start.bat to train.
pause
exit /b 0
:failed
echo.
echo Installation failed. The error message is above.
pause
exit /b 1
