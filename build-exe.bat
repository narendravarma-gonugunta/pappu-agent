@echo off
title Pappu App - Build .exe
rem Build the double-clickable Windows app (Pappu.exe) on this laptop.
rem PyInstaller can only build a Windows .exe on Windows, so this runs
rem here, not in the cloud. First build takes a few minutes.
cd /d "%~dp0"
rem The venv python is used directly (never the bare `pyinstaller`
rem command), so this works even if Scripts is not on PATH.
if not exist .venv\Scripts\python.exe (
  echo No virtual environment yet - creating it first...
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install --upgrade pip
  .venv\Scripts\python.exe -m pip install -r requirements.txt
)
echo Installing PyInstaller (free)...
.venv\Scripts\python.exe -m pip install "pyinstaller>=6.11"
echo.
echo Building Pappu.exe - please wait a few minutes...
.venv\Scripts\python.exe -m PyInstaller --onefile --name Pappu --icon pappu.ico ^
  --collect-all sounddevice ^
  --collect-all pyttsx3 ^
  --collect-all speech_recognition ^
  --collect-all edge_tts ^
  --hidden-import google.genai ^
  pappu_app.py
if errorlevel 1 (
  echo.
  echo Build FAILED - check the errors above and try again.
  pause
  exit /b 1
)
echo.
echo Copying profile and memory next to the app...
copy /Y profile.json dist\ >nul
copy /Y memory.json dist\ >nul
echo Creating a Desktop shortcut...
rem Desktop is sometimes under OneDrive on Windows 11 - try both.
powershell -NoProfile -Command "$d='%USERPROFILE%\Desktop'; if (-not (Test-Path $d)) { $d='%USERPROFILE%\OneDrive\Desktop' }; if (Test-Path $d) { $s=(New-Object -ComObject WScript.Shell).CreateShortcut(\"$d\Pappu.lnk\"); $s.TargetPath='%CD%\dist\Pappu.exe'; $s.WorkingDirectory='%CD%\dist'; $s.IconLocation='%CD%\dist\Pappu.exe,0'; $s.Description='Pappu - personal agent'; $s.Save(); Write-Host \"Shortcut created on Desktop.\" } else { Write-Host 'No Desktop folder found - right-click Pappu.exe, Send to, Desktop.' }"
echo.
echo Done! Pappu.exe is on your Desktop - double-click it to talk.
echo (It opens a window, like the voice mode does now - that window
echo  IS the app. No PowerShell or commands needed any more.)
pause
