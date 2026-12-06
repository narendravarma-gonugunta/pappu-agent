@echo off
title Pappu Agent - Setup
rem Always run from this file's own folder, even if launched as
rem administrator (which would otherwise start in C:\Windows\System32).
cd /d "%~dp0"
echo ================================
echo Pappu Agent - one-time setup
echo ================================
echo.
python --version >nul 2>&1
if errorlevel 1 (
  echo Python not found!
  echo Install Python 3.11+ from https://www.python.org/downloads/
  echo IMPORTANT: tick "Add Python to PATH" during install.
  echo Then run this file again.
  pause
  exit /b 1
)
echo Python found. Creating virtual environment...
python -m venv .venv
call .venv\Scripts\activate
echo Installing free libraries (a minute or two)...
python -m pip install --upgrade pip
pip install -r requirements.txt
echo.
echo Installing the browser for Pappu (Chromium, one-time download)...
python -m playwright install chromium
if errorlevel 1 (
  echo Browser install did not finish - run "python -m playwright install chromium" later.
  echo The agent still works without it; only the browser tool needs it.
)
echo.
echo (Microphone uses sounddevice now - no PyAudio needed.)
echo.
echo Setup done!
echo Now get your FREE Gemini key: https://aistudio.google.com
echo (Google AI Studio - free, no card. Click "Get API key".)
echo.
set /p GEMINI_API_KEY=Paste your free Gemini key here and press Enter:
setx GEMINI_API_KEY "%GEMINI_API_KEY%" >nul
set GEMINI_API_KEY=%GEMINI_API_KEY%
echo Key saved.
echo.
echo (Optional, for the FASTEST replies) Get a FREE Groq key:
echo https://console.groq.com - free, no card. API Keys - Create API Key.
echo Unte paste cheyyi, lekapothe just Enter kotti skip cheyyi.
echo.
set /p GROQ_API_KEY=Paste your free Groq key here (or press Enter to skip):
if not "%GROQ_API_KEY%"=="" (
  setx GROQ_API_KEY "%GROQ_API_KEY%" >nul
  set GROQ_API_KEY=%GROQ_API_KEY%
  echo Groq key saved - fast mode will use Groq.
) else (
  echo Skipped - fast mode will use Gemini.
)
echo.
echo Starting Pappu voice mode - just speak!
python cli.py --voice
pause
