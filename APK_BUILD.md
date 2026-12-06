# Pappu — Android APK build (sideloading for friends, NO Play Store)

**Read this first — the honest blocker:** an APK cannot be built until the
multi-user web app is deployed on a **public HTTPS URL**. Bubblewrap reads
your live site's manifest (`<your URL>/manifest.json`) to build the APK.
There is no deployed URL yet — the Render deploy is your step (GitHub +
Render account, see Step 1). Until that URL exists, everything below is
preparation. Do not skip Step 1.

**What the APK is:** a Trusted Web Activity (TWA) shell, built with Google's
free Bubblewrap tool. It is a thin wrapper around the hosted web app — it is
**NOT a standalone/offline app**. When a friend opens it, it loads Pappu from
your Render server. So two things must always be true:

1. Your Render server must be up (free tier sleeps after 15 min idle and
   takes ~1 min to wake — the first open is slow, then it is normal).
2. The phone must be online.

Friends sign up inside the app with their own account and paste their own
free Gemini / Groq keys in Settings. Your keys and your data are never
shared with them.

**Cost:** ₹0 / £0. No Play Store, no $25 developer fee, no card anywhere.
Bubblewrap, JDK 17, Android command-line tools and Render free tier are all
free.

**Package name (fixed choice — do not change it later):** `app.pappu.agent`
Changing the package name after friends install the APK means they must
uninstall and reinstall, and updates will not work. Pick it once, keep it.

---

## Step 0 — What you need

- Your Windows laptop (this build runs on Windows, not in the Muse VM).
- The multi-user code in this folder (`~/workspace/pappu-multiuser/`).
- A free GitHub account and a free Render account (for Step 1).
- About 30–60 minutes the first time, mostly downloads.

## Step 1 — Deploy the app on Render first (do this before anything else)

Follow the **"Host it free on Render"** section in [README.md](README.md)
(Step 1: put the code on GitHub → Step 2: create the free Render web
service → Step 3: set `PAPPU_SECRET_KEY` → Step 4: open your URL).

When it works you will have a public URL like:

```
https://pappu-agent.onrender.com
```

Write your real URL down — every step below needs it. Check these two
addresses open in a browser before continuing:

- `https://<your-service>.onrender.com/` — the app loads.
- `https://<your-service>.onrender.com/manifest.json` — shows
  `{"name": "Pappu", "short_name": "Pappu", ...}`.

If the manifest does not load, stop — the APK build cannot work until it
does.

## Step 2 — Install the prerequisites on your Windows laptop

Install in this order:

### 2a. Node.js LTS

1. Go to https://nodejs.org and download the **LTS** version for Windows.
2. Run the installer, accept the defaults (make sure "Add to PATH" stays
   ticked).
3. Open a **new** Command Prompt and check:
   ```
   node --version
   npm --version
   ```
   You should see something like `v22.x.x` and `10.x.x` (any recent LTS
   is fine).

### 2b. JDK 17 (Java)

Bubblewrap needs Java 17. The free Eclipse Temurin build is the easiest:

1. Go to https://adoptium.net/temurin/releases/ — pick **JDK 17 (LTS)**,
   Windows x64, **.msi** installer.
2. Run the installer. On the "Custom Setup" screen, tick
   **"Set JAVA_HOME variable"** (and "Add to PATH" if offered).
3. Open a **new** Command Prompt and check:
   ```
   java -version
   ```
   You should see `openjdk version "17...`.

### 2c. Android command-line tools (no full Android Studio needed)

Bubblewrap needs the Android SDK build tools. The small command-line
package is enough — you do **not** need to install Android Studio.

1. Go to https://developer.android.com/studio#command-line-tools-only
   and download **"commandlinetools-win-…_latest.zip"**.
2. Create the folder `C:\Android\cmdline-tools` and unzip the download
   **inside it so the path is exactly**
   `C:\Android\cmdline-tools\latest\bin\sdkmanager.bat`
   (the zip contains a `cmdline-tools` folder — move its contents into a
   folder you rename to `latest`).
3. Set the environment variable (search Windows for "Edit the system
   environment variables" → Environment Variables → New under
   **System variables**):
   - Variable name: `ANDROID_HOME`
   - Variable value: `C:\Android`
4. Install the SDK packages (new Command Prompt):
   ```
   C:\Android\cmdline-tools\latest\bin\sdkmanager.bat "platform-tools" "platforms;android-34" "build-tools;34.0.0"
   ```
   Press `y` when it asks to accept licences. This downloads ~200 MB.
5. Check it worked:
   ```
   C:\Android\cmdline-tools\latest\bin\sdkmanager.bat --list_installed
   ```

## Step 3 — Install Bubblewrap

In a Command Prompt:

