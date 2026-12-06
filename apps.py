"""App builder (multi-user, v30): interactive web apps + APK prep.

- build_app: from a plain-language description, a complete
  interactive WEB APP (HTML/CSS/JS frontend + a small Python backend
  when the app needs to save data, accounts, or API calls), saved
  under the CALLING user's own data dir:
  data/users/<user_id>/apps/<name>/. Never another user's dir.
  The backend is Python's STANDARD LIBRARY http.server (no new
  dependency — Flask is not installed here and not in
  requirements.txt; the agent's own web server is stdlib too). It
  serves the frontend and a tiny /api/items JSON store backed by
  data.json, so save/load works. With an LLM callable the app is
  drafted by the model; without one (or on failure) a built-in
  notes/todo template is used, so the result is always a working app.
- prepare_apk: when the app is deployed on a public HTTPS URL, the
  TWA / Bubblewrap APK packaging prep (package name, assetlinks.json,
  twa-manifest.json, icon, exact steps) following APK_BUILD.md. The
  actual APK build needs the Android SDK on the user's laptop and the
  deployed URL — the agent prepares everything and gives the steps.
- deploy_app: like deploy_site but for apps — prepares the deploy
  config + steps, and only pushes to a repo on the user's go-ahead
  for that exact app.

HONEST LIMITS: the agent builds WEB apps and wraps them as APKs. It
does NOT compile native Android (Kotlin/Java) or iOS (Swift) apps —
it can write that code but cannot compile it on the user's laptop
without Android Studio / Xcode, and iOS apps need a Mac. The
practical route for apps is web app -> TWA APK (same as the Pappu
APK plan). The app is always shown to the user (preview / file
list) before any deploy, and deploy/publish happens only on their
go-ahead for that exact app.
"""

import json
import re
import shutil
import struct
import subprocess
import zlib
from pathlib import Path

from tools import app_dir
from website import _safe_name, _title_from, _user_root

_APPS_DIR = "apps"


# ------------------------------------------------------------- PNG helper
def _solid_png(size=512, rgb=(2, 132, 199)) -> bytes:
    """A minimal valid PNG (solid colour) from the stdlib only — a
    placeholder app icon. Replace with a real 512x512 PNG for a
    store-quality icon (see APK_STEPS.md)."""
    def chunk(typ, data):
        out = struct.pack(">I", len(data)) + typ + data
        return out + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
    row = bytes(rgb) * size
    raw = b"".join(b"\x00" + row for _ in range(size))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


# --------------------------------------------------------- template app
def _template_app(title: str, description: str) -> dict:
    """Complete working notes/todo app (template, no LLM needed).
    Frontend talks to the backend's /api/items store, so items are
    saved on disk (data.json) and survive a restart."""
    desc = (description or "").strip() or title
    index = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{desc[:150]}">
<link rel="stylesheet" href="styles.css">
</head>
<body>
<header><h1>{title}</h1><p>{desc}</p></header>
<main>
  <form id="addForm">
    <input type="text" id="itemTitle" placeholder="Title" required>
    <input type="text" id="itemText" placeholder="Details (optional)">
    <button type="submit">Add</button>
  </form>
  <p id="status" class="note"></p>
  <ul id="items"></ul>
</main>
<script src="app.js"></script>
</body>
</html>
"""
    css = """* { box-sizing: border-box; }
