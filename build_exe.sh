#!/usr/bin/env bash
# Builds a single-file executable for the OS you run it on (Mac/Linux).
cd "$(dirname "$0")"
python3 -m pip install pyinstaller
python3 -m PyInstaller --noconfirm --onefile --name AirGuardians --add-data "static:static" --add-data "zones.json:." app.py
echo "Done: dist/AirGuardians"