```
npm install -g @bubblewrap/cli
```

Check it:

```
bubblewrap --version
```

Note: the first time you run any `bubblewrap` command it opens a short
setup wizard asking about the JDK and the Android SDK — answer the
prompts (say Yes to let it install them, or point it at the ones from
Step 2), and then it prints the version number (e.g. `1.28.1`). If the
command is not found at all, close and reopen the Command Prompt (PATH
refresh) and try again.

## Step 4 — Generate the project

Pick a working folder, e.g. `C:\pappu-apk`, and run:

```
mkdir C:\pappu-apk
cd C:\pappu-apk
bubblewrap init --manifest=https://<your-service>.onrender.com/manifest.json
```

Bubblewrap asks a few questions — answer them like this:

| Question | Answer |
|---|---|
| Domain | your Render host, e.g. `pappu-agent.onrender.com` |
| Package name | `app.pappu.agent` (the fixed choice — see top of this doc) |
| App name | `Pappu` |
| Shortcuts / other prompts | accept the defaults unless you have a reason not to |

This creates a `twa-manifest.json` in `C:\pappu-apk`. **Keep this folder.**
It is the source of every future build — if you lose it, you must re-run
`init` and re-create the keystore, and friends would have to reinstall.

## Step 5 — Create the signing keystore (do this ONCE, guard it like a password)

The APK must be signed or Android will refuse to install it. Create the
key with Java's `keytool` (it came with the JDK):

```
keytool -genkeypair -v -keystore C:\pappu-apk\pappu-release.keystore -alias pappu -keyalg RSA -keysize 2048 -validity 10000
```

It asks for a **keystore password** and a **key password** and some
name/address details (the details can be anything — they are only shown
inside the signature, not to users). Write both passwords down somewhere
safe (a password manager, or on paper kept at home).

> ⚠️ **KEEP THE KEYSTORE SAFE — THIS IS THE IMPORTANT PART**
>
> - The file `pappu-release.keystore` **is your app's identity**. Only an
>   APK signed with this exact keystore can update the app on friends'
>   phones. **If you lose it, you can never update the installed app —
>   everyone must uninstall and reinstall a fresh one.**
> - **NEVER** commit the keystore to GitHub, **NEVER** upload it to
>   Drive/WhatsApp/email, and **NEVER** paste its passwords in any chat.
>   Keep one copy on your laptop and one backup on a USB stick or in a
>   password manager's secure file storage.
> - The keystore is **not** covered by this folder's `.gitignore`, so
>   never put it inside the project/repo folder. Keep it outside any
>   repo, e.g. `C:\pappu-apk\` as above, and never push it anywhere.

## Step 6 — Build the signed APK

From inside `C:\pappu-apk`:

```
bubblewrap build
```

Bubblewrap will ask for the keystore path and passwords (the ones from
Step 5). The build downloads the Android wrapper, signs the APK, and
prints the output path, normally:

```
C:\pappu-apk\app-release-signed.apk
```

That file is the APK you share. The first build takes a few minutes
(downloads); later builds are faster.

**Shortcut:** `build-apk.bat` in this folder does Steps 4–6 in one run.
Open it in Notepad first, fill in the `PLACEHOLDER` values at the top
(your deployed URL — the package name and keystore path are already
filled in), save it, then double-click it. Passwords are typed at the
prompts when it runs, not stored in the file — keep the filled-in `.bat`
private anyway, since it names your keystore location.

## Step 7 — Fix assetlinks.json so the app opens fullscreen (after the FIRST build)

A TWA opens fullscreen with no browser address bar only if your server
proves it owns the app. That proof is
[assetlinks.json](assetlinks.json), served at
`https://<your-service>.onrender.com/.well-known/assetlinks.json`. Right
now it contains placeholders — you must replace them with the **real
SHA-256 fingerprint of the signing key you just created**.

1. Get the fingerprint from your keystore:
   ```
   keytool -list -v -keystore C:\pappu-apk\pappu-release.keystore -alias pappu
   ```
   Copy the line starting `SHA256:` (a long string of hex pairs like
   `AA:BB:CC:...`).
2. Edit `assetlinks.json` in this folder: replace
   `PLACEHOLDER_PACKAGE_NAME` with `app.pappu.agent` and
   `PLACEHOLDER_SHA256_CERT_FINGERPRINT` with that SHA-256 value
   (keep the colons exactly as keytool printed them).
