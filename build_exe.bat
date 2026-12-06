@echo off
REM Builds a single-file AirGuardians.exe (Windows). Needs internet once, to install PyInstaller.
cd /d "%~dp0"
py -3 -m pip install pyinstaller
py -3 -m PyInstaller --noconfirm --onefile --name AirGuardians --add-data "static;static" --add-data "zones.json;." app.py
echo.
echo Done. Your program is:  dist\AirGuardians.exe   (send that single file to your friend)
pause