body { margin: 0; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; color: #1f2937; background: #f8fafc; line-height: 1.6; }
header { background: #0f172a; color: #f8fafc; padding: 2rem 1rem; text-align: center; }
header h1 { margin: 0 0 .4rem; }
header p { margin: 0; color: #cbd5e1; }
main { max-width: 640px; margin: 0 auto; padding: 1rem; }
form { display: flex; gap: .5rem; flex-wrap: wrap; }
input { flex: 1 1 160px; padding: .6rem; border: 1px solid #cbd5e1; border-radius: 8px; font: inherit; }
button { background: #0284c7; color: #fff; border: 0; border-radius: 8px; padding: .6rem 1.2rem; font: inherit; cursor: pointer; }
button:hover { background: #0369a1; }
.note { color: #059669; }
ul { list-style: none; padding: 0; }
li { background: #fff; border-radius: 10px; padding: .8rem 1rem; margin: .5rem 0; box-shadow: 0 1px 4px rgba(0,0,0,.08); display: flex; gap: .6rem; align-items: center; }
li.done span.t { text-decoration: line-through; color: #94a3b8; }
li span.t { flex: 1; }
li small { color: #64748b; display: block; }
li button { background: #e2e8f0; color: #334155; padding: .35rem .7rem; }
@media (max-width: 600px) { header h1 { font-size: 1.4rem; } }
"""
    js = """// Talks to the backend (/api/items) — items are saved on disk.
async function loadItems(){
  var r = await fetch('/api/items');
  var items = await r.json();
  var ul = document.getElementById('items');
  ul.innerHTML = '';
  items.forEach(function(it){
    var li = document.createElement('li');
    if(it.done) li.className = 'done';
    var sp = document.createElement('span');
    sp.className = 't';
    sp.textContent = it.title;
    if(it.text){ var sm = document.createElement('small'); sm.textContent = it.text; sp.appendChild(sm); }
    var doneBtn = document.createElement('button');
    doneBtn.textContent = it.done ? 'Undo' : 'Done';
    doneBtn.onclick = async function(){ await fetch('/api/items/' + it.id + '/toggle', {method: 'POST'}); loadItems(); };
    var delBtn = document.createElement('button');
    delBtn.textContent = 'Delete';
    delBtn.onclick = async function(){ await fetch('/api/items/' + it.id, {method: 'DELETE'}); loadItems(); };
    li.appendChild(sp); li.appendChild(doneBtn); li.appendChild(delBtn);
    ul.appendChild(li);
  });
}
document.getElementById('addForm').addEventListener('submit', async function(e){
  e.preventDefault();
  var title = document.getElementById('itemTitle').value.trim();
  var text = document.getElementById('itemText').value.trim();
  if(!title) return;
  var r = await fetch('/api/items', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({title: title, text: text})});
  if(r.ok){ document.getElementById('status').textContent = 'Saved.'; e.target.reset(); loadItems(); }
  else document.getElementById('status').textContent = 'Could not save — try again.';
});
loadItems();
"""
    backend = '''"""Backend for this app — Python standard library only.

Serves the frontend files and a tiny JSON store:
  GET    /api/items            -> [{"id","title","text","done"}, ...]
  POST   /api/items            -> {"title","text"} creates an item
  POST   /api/items/<id>/toggle -> flips done
  DELETE /api/items/<id>       -> deletes an item
Items are saved in data.json next to this file, so they survive a
restart. Run: python app.py  (PORT env var, default 8001).
No dependencies — stdlib only, same as Pappu's own web server.
"""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
DATA_FILE = HERE / "data.json"


def _load():
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save(items):
    DATA_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2),
                         encoding="utf-8")


class H(BaseHTTPRequestHandler):
    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _static(self, name):
        path = HERE / name
        if not path.is_file():
            return self._json({"error": "not found"}, 404)
        data = path.read_bytes()
        ctype = ("text/html" if name.endswith(".html")
                 else "text/css" if name.endswith(".css")
                 else "text/javascript" if name.endswith(".js")
                 else "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/api/items":
            return self._json(_load())
        if p in ("/", "/index.html"):
            return self._static("index.html")
        return self._static(p.lstrip("/"))

    def do_POST(self):
        p = urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._json({"error": "bad JSON"}, 400)
        if p == "/api/items":
            title = str(body.get("title") or "").strip()[:200]
            if not title:
                return self._json({"error": "title needed"}, 400)
            items = _load()
            item = {"id": (max([i["id"] for i in items], default=0) + 1),
                    "title": title,
                    "text": str(body.get("text") or "")[:1000],
                    "done": False}
            items.append(item)
            _save(items)
            return self._json(item, 201)
        m = re_match_toggle(p)
        if m:
            items = _load()
            for it in items:
                if it["id"] == int(m):
                    it["done"] = not it.get("done")
                    _save(items)
                    return self._json(it)
            return self._json({"error": "not found"}, 404)
        return self._json({"error": "not found"}, 404)

    def do_DELETE(self):
        p = urlparse(self.path).path
        parts = [s for s in p.split("/") if s]
        if len(parts) == 2 and parts[0] == "api" and parts[1] == "items":
            return self._json({"error": "id needed"}, 400)
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "items":
            try:
                item_id = int(parts[2])
            except ValueError:
                return self._json({"error": "bad id"}, 400)
            items = [i for i in _load() if i["id"] != item_id]
            _save(items)
            return self._json({"ok": True})
        return self._json({"error": "not found"}, 404)

    def log_message(self, *args):
        pass


def re_match_toggle(path):
    import re
    m = re.match(r"^/api/items/(\\d+)/toggle$", path)
    return m.group(1) if m else None


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8001"))
    print(f"App running: http://localhost:{port}")
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
'''
    readme = f"""# {title}

{desc}

## Run it
```
python app.py
```
Then open http://localhost:8001 (or set PORT first: `PORT=8002 python app.py`).
No dependencies — Python standard library only.

## How saving works
The frontend talks to the backend's `/api/items` store; items are
saved in `data.json` next to app.py, so they survive a restart.

## Deploy it
See DEPLOY_STEPS.md (written by deploy_app). Deploy only on your
go-ahead for this exact app. Once it is on a public HTTPS URL, the
APK packaging files in apk/ (twa-manifest.json, assetlinks.json,
icon.png) wrap it as an Android app — see apk/APK_STEPS.md and the
project's APK_BUILD.md.
"""
    return {
        "index.html": index,
        "styles.css": css,
        "app.js": js,
        "app.py": backend,
        "requirements.txt": (
            "# No dependencies — Python standard library only.\n"
            "# (Flask is NOT needed: the backend is http.server.)\n"),
        "README.md": readme,
        "start.bat": "@echo off\r\npython app.py\r\npause\r\n",
        "start.sh": "#!/bin/sh\npython3 app.py\n",
    }


def _llm_app_files(description: str, llm_text) -> dict | None:
    """Ask the model for the app files as JSON. Returns None on any
    failure or when the result is not a runnable app (caller falls
    back to the template)."""
    prompt = (
        "Build a complete small interactive web app from this "
        f"description:\n{description}\n\n"
        "Reply with ONLY a JSON object (no markdown, no explanation) "
        "with exactly these keys, each a complete file as a string: "
        '"index.html" (full mobile-friendly page, links styles.css '
        'and app.js), "styles.css", "app.js" (frontend that talks to '
        'the backend below), "app.py" (a Python standard-library '
        "http.server backend — NO Flask, NO new dependencies — "
        "serving the frontend files and a JSON store at /api/items "
        "with GET list, POST create, POST /api/items/<id>/toggle and "
        "DELETE /api/items/<id>, saved in data.json, PORT env var, "
        "default 8001). Keep every file short and complete — no "
        "placeholders, no lorem ipsum.")
    try:
        raw = llm_text(prompt)
    except Exception:
        return None
    if not raw:
        return None
    text = re.sub(r"^```(?:json)?\s*", "", raw.strip())
    text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    files = {}
    for key in ("index.html", "styles.css", "app.js", "app.py"):
        val = data.get(key)
        if not isinstance(val, str) or not val.strip():
            return None
        files[key] = val
    # The backend must be a runnable stdlib server, not a framework
    # the laptop does not have — otherwise fall back to the template.
    backend = files["app.py"]
    if "http.server" not in backend and "ThreadingHTTPServer" not in backend:
        return None
    if "app.js" not in files["index.html"]:
        return None
    files["requirements.txt"] = (
        "# No dependencies — Python standard library only.\n")
    files["start.bat"] = "@echo off\r\npython app.py\r\npause\r\n"
    files["start.sh"] = "#!/bin/sh\npython3 app.py\n"
    return files


# -------------------------------------------------------------- build app
def build_app(description: str, name: str, ctx=None, llm_text=None,
              deployed_url: str = "") -> dict:
    """Build a complete interactive web app from a plain-language
    description, saved under the CALLING user's own apps dir:
    data/users/<user_id>/apps/<name>/. Returns a summary with the
    file list, sizes and a preview of index.html — show this to the
    user BEFORE deploying anything.

    deployed_url: when the app is already on a public HTTPS URL, the
    APK packaging files (apk/) are prepared too. Otherwise they are
    prepared later by prepare_apk() once there is a URL.
    """
    if not (description or "").strip():
        return {"ok": False, "error": "Describe the app first — what "
                "should it do, and who is it for?"}
    slug = _safe_name(name or _title_from(description))
    app_dir = _user_root(ctx) / _APPS_DIR / slug
    title = _title_from(description)
    files = None
    source = "template"
    if llm_text is not None:
        files = _llm_app_files(description, llm_text)
        if files:
            source = "ai"
    if files is None:
        files = _template_app(title, description)
    app_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for fname, content in files.items():
        path = app_dir / fname
        path.write_text(content, encoding="utf-8")
        written.append({"file": fname, "bytes": len(content.encode("utf-8"))})
    apk = None
    url = (deployed_url or "").strip()
    if url:
        apk = prepare_apk(slug, url, ctx)
    # Activity log (counts only — the description is never recorded).
    if ctx is not None:
        try:
            from activity import record_event
            record_event(ctx.user_id, "websites", ok=True)
        except Exception:
            pass
    return {
        "ok": True,
        "name": slug,
        "title": title,
        "source": source,
        "dir": str(app_dir),
        "files": written,
        "preview": files["index.html"][:600],
        "apk": apk,
        "run": "python app.py (PORT env var, default 8001)",
        "next": ("Show this file list + preview to the user. Deploy "
                 "or publish only when they say so for this exact app "
                 f"— deploy_app(name, go_ahead=True) after their "
                 "go-ahead. APK packaging needs a public HTTPS URL."),
    }


def list_apps(ctx=None) -> dict:
    """Apps this user has built (names + files). Never another
    user's apps."""
    root = _user_root(ctx) / _APPS_DIR
    apps = []
    if root.is_dir():
        for d in sorted(root.iterdir()):
            if d.is_dir():
                apps.append({
                    "name": d.name,
                    "files": sorted(p.name for p in d.iterdir()
                                    if p.is_file()),
                })
    return {"ok": True, "apps": apps}


# ------------------------------------------------------------ APK prep
def _package_name(slug: str) -> str:
    """Android package name for the app: com.pappu.apps.<slug>.
    Slug is already [a-z0-9_-]; underscores are not allowed in a
    package segment, so they become nothing (kept simple + valid)."""
    safe = re.sub(r"[^a-z0-9]+", "", slug.lower())
    if not safe:
        safe = "app"
    if safe[0].isdigit():
        safe = "app" + safe
    return f"com.pappu.apps.{safe}"


def prepare_apk(name: str, url: str, ctx=None) -> dict:
    """Prepare TWA / Bubblewrap APK packaging for an app that is
    deployed on a public HTTPS URL. Writes apk/assetlinks.json,
    apk/twa-manifest.json, apk/icon.png and apk/APK_STEPS.md into the
    app's own folder. NOTHING is built or published here — the actual
    APK build needs the Android SDK on the user's laptop (see
    APK_BUILD.md in the project root). The SHA-256 fingerprint is a
    placeholder until the first build signs the app."""
    slug = _safe_name(name)
    app_dir = _user_root(ctx) / _APPS_DIR / slug
    if not app_dir.is_dir() or not (app_dir / "index.html").exists():
        return {"ok": False, "error": (
            f"No app called '{slug}' yet — build it first with "
            "build_app, then prepare its APK.")}
    url = (url or "").strip().rstrip("/")
    if not url.startswith("https://"):
        return {"ok": False, "error": (
            "APK packaging needs the app's public HTTPS URL (a TWA "
            "only wraps an https site). Deploy the app first, then "
            "prepare the APK with that URL.")}
    host = url.split("://", 1)[1].split("/")[0]
    package = _package_name(slug)
    apk_dir = app_dir / "apk"
    apk_dir.mkdir(parents=True, exist_ok=True)
    assetlinks = [{
        "relation": ["delegate_permission/common.handle_all_urls"],
        "target": {
            "namespace": "android_app",
            "package_name": package,
            "sha256_cert_fingerprints": [
                "REPLACE_WITH_SHA256_FINGERPRINT_AFTER_FIRST_BUILD"],
        },
    }]
    (apk_dir / "assetlinks.json").write_text(
        json.dumps(assetlinks, indent=2), encoding="utf-8")
    manifest = {
        "packageId": package,
        "host": host,
        "name": slug,
        "launcherName": slug,
        "display": "standalone",
        "themeColor": "#0f172a",
        "backgroundColor": "#f8fafc",
        "startUrl": url + "/",
        "iconUrl": url + "/apk/icon.png",
        "maskableIconUrl": url + "/apk/icon.png",
        "splashScreenFadeOutDuration": 300,
        "enableNotifications": False,
        "shortcuts": [],
    }
    (apk_dir / "twa-manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8")
    (apk_dir / "icon.png").write_bytes(_solid_png())
    steps = f"""# APK for "{slug}" — TWA packaging (Bubblewrap)

The app is deployed at {url} and wrapped as an Android app with a
Trusted Web Activity — the same approach as the Pappu APK
(APK_BUILD.md in the project root).

## Files prepared here
- `twa-manifest.json` — package `{package}`, host `{host}`.
- `assetlinks.json` — Digital Asset Links. Upload this file to
  {url}/.well-known/assetlinks.json AFTER the first build, with the
  real SHA-256 fingerprint (below) replacing the placeholder.
- `icon.png` — placeholder 512x512 icon. Replace with a real icon
  (512x512 PNG) for a store-quality look.

## Build it (on the laptop — needs the Android SDK)
1. `npm i -g @bubblewrap/cli` (needs Node.js) and `bubblewrap init --manifest=https://{host}/apk/twa-manifest.json`
   — or copy twa-manifest.json and run `bubblewrap build` in this folder.
2. The first build creates a keystore — KEEP IT SAFE, losing it means
   updates can never be signed again.
3. Get the SHA-256 fingerprint: `keytool -list -v -keystore <keystore> -alias <alias> | grep SHA256`
   Put it in assetlinks.json and upload that file to
   {url}/.well-known/assetlinks.json — then the app opens fullscreen
   with no browser bar.
4. Install the APK on the phone (sideload) or share the file directly.

## Honest limits
- This wraps the WEB app — it is not a native Android app. The phone
  needs internet and the deployed site must stay up.
- Native Android (Kotlin/Java) and iOS (Swift) cannot be compiled by
  this agent: Android needs Android Studio, iOS needs a Mac + Xcode.
"""
    (apk_dir / "APK_STEPS.md").write_text(steps, encoding="utf-8")
    return {"ok": True, "name": slug, "package": package, "host": host,
            "url": url, "dir": str(apk_dir),
            "files": ["assetlinks.json", "twa-manifest.json", "icon.png",
                      "APK_STEPS.md"],
            "note": ("Prepared only — nothing built or published. "
                     "Follow apk/APK_STEPS.md on a laptop with the "
                     "Android SDK.")}


# ------------------------------------------------------------ deploy app
_DEPLOY_APP_STEPS = """# Deploy "{name}" — free, exact steps

The app files are in this folder already (app.py backend + frontend).
Nothing has been pushed or deployed yet — follow these steps, or ask
Pappu to deploy it when you say so for this exact app.

## Option A — Render (free web service, public link)
1. Put this folder in a GitHub repo (free account at github.com):
   `git init`, `git add .`, `git commit -m "Add {name}"`,
   create the repo on GitHub, then
   `git remote add origin https://github.com/<you>/{name}.git`
   and `git push -u origin main`.
2. At dashboard.render.com: New → Web Service → pick the repo.
   Environment: Python. Build command: (leave empty — stdlib only).
   Start command: `python app.py`. Render sets PORT for you.
3. Deploy. Your app gets a public https://{name}.onrender.com link.
   Free tier: the service sleeps after inactivity and wakes in ~1 minute.

## Option B — run it on the laptop
`python app.py` then open http://localhost:8001 (or set PORT first).
On the same Wi-Fi / Tailscale network the phone can open it at the
laptop's address. This is the fastest way to try it.

## APK
Once the app is on a public HTTPS URL, prepare the APK packaging
(`prepare_apk`) and follow apk/APK_STEPS.md — same TWA approach as
the Pappu APK. Deploy/publish only on your go-ahead for this app.
"""


def deploy_app(name: str, ctx=None, go_ahead: bool = False,
               repo: str = "") -> dict:
    """Prepare (or, with an explicit go-ahead, push) a web app.

    WITHOUT go_ahead: writes render.yaml + DEPLOY_STEPS.md into the
    app dir and returns the steps. NOTHING is pushed or deployed.
    WITH go_ahead=True AND a repo URL the user named for this exact
    app: also tries `git init` + add + commit + push to that repo
    (only when git is available). A failed push returns a plain
    error with the manual steps — it never pretends it deployed.
    """
    slug = _safe_name(name)
    app_dir = _user_root(ctx) / _APPS_DIR / slug
    if not app_dir.is_dir() or not (app_dir / "app.py").exists():
        return {"ok": False, "error": (
            f"No app called '{slug}' yet — build it first with "
            "build_app, then deploy it.")}
    render_yaml = (
        "services:\n"
        "  - type: web\n"
        f"    name: {slug}\n"
        "    env: python\n"
        "    buildCommand: ''\n"
        "    startCommand: python app.py\n"
    )
    (app_dir / "render.yaml").write_text(render_yaml, encoding="utf-8")
    steps = _DEPLOY_APP_STEPS.format(name=slug)
    (app_dir / "DEPLOY_STEPS.md").write_text(steps, encoding="utf-8")
    result = {
        "ok": True,
        "name": slug,
        "dir": str(app_dir),
        "prepared": ["render.yaml", "DEPLOY_STEPS.md"],
        "deployed": False,
        "steps": steps,
    }
    if not go_ahead:
        result["note"] = (
            "Prepared only — nothing pushed or deployed. Show the "
            "app to the user first; deploy only when they say so "
            f"for this exact app ('deploy {slug}').")
        return result
    repo = (repo or "").strip()
    if not repo:
        result["note"] = (
            "Prepared, but no repo was named — tell Pappu which "
            "GitHub repo to push this app to (e.g. "
            f"'deploy {slug} to https://github.com/you/{slug}.git').")
        return result
    if not re.match(r"^https://github\.com/[\w.-]+/[\w.-]+(\.git)?$",
                    repo):
        return {"ok": False, "error": (
            "That does not look like a GitHub repo URL — use "
            "https://github.com/<you>/<repo>.git. Nothing was pushed.")}
    if shutil.which("git") is None:
        return {"ok": False, "error": (
            "git is not installed here, so the push could not run. "
            "The config + steps are ready in the app folder — "
            "follow DEPLOY_STEPS.md, or run this on a laptop with git.")}
    try:
        def _run(*argv):
            return subprocess.run(
                list(argv), cwd=str(app_dir), capture_output=True,
                text=True, timeout=120)
        if not (app_dir / ".git").exists():
            r = _run("git", "init", "-b", "main")
            if r.returncode != 0:
                return {"ok": False, "error": f"git init failed: {r.stderr.strip()}"}
        _run("git", "add", ".")
        _run("git", "commit", "-m", f"Add {slug} app")
        r = _run("git", "remote", "get-url", "origin")
        if r.returncode != 0:
            r = _run("git", "remote", "add", "origin", repo)
            if r.returncode != 0:
                return {"ok": False, "error": f"Could not add remote: {r.stderr.strip()}"}
        r = _run("git", "push", "-u", "origin", "main")
        if r.returncode != 0:
            return {"ok": False, "error": (
                "Push failed (check the repo exists and this machine "
                f"can reach GitHub): {r.stderr.strip()[:300]}. "
                "Config + steps are ready in the app folder.")}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "git push timed out — nothing confirmed as deployed."}
    except Exception as e:
        return {"ok": False, "error": f"Deploy failed: {e}"}
    result["deployed"] = True
    result["repo"] = repo
    result["note"] = ("Pushed to the repo you named. Finish the deploy "
                      "on Render with the steps in DEPLOY_STEPS.md — the "
                      "public link appears there.")
    return result
