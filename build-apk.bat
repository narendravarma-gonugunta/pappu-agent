@echo off
REM ============================================================
REM  Pappu APK builder - Windows
REM  Builds the Android APK (Trusted Web Activity / Bubblewrap)
REM  for the multi-user Pappu web app, for sideloading to friends.
REM  NO Play Store, NO $25 fee.
REM
REM  HOW TO USE:
REM    1. Deploy the app on Render FIRST (see APK_BUILD.md Step 1)
REM       and copy your public URL below.
REM    2. Install the prerequisites (APK_BUILD.md Step 2):
REM       Node.js LTS, JDK 17, Android command-line tools.
REM    3. Fill in the PLACEHOLDER values below, save this file,
REM       then double-click it.
REM    4. The finished APK is app-release-signed.apk in this folder.
REM
REM  SECURITY - READ THIS:
REM    * The passwords are typed at prompts when this script runs - they
REM      are NOT stored in this file (the optional password lines below
REM      are commented out on purpose). If you uncomment them, NEVER
REM      share this file, NEVER commit it to GitHub, NEVER send it on
REM      WhatsApp/email.
REM    * The keystore file itself is your app's identity. Back it
REM      up somewhere safe (USB stick / password manager). If you
REM      lose it, friends must uninstall and reinstall to update.
REM ============================================================

REM ---------- FILL THESE IN (placeholders - no real values here) ----------
REM Your deployed Render URL, NO trailing slash. Example:
REM   https://pappu-agent.onrender.com
set "APP_URL=PLACEHOLDER_DEPLOYED_URL"

REM Fixed package name - do NOT change this after the first build.
set "PACKAGE_NAME=app.pappu.agent"

REM Folder this script builds in. Keep it - it holds twa-manifest.json,
REM the keystore and the finished APK.
set "BUILD_DIR=C:\pappu-apk"

REM Signing keystore. Created by this script on the first run if missing.
set "KEYSTORE_PATH=%BUILD_DIR%\pappu-release.keystore"
set "KEY_ALIAS=pappu"

REM Keystore passwords. The script asks you to type them when it creates
REM the key; Bubblewrap asks for them again at build time.
REM (Left blank on purpose - type them at the prompts, do not store them
REM  in this file if you would rather not.)
REM set "KEYSTORE_PASS=PLACEHOLDER_KEYSTORE_PASSWORD"
REM set "KEY_PASS=PLACEHOLDER_KEY_PASSWORD"
REM ---------- END OF THINGS TO FILL IN ----------

setlocal
title Pappu APK builder

echo.
echo  ===== Pappu APK builder =====
echo.

REM --- Sanity checks ---
where node >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Node.js not found. Install Node.js LTS first (APK_BUILD.md Step 2a).
  pause
  exit /b 1
)
where java >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Java not found. Install Temurin JDK 17 first (APK_BUILD.md Step 2b).
  pause
  exit /b 1
)
where bubblewrap >nul 2>&1
if errorlevel 1 (
  echo Bubblewrap not found - installing it now...
  call npm install -g @bubblewrap/cli
  where bubblewrap >nul 2>&1
  if errorlevel 1 (
    echo [ERROR] Bubblewrap install failed. Close this window, open a new
    echo Command Prompt and run:  npm install -g @bubblewrap/cli
    pause
    exit /b 1
  )
)

if "%APP_URL%"=="PLACEHOLDER_DEPLOYED_URL" (
  echo [ERROR] You have not set APP_URL yet.
  echo Open this file in Notepad, set APP_URL to your deployed Render URL
  echo (for example https://pappu-agent.onrender.com), save it and run again.
  echo Deploy first if you have no URL yet - see APK_BUILD.md Step 1.
  pause
  exit /b 1
)

if not exist "%BUILD_DIR%" mkdir "%BUILD_DIR%"
cd /d "%BUILD_DIR%"

REM --- Step 1: create the signing keystore if it does not exist ---
if not exist "%KEYSTORE_PATH%" (
  echo.
  echo  --- Creating signing keystore (ONE TIME ONLY) ---
  echo  keytool will ask for a keystore password and a key password.
  echo  WRITE BOTH DOWN somewhere safe, and back up this keystore file.
  echo.
  keytool -genkeypair -v -keystore "%KEYSTORE_PATH%" -alias %KEY_ALIAS% -keyalg RSA -keysize 2048 -validity 10000
  if errorlevel 1 (
    echo [ERROR] Keystore creation failed. Check that JDK 17 is installed.
    pause
    exit /b 1
  )
  echo.
  echo  Keystore created: %KEYSTORE_PATH%
  echo  BACK IT UP NOW - losing it means friends must reinstall to update.
) else (
  echo  Keystore found: %KEYSTORE_PATH%
)

REM --- Step 2: generate the TWA project if it does not exist ---
if not exist "twa-manifest.json" (
  echo.
  echo  --- Generating the TWA project from your live manifest ---
  echo  URL: %APP_URL%/manifest.json
  echo  When asked, use package name: %PACKAGE_NAME%
  echo.
  call bubblewrap init --manifest=%APP_URL%/manifest.json
  if errorlevel 1 (
    echo [ERROR] bubblewrap init failed.
    echo Check that %APP_URL%/manifest.json opens in a browser first.
    pause
    exit /b 1
  )
) else (
  echo  TWA project found (twa-manifest.json) - skipping init.
)

REM --- Step 3: build the signed APK ---
echo.
echo  --- Building the signed APK ---
echo  Bubblewrap will ask for your keystore path and passwords.
echo.
call bubblewrap build
if errorlevel 1 (
  echo [ERROR] Build failed. See APK_BUILD.md Troubleshooting.
  pause
  exit /b 1
)

echo.
echo  ===== DONE =====
echo  Your APK is in %BUILD_DIR% (look for app-release-signed.apk).
echo  Next: update assetlinks.json with the real SHA-256 fingerprint
echo  (APK_BUILD.md Step 7), then share the APK with friends (Step 8).
echo.
pause
endlocal
