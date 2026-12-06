@echo off
title Pappu Agent - Mobile access
rem Start the agent's web page so the Android phone can open it.
rem The laptop must stay on with Tailscale running.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First time setup - installing, konchem time paduthundi...
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install --upgrade pip
  .venv\Scripts\python.exe -m pip install -r requirements.txt
)
netstat -ano | findstr "LISTENING" | findstr ":8000" >nul
if %errorlevel% equ 0 (
  echo Server already running undi, port 8000 - kotta window avasaram ledu.
  echo Phone lo http://100.100.71.61:8000 open cheyyi.
  pause
  exit /b 0
)
echo.
echo Phone lo Chrome open chesi ee link kotti:
echo   http://100.100.71.61:8000
echo (Phone lo Tailscale ON undali. Tarvata Chrome menu -^> Add to
echo  Home screen chesthe app la icon vasthundi.)
echo.
echo Laptop lo: http://localhost:8000
echo.
echo NOTE: Ee window CLOSE cheyyaku - close chesthe phone connection pothundi.
echo Laptop sleep avvakunda chudu: Settings -^> System -^> Power -^> Sleep: Never (plugged in).
echo Aapali ante window ni X button tho close cheyyi (Ctrl+C kadu).
echo.
:run
.venv\Scripts\python.exe web.py
echo.
echo Server aagipoyindi - 3 seconds lo malli start avuthundi.
timeout /t 3 /nobreak >nul
goto run