3. Commit and push the updated `assetlinks.json`, then redeploy on
   Render (or wait for Render's auto-deploy).
4. Open `https://<your-service>.onrender.com/.well-known/assetlinks.json`
   in a browser and confirm your real fingerprint is there.
5. **No rebuild needed for this step.** The APK itself does not contain
   the fingerprint — Android checks `assetlinks.json` on the server at
   install time, so an already-built APK starts opening fullscreen once
   the server serves the correct file.

Until this step is done, the app still works — it just opens inside a
Chrome tab with the address bar visible instead of fullscreen. So do
Step 7 soon after the first build, but it is not a blocker for sharing
the first APK.

## Step 8 — Share the APK with friends

Send `app-release-signed.apk` to a friend (WhatsApp, Telegram, Drive link,
USB — any way they can open the file on their phone).

On their phone:

1. Open the APK file. Android will say the app is from an unknown source
   and block it.
2. Tap **Settings** on that prompt (or go to Settings → Apps → Special
   app access → **Install unknown apps**) and allow installs from the app
   they opened the file with (Chrome, Files, WhatsApp, etc.).
3. Go back and open the APK again → tap **Install**.
4. Open **Pappu**. It loads your hosted web app. They tap **Sign up**,
   create their own account, and paste their own free Gemini / Groq key
   in Settings (free from Google AI Studio / Groq — no card). Then it is
   their own agent, with their own chats and data.

**What to tell friends:** it needs internet every time it opens (it loads
from the server), and the first open after a quiet period can take ~1
minute while Render wakes up. Voice mode does not work on the hosted
copy — chat is text only, and the phone browser can read replies aloud.

## Updating the app later

- **Web app changes (features, fixes):** just redeploy on Render. The APK
  loads the site live, so friends get the update with no reinstall.
- **APK changes (icon, name, package):** re-run `bubblewrap build` in
  `C:\pappu-apk` with the **same keystore** and share the new APK.
  Friends install over the old one — their accounts and data live on the
  server, not in the APK, so nothing is lost.
- **Lost keystore:** there is no recovery. A new keystore means a new app
  identity — friends must uninstall the old app and install the new one.

## Troubleshooting

| Problem | Fix |
|---|---|
| `bubblewrap` is not recognised | Close and reopen Command Prompt; check `npm install -g @bubblewrap/cli` finished without errors |
| `java` is not recognised | Reinstall Temurin JDK 17 with "Set JAVA_HOME variable" ticked; reopen Command Prompt |
| `sdkmanager` not found / wrong path | The folder must be exactly `C:\Android\cmdline-tools\latest\bin\sdkmanager.bat` |
| `bubblewrap init` fails to fetch the manifest | Your Render URL must be live and `/manifest.json` must load in a browser first |
| Build fails on licences | Run `sdkmanager.bat --licenses` and accept them all with `y` |
| APK installs but shows a browser address bar | `assetlinks.json` still has placeholders — do Step 7 and check the live URL serves the real fingerprint |
| APK opens but the app never loads / stays blank | Server is asleep (wait ~1 min) or the phone is offline; check the Render URL in the phone browser |

## Files in this folder

| File | What it is |
|---|---|
| `APK_BUILD.md` | This document — the full steps |
| `build-apk.bat` | Windows script that runs Steps 4–6 (fill in the placeholders first) |
| `assetlinks.json` | Digital Asset Links template (placeholders until Step 7) |
| `render.yaml` | Render free-tier service definition (used in Step 1) |

## Toolchain status in the Muse VM (6 Dec 2026, for reference)

Verified in this VM while preparing this doc — the real build still runs on
the owner's Windows laptop, not here:

- Node v24.22.1 + npm 10.9.4 — present.
- `@bubblewrap/cli` **1.28.1** — installed globally via npm (`npm install -g
  @bubblewrap/cli`, 303 packages, exit 0). Version confirmed with
  `npm list -g @bubblewrap/cli`.
- JDK 17 — **not installed by default, but obtained**: Temurin 17.0.21.1
  downloaded from Adoptium and verified working (`java -version`,
  `keytool` present). It lives in `/tmp` in this VM (ephemeral — it will
  not survive a VM restart; on the laptop, install Temurin properly per
  Step 2b instead).
- Android SDK — **not installed** in this VM. Bubblewrap's own SDK
  installer stalled at the terms-and-conditions prompt in this
  non-interactive environment, so it was not completed here. On the
  laptop, either let Bubblewrap install it (answer the prompts) or
  install the command-line tools per Step 2c.
- `bubblewrap --version` quirk: on first run it does **not** just print a
  version — it opens a setup wizard asking about the JDK and the Android
  SDK. Answer the prompts (or pre-fill `~/.bubblewrap/config.json` with
  `jdkPath` / `androidSdkPath`) and the version prints afterwards. Do not
  be surprised by this on the laptop.
- A real APK build was **not attempted and cannot succeed here** — there
  is no deployed public URL yet, and the build is meant to run on the
  owner's Windows laptop after the Render deploy.
