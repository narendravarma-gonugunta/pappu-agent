@echo off
title Pappu Agent - Voice Mode
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First time setup - installing, konchem time paduthundi...
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install --upgrade pip
  .venv\Scripts\python.exe -m pip install -r requirements.txt
)
.venv\Scripts\python.exe cli.py --voice
pause
