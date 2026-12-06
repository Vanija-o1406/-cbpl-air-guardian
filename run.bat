@echo off
cd /d "%~dp0"
echo Starting AirGuardians ... (close this window to stop it)
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 app.py %*
  goto done
)
where python >nul 2>nul
if %errorlevel%==0 (
  python app.py %*
  goto done
)
echo.
echo Python 3 was not found on this computer.
echo Install it from https://www.python.org/downloads/ and TICK "Add python.exe to PATH",
echo then double-click run.bat again.
:done
pause
