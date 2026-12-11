"""Pappu web UI — chat-first, futuristic, like Muse's chat screen.
MULTI-USER build.

Run:  python web.py        then open http://localhost:8000
Phone (Tailscale ON):      http://100.100.71.61:8000

Every user has their own account (POST /api/auth/signup), their own
free AI keys for all 8 providers (Settings -> POST /api/keys,
encrypted at rest), and their own data under data/users/<user_id>/.
There are NO shared server AI keys in this design: a user with no
keys saved gets a friendly "add your keys in Settings" message
instead of a crash.
All /api/* endpoints and the main page require a session cookie
(`pappu_session`); unauthenticated API calls get 401 JSON, the page
redirects to /signin. /signin serves the sign-in/sign-up page and the
main app has a Settings screen (profile, API keys, account).

Chat commands (type in the chat box):
  /jobs [keywords]                 search roles (default: Fraud Analyst)
  /todos                           list to-dos
  /reply <channel> | <message>     draft a reply in the user's tone
  /youtube <song title>            build a video package
  anything else                    chat with the agent (8 free AI
                                   providers, fastest first, with
                                   task-aware routing + fallback)
"""

import hashlib
import hmac
import io
import json
import mimetypes
import os
import re
import secrets
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from agent import (AgentError, chat_once, chat_stream, chat_stream_code,
                   chat_stream_fast, chat_stream_fast_chain,
                   chat_stream_groq, chat_stream_reasoning,
                   handle_learn_command, test_provider_key,
                   validate_learning)
from auth import (COOKIE_NAME, AuthError, build_context, clear_session_cookie_header,
                  create_session, create_user, delete_session,
                  get_user_by_token, session_cookie_header, verify_user,
                  reset_password)
from google_oauth import (GoogleError, GoogleNotConfigured,
                          build_auth_url, consume_state, disconnect_google,
                          exchange_code_for_tokens, get_google_status,
                          get_profile_email, google_configured,
                          save_google_tokens)
from keys import (KeyStoreError, get_masked_keys, get_user_keys,
                  keys_available, set_user_keys)
from logins import (delete_login, list_logins, logins_available,
                    migrate_from_logins_json, reveal_login, save_login)
from tools import app_dir, list_todos

# Words that mean the message is a task (needs tools) rather than
# casual chat. Casual chat takes the fast no-tools stream.
_TASK_WORDS = ("job", "jobs", "todo", "to-do", "reply", "draft",
               "youtube", "video", "search", "remember", "apply",
               "find", "plan", "gmail", "email", "mail", "call", "cv",
               "mails", "unread", "otp")
# "mail" (v36.1): "read my mail" takes the tool path, so the Gmail
# tools — and the busy-Gemini mail fallback, which lists real mail
# — answer it instead of a fast-chain guess.
# Word-boundary match only: "call" must not match "recall",
# "plan" must not match "planet", etc. Otherwise casual chat
# accidentally takes the slow tool path instead of fast Groq.
_TASK_RE = re.compile(r"\b(" + "|".join(re.escape(w) for w in _TASK_WORDS) + r")\b")

# Telugu script (U+0C00-U+0C7F).
_TELUGU_RE = re.compile(r"[\u0c00-\u0c7f]")
# Tanglish: Telugu words written in Latin letters. These are genuinely
# Telugu words — "bro" is deliberately NOT in this list: he ends
# almost every message with it, even plain English ones like "hi bro",
# so it would route everything to Gemini and defeat the speed goal.
_TANGLISH_WORDS = ("emi", "ela", "cheyu", "cheyali", "kavali", "ante",
                   "mari", "sare", "ardam", "inkaa", "appudu", "eppudu",
                   "nenu", "naaku", "ledhu", "kadhu", "vundali",
                   "chesthunna")
_TANGLISH_RE = re.compile(r"\b(" + "|".join(re.escape(w) for w in _TANGLISH_WORDS) + r")\b")


def _needs_strong_model(msg):
    """True when a message needs Gemini's understanding, not Groq speed.

    Groq's small fast model often misunderstands Telugu script and
    Tanglish, and so do long or complex messages. Those go to Gemini
    (chat_stream), which understands him far better. Short simple
    English stays on the fast Groq path.
    """
    if not msg:
        return False
    if _TELUGU_RE.search(msg):
        return True
    if _TANGLISH_RE.search(msg.lower()):
        return True
    if len(msg) > 200:
        return True
    # More than one question, or more than one sentence: complex.
    if msg.count("?") > 1:
        return True
    sentences = [s for s in re.split(r"[.!?]+", msg) if s.strip()]
    if len(sentences) > 1:
        return True
    return False


# Code questions: route to the best free code model (Codestral,
# Nemotron 3 Ultra, gpt-oss-120b, DeepSeek R1) instead of the small
# fast chat model. Word-boundary match, like _TASK_RE.
_CODE_RE = re.compile(
    r"\b(code|coding|python|javascript|java|c\+\+|function|debug|"
    r"bug|error|traceback|script|program|programming|compile|"
    r"regex|sql|query|api|html|css)\b|```", re.I)


def _needs_code(msg):
    """True when the message is a coding question, not casual chat."""
    if not msg:
        return False
    return bool(_CODE_RE.search(msg))


# Reasoning questions: long + a reasoning marker (why/how/explain/
# compare/analyse/calculate/prove). Short "why" stays on the fast
# path — only long, genuinely complex questions take the slower
# reasoning route (DeepSeek R1 / Qwen3-32B / Gemini 2.5 Pro).
_REASONING_RE = re.compile(
    r"\b(why|explain|how does|how do|how can|compare|difference "
    r"between|analyse|analyze|calculate|proof|derive|pros and cons|"
    r"step by step|think through|reasoning)\b", re.I)


def _needs_reasoning(msg):
    """True when the message is a long, complex reasoning question."""
    if not msg or len(msg) <= 200:
        return False
    return bool(_REASONING_RE.search(msg))

# Attached files land in the SIGNED-IN user's own uploads folder
# (data/users/<user_id>/uploads/). There is no shared uploads dir.
MAX_UPLOAD_BYTES = 1024 * 1024 * 1024  # 1 GB


def _upload_dir(ctx):
    """This user's uploads folder (created on demand)."""
    d = ctx.data_dir / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _fmt_size(n):
    if n >= 1073741824:
        return f"{n / 1073741824:.2f} GB"
    if n >= 1048576:
        return f"{n / 1048576:.1f} MB"
    if n >= 1024:
        return f"{n // 1024} KB"
    return f"{n} B"


def _count_lines(name, ctx):
    try:
        with open(_data_path(name, ctx), encoding="utf-8") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0


def _upload_path(filename, ctx):
    """Safe path for an uploaded file; return (full_path, saved_name, url)."""
    upload_dir = _upload_dir(ctx)
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(filename or "file"))
    if not safe or safe.startswith("."):
        safe = "file" + safe
    stamp = time.strftime("%Y%m%d-%H%M%S")
    saved = f"{stamp}-{safe}"
    return os.path.join(str(upload_dir), saved), saved, f"/uploads/{saved}"


def _data_path(name, ctx):
    """Path of a per-user data file (ideas.json, goals.json, ...)."""
    return os.path.join(str(ctx.data_dir), name)


def _load_json(name, default, ctx=None):
    try:
        with open(_data_path(name, ctx), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save_json(name, data, ctx=None):
    with open(_data_path(name, ctx), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _load_list(name, ctx=None):
    data = _load_json(name, [], ctx)
    return data if isinstance(data, list) else []


def log_action(text, ctx=None):
    """One line in the Monitor feed (what the agent just did)."""
    if ctx is None:
        return  # no user, no feed to write to
    try:
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(_data_path("activity.jsonl", ctx), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": ts, "text": text},
                               ensure_ascii=False) + "\n")
    except OSError:
        pass


def _count_logins(ctx):
    """How many saved logins this user has — encrypted store first
    (v33), old plaintext file as the degraded fallback."""
    try:
        if logins_available():
            return len(list_logins(ctx.user_id))
    except KeyStoreError:
        pass
    return len(_load_json("logins.json", {}, ctx).get("items", []))


def _migrate_wallet_logins(ctx):
    """One-time move of old plaintext wallet logins (logins.json)
    into the encrypted store (logins.py, v33). After a successful
    move the plaintext passwords are wiped from logins.json; the
    PIN hash stays so the wallet keeps its lock. Items that cannot
    be moved (empty fields) stay in the old file so nothing is
    silently lost. If encryption is unavailable, the old file is
    left completely untouched."""
    wallet = _load_json("logins.json", {}, ctx)
    items = wallet.get("items") or []
    if not items:
        return
    try:
        moved, kept = migrate_from_logins_json(ctx.user_id, items)
    except KeyStoreError:
        return
    if moved:
        wallet["items"] = kept
        _save_json("logins.json", wallet, ctx)
        log_action(f"Wallet: {moved} old login(s) moved to encrypted storage", ctx)


def _auto_submit_state(ctx):
    """This user's auto-submit toggle state. Missing key means OFF.
    Never another user's state, never the owner's."""
    perms = ctx.profile.get("permissions")
    if not isinstance(perms, dict):
        perms = {}
    return bool(perms.get("auto_submit"))


def _set_auto_submit(ctx, on):
    """Set THIS user's auto-submit toggle. Writes ONLY this user's
    profile.json permissions.auto_submit — never another user's,
    never the owner's, never a server env var. Returns the new state.
    The agent obeys this state (see auto_submit.py)."""
    profile = ctx.profile
    perms = profile.get("permissions")
    if not isinstance(perms, dict):
        perms = {}
        profile["permissions"] = perms
    perms["auto_submit"] = bool(on)
    _save_json("profile.json", profile, ctx)
    log_action("Auto-submit ON" if perms["auto_submit"]
               else "Auto-submit OFF", ctx)
    return bool(perms["auto_submit"])


def _is_paused(ctx):
    return bool(_load_json("paused.json", {}, ctx).get("paused"))


def _google_error_page(message):
    """Small plain HTML page for Google OAuth failures (v35): the
    Connect button navigates here instead of crashing, so the user
    always sees what went wrong and a way back. The message is
    escaped — it never contains a token or secret."""
    import html
    safe = html.escape(str(message or "Google sign-in failed."))
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, "
            "initial-scale=1'><title>Pappu — Google</title>"
            "<style>body{background:#0f172a;color:#e2e8f0;"
            "font-family:sans-serif;padding:32px 20px;text-align:center}"
            "a{color:#22d3ee}</style></head><body>"
            f"<h2>🐼 Google connection</h2><p>{safe}</p>"
            "<p><a href='/'>← Back to Pappu</a></p>"
            "</body></html>")


# Password wallet: in-memory session tokens (PIN unlock), scoped per
# user: {token: user_id}. The logins themselves live only in that
# user's own logins.json — never in a shared file.
_WALLET_TOKENS = {}
from jobs import find_roles, prepare_application
from replies import draft_reply
from youtube import make_video_package

AVATAR_B64 = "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"

AUTH_PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Pappu — sign in</title>
<style>
*{box-sizing:border-box}
html,body{height:100%;margin:0}
body{font-family:system-ui,-apple-system,sans-serif;color:#e8ecf4;
background:radial-gradient(1200px 600px at 80% -10%,#1b2a52 0%,transparent 60%),
radial-gradient(900px 500px at -10% 110%,#3b1d5e 0%,transparent 55%),
linear-gradient(180deg,#070b14,#0b1120);display:flex;align-items:center;justify-content:center;padding:16px}
.card{width:100%;max-width:380px;background:rgba(255,255,255,.04);
border:1px solid rgba(255,255,255,.1);border-radius:20px;padding:28px 22px;
box-shadow:0 12px 40px rgba(0,0,0,.45)}
.logo{width:64px;height:64px;border-radius:50%;margin:0 auto 10px;
background:linear-gradient(135deg,#06b6d4,#8b5cf6);display:flex;align-items:center;
justify-content:center;font-size:34px;box-shadow:0 0 24px rgba(34,211,238,.4)}
h1{text-align:center;margin:0 0 4px;font-size:24px;letter-spacing:2px;
background:linear-gradient(90deg,#22d3ee,#a78bfa,#f472b6);
-webkit-background-clip:text;background-clip:text;color:transparent}
.sub{text-align:center;color:#9fb0c9;font-size:13px;margin:0 0 18px}
.tabs{display:flex;gap:8px;margin-bottom:14px}
.tabs button{flex:1;padding:10px;border-radius:12px;border:1px solid rgba(255,255,255,.15);
background:rgba(255,255,255,.05);color:#cbd5e1;font-size:15px;cursor:pointer}
.tabs button.on{background:linear-gradient(90deg,#06b6d4,#8b5cf6);color:#fff;border-color:transparent}
.inp{width:100%;background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.18);
color:#e2e8f0;border-radius:12px;padding:12px;font-size:15px;margin-bottom:10px}
.inp:focus{border-color:#22d3ee;outline:none;box-shadow:0 0 0 3px rgba(34,211,238,.2)}
.go{background:linear-gradient(90deg,#06b6d4,#8b5cf6);color:#fff;border:none;border-radius:12px;
padding:12px 16px;font-size:16px;cursor:pointer;width:100%}
.go:disabled{opacity:.6;cursor:default}
#err{display:none;background:rgba(248,113,113,.12);border:1px solid rgba(248,113,113,.45);
color:#fca5a5;border-radius:12px;padding:10px 12px;font-size:14px;margin-bottom:12px}
.note{font-size:12px;color:#7c8aa5;line-height:1.5;text-align:center;margin:14px 0 0}
</style></head><body>
<div class="card">
<div class="logo">🐼</div>
<h1>PAPPU</h1>
<p class="sub">Your personal agent — sign in to continue</p>
<div class="tabs"><button id="tabIn" class="on" onclick="setMode('in')">Sign in</button><button id="tabUp" onclick="setMode('up')">Sign up</button></div>
<div id="err"></div>
<input class="inp" id="name" placeholder="Display name (optional)" style="display:none" autocomplete="name">
<input class="inp" id="email" type="email" placeholder="Email" autocomplete="email">
<input class="inp" id="pass" type="password" placeholder="Password (8+ characters)" autocomplete="current-password">
<button class="go" id="submitBtn" onclick="submitAuth()">Sign in</button>
<p style="text-align:center;margin:12px 0 0"><a href="javascript:void(0)" onclick="showReset()" style="color:#22d3ee;font-size:13px">Forgot password?</a></p>
<div id="resetBox" style="display:none;margin-top:14px">
<input class="inp" id="resetKey" type="password" placeholder="Reset key (PAPPU_SECRET_KEY from Railway Variables)" autocomplete="off">
<input class="inp" id="resetPass" type="password" placeholder="New password (8+ characters)" autocomplete="new-password">
<button class="go" id="resetBtn" onclick="submitReset()">Set new password</button>
<p class="note">The reset key is the server's PAPPU_SECRET_KEY — Railway dashboard → your service → Variables → reveal it. Keep it private: anyone with it can reset any password.</p>
</div>
<p class="note">One account per person. Your chats, keys and files are private to your account and never shared.</p>
</div>
<script>
var mode = 'in';
function showErr(t){ var e = document.getElementById('err'); e.style.display = 'block'; e.textContent = t; }
function hideErr(){ document.getElementById('err').style.display = 'none'; }
function setMode(m){
  mode = m; hideErr();
  document.getElementById('tabIn').className = m === 'in' ? 'on' : '';
  document.getElementById('tabUp').className = m === 'up' ? 'on' : '';
  document.getElementById('name').style.display = m === 'up' ? 'block' : 'none';
  document.getElementById('submitBtn').textContent = m === 'up' ? 'Create account' : 'Sign in';
  document.getElementById('pass').setAttribute('autocomplete', m === 'up' ? 'new-password' : 'current-password');
}
async function submitAuth(){
  var email = document.getElementById('email').value.trim();
  var pass = document.getElementById('pass').value;
  var name = document.getElementById('name').value.trim();
  if(!email || !pass){ showErr('Enter your email and password.'); return; }
  if(mode === 'up' && pass.length < 8){ showErr('Password must be at least 8 characters.'); return; }
  var btn = document.getElementById('submitBtn');
  btn.disabled = true; hideErr();
  var body = {email: email, password: pass};
  if(mode === 'up' && name) body.name = name;
  try{
    var r = await fetch(mode === 'up' ? '/api/auth/signup' : '/api/auth/signin',
      {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
    var d = await r.json().catch(function(){ return {}; });
    if(r.ok && d.ok){ window.location.href = '/'; return; }
    showErr(d.error || 'Something went wrong — try again.');
  }catch(e){
    showErr('Could not reach the server — check it is running and try again.');
  }
  btn.disabled = false;
}
function showReset(){
  hideErr();
  document.getElementById('resetBox').style.display = 'block';
  document.getElementById('resetKey').focus();
}
async function submitReset(){
  var email = document.getElementById('email').value.trim();
  var key = document.getElementById('resetKey').value.trim();
  var pass = document.getElementById('resetPass').value;
  if(!email || !key || !pass){ showErr('Enter your email, the reset key and a new password.'); return; }
  if(pass.length < 8){ showErr('New password must be at least 8 characters.'); return; }
  var btn = document.getElementById('resetBtn');
  btn.disabled = true; hideErr();
  try{
    var r = await fetch('/api/auth/reset-password',
      {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({email: email, password: pass, reset_key: key})});
    var d = await r.json().catch(function(){ return {}; });
    if(r.ok && d.ok){
      var e = document.getElementById('err');
      e.style.display = 'block'; e.style.background = 'rgba(52,211,153,.12)';
      e.style.borderColor = 'rgba(52,211,153,.45)'; e.style.color = '#6ee7b7';
      e.textContent = 'Password changed — sign in with your new password.';
      document.getElementById('resetBox').style.display = 'none';
      document.getElementById('resetKey').value = '';
      document.getElementById('resetPass').value = '';
      document.getElementById('pass').value = '';
      document.getElementById('pass').focus();
    } else showErr(d.error || 'Reset failed — try again.');
  }catch(err){
    showErr('Could not reach the server — check it is running and try again.');
  }
  btn.disabled = false;
}
['email','pass','name'].forEach(function(id){
  document.getElementById(id).addEventListener('keydown', function(e){
    if(e.key === 'Enter'){ e.preventDefault(); submitAuth(); }
  });
});
</script></body></html>"""

PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Pappu — your personal agent</title>
<style>
*{box-sizing:border-box}
html,body{height:100%;margin:0}
body{font-family:system-ui,-apple-system,sans-serif;color:#e8ecf4;
background:radial-gradient(1200px 600px at 80% -10%,#1b2a52 0%,transparent 60%),
radial-gradient(900px 500px at -10% 110%,#3b1d5e 0%,transparent 55%),
linear-gradient(180deg,#070b14,#0b1120);display:flex;flex-direction:column}
header{display:flex;align-items:center;gap:12px;padding:14px 16px 10px;
border-bottom:1px solid rgba(255,255,255,.08);background:rgba(255,255,255,.02)}
.avatar{width:48px;height:48px;border-radius:50%;flex:none;
background:#111 url("data:image/png;base64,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") center/cover;
box-shadow:0 0 0 2px #22d3ee,0 0 18px rgba(34,211,238,.55)}
.name{font-size:19px;font-weight:800;letter-spacing:.4px;
background:linear-gradient(90deg,#22d3ee,#a78bfa,#f472b6);
-webkit-background-clip:text;background-clip:text;color:transparent}
.status{font-size:12px;color:#9fb0c9;display:flex;align-items:center;gap:6px;margin-top:2px}
.dot{width:8px;height:8px;border-radius:50%;background:#34d399;flex:none;
box-shadow:0 0 8px #34d399;animation:pulse 1.8s infinite}
.dot.off{background:#ef4444;box-shadow:0 0 8px #ef4444}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.35}}
#thread{flex:1;overflow-y:auto;padding:16px 14px;display:flex;flex-direction:column;gap:10px}
.msg{max-width:82%;padding:11px 14px;border-radius:18px;line-height:1.45;
font-size:15px;white-space:pre-wrap;word-wrap:break-word;animation:pop .18s ease}
@keyframes pop{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
.me{align-self:flex-end;background:linear-gradient(135deg,#0891b2,#2563eb);
color:#fff;border-bottom-right-radius:6px;box-shadow:0 4px 16px rgba(8,145,178,.35)}
.pappu{align-self:flex-start;background:rgba(255,255,255,.06);
border:1px solid rgba(167,139,250,.35);border-bottom-left-radius:6px;
box-shadow:0 4px 16px rgba(0,0,0,.35)}
.typing{align-self:flex-start;background:rgba(255,255,255,.06);
border:1px solid rgba(167,139,250,.35);border-radius:18px;padding:12px 16px}
.typing span{display:inline-block;width:7px;height:7px;border-radius:50%;
background:#a78bfa;margin:0 2px;animation:blink 1.2s infinite}
.typing span:nth-child(2){animation-delay:.2s}.typing span:nth-child(3){animation-delay:.4s}
@keyframes blink{0%,80%,100%{opacity:.25}40%{opacity:1}}
#chips{display:flex;gap:8px;padding:8px 12px 2px;overflow-x:auto;flex:none}
.chip{flex:none;padding:7px 13px;border-radius:999px;font-size:13px;cursor:pointer;
border:1px solid rgba(34,211,238,.45);color:#a5f3fc;background:rgba(34,211,238,.08)}
#hint{font-size:11px;color:#7c8aa5;padding:4px 16px 0;flex:none}
#bar{display:flex;gap:8px;padding:10px 12px calc(12px + env(safe-area-inset-bottom));
border-top:1px solid rgba(255,255,255,.08);background:rgba(255,255,255,.02);flex:none}
#msg{flex:1;border-radius:999px;border:1px solid rgba(34,211,238,.4);
background:rgba(255,255,255,.06);color:#e8ecf4;padding:12px 16px;font-size:15px;outline:none}
#msg:focus{border-color:#22d3ee;box-shadow:0 0 0 3px rgba(34,211,238,.2)}
.btn{width:46px;height:46px;border-radius:50%;border:0;cursor:pointer;flex:none;
display:flex;align-items:center;justify-content:center;color:#fff}
#send{background:linear-gradient(135deg,#06b6d4,#7c3aed);box-shadow:0 4px 14px rgba(124,58,237,.45)}
#mic{background:rgba(255,255,255,.1);border:1px solid rgba(255,255,255,.25);color:#a5f3fc}
#attach{background:rgba(255,255,255,.1);border:1px solid rgba(255,255,255,.25);color:#a5f3fc}
.msg img,.msg video{max-width:100%;border-radius:12px;display:block;margin-top:6px}
.msg .filechip{display:inline-block;margin-top:6px;padding:6px 10px;border-radius:10px;
background:rgba(34,211,238,.12);border:1px solid rgba(34,211,238,.4);font-size:13px}
#menuBtn{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.2);
color:#e2e8f0;border-radius:12px;width:40px;height:40px;font-size:19px;cursor:pointer;flex:none}
#menu{position:fixed;top:0;left:0;bottom:0;width:264px;z-index:50;
background:#0f172a;border-right:1px solid rgba(255,255,255,.12);
padding:18px 14px;transform:translateX(-105%);transition:transform .22s ease;overflow-y:auto}
#menu.open{transform:none}
#menu h3{margin:2px 4px 12px;font-size:15px;color:#a5f3fc;letter-spacing:.5px}
#menu .mi{display:flex;gap:10px;align-items:center;padding:11px 10px;border-radius:12px;
cursor:pointer;font-size:15px;color:#e2e8f0}
#menu .mi:hover{background:rgba(255,255,255,.07)}
#menu .mi span{font-size:18px}
#menu .x{position:absolute;top:12px;right:12px;background:none;border:none;color:#94a3b8;font-size:20px;cursor:pointer}
.screen{position:fixed;inset:0;z-index:40;background:#0b1120;display:none;flex-direction:column}
.screen.open{display:flex}
.screen header{padding:12px 14px}
.screen .body{flex:1;overflow-y:auto;padding:14px}
.screen .back{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.2);
color:#e2e8f0;border-radius:10px;padding:7px 12px;cursor:pointer;font-size:14px}
.row{display:flex;gap:8px;align-items:center;background:rgba(255,255,255,.05);
border:1px solid rgba(255,255,255,.09);border-radius:12px;padding:11px 12px;margin-bottom:8px;font-size:14px}
.row b{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.row small{color:#94a3b8;display:block;font-size:12px}
.row a{color:#22d3ee;text-decoration:none}
.row button{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.2);
color:#e2e8f0;border-radius:8px;padding:6px 10px;cursor:pointer;font-size:13px}
.inp{width:100%;background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.18);
color:#e2e8f0;border-radius:12px;padding:11px 12px;font-size:15px;margin-bottom:8px;box-sizing:border-box}
.go{background:linear-gradient(90deg,#06b6d4,#8b5cf6);color:#fff;border:none;border-radius:12px;
padding:11px 16px;font-size:15px;cursor:pointer;width:100%}
.browserRow{display:flex;gap:6px;margin-bottom:8px}
.browserRow .inp{flex:1 1 0;min-width:0;width:auto;margin:0}
.browserRow .go{flex:0 0 auto;width:auto;white-space:nowrap}
.note{font-size:13px;color:#94a3b8;line-height:1.5;margin:10px 2px}
.bar{height:8px;background:rgba(255,255,255,.1);border-radius:6px;overflow:hidden;margin-top:6px}
.bar i{display:block;height:100%;background:linear-gradient(90deg,#22d3ee,#a78bfa)}
.pill{font-size:11px;padding:3px 8px;border-radius:20px;background:rgba(52,211,153,.15);color:#34d399}
.pill.off{background:rgba(248,113,113,.15);color:#f87171}
#mic.live{background:#ef4444;border-color:#ef4444;color:#fff;animation:pulse 1s infinite}
#spk{background:transparent;border:1px solid rgba(255,255,255,.2);color:#9fb0c9;
font-size:11px;width:auto;padding:0 10px;border-radius:999px;height:30px;align-self:center}
#spk.on{color:#34d399;border-color:#34d399}
svg{display:block}
</style></head><body>
<header>
<button id="menuBtn" onclick="openMenu()" title="Menu">☰</button>
<div class="avatar"></div>
<div style="flex:1"><div class="name">PAPPU</div>
<div class="status"><span class="dot" id="connDot"></span><span id="connText">online</span> &bull; Jarvis-style agent &bull; own voice only</div></div>
<button id="spk" onclick="toggleSpeak()">voice off</button>
<button id="clownBtn" onclick="toggleClown()" title="Clown mode" style="background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.2);color:#e2e8f0;border-radius:12px;width:40px;height:40px;font-size:19px;cursor:pointer;flex:none">🤡</button>
</header>
<div id="menu">
<button class="x" onclick="closeMenu()">✕</button>
<h3>PAPPU MENU</h3>
<div class="mi" onclick="openScreen('media')"><span>📁</span>Media</div>
<div class="mi" onclick="openScreen('memory')"><span>🧠</span>Memory</div>
<div class="mi" onclick="openScreen('ideas')"><span>💡</span>Ideas</div>
<div class="mi" onclick="openScreen('learn')"><span>📚</span>Learnings</div>
<div class="mi" onclick="openScreen('english')"><span>📖</span>Learn English</div>
<div class="mi" onclick="openScreen('wallet')"><span>🔐</span>Password Wallet</div>
<div class="mi" onclick="openScreen('goals')"><span>🎯</span>Goals</div>
<div class="mi" onclick="openScreen('connect')"><span>🔗</span>Connections</div>
<div class="mi" onclick="openScreen('cloud')"><span>☁️</span>Cloud Backup</div>
<div class="mi" onclick="openScreen('monitor')"><span>👀</span>Monitor</div>
<div class="mi" onclick="openScreen('browser')"><span>🌐</span>Browser</div>
<div class="mi" onclick="openScreen('admin')"><span>👑</span>Admin (owner only)</div>
<div class="mi" onclick="openScreen('settings')"><span>⚙️</span>Settings</div>
<div class="mi" onclick="signOut()"><span>🚪</span>Sign out</div>
</div>
<div id="thread"></div>
<div id="chips">
<span class="chip" onclick="quick('/jobs Fraud Analyst')">Find jobs</span>
<span class="chip" onclick="quick('/todos')">My to-dos</span>
<span class="chip" onclick="fill('/reply whatsapp | ')">Draft a reply</span>
<span class="chip" onclick="fill('/youtube Twinkle Twinkle Little Star')">YouTube plan</span>
</div>
<div id="hint">Commands: /jobs &middot; /todos &middot; /reply whatsapp | your message &middot; /youtube Song Title</div>
<div id="bar">
<button class="btn" id="attach" title="Attach file (up to 1 GB)" onclick="document.getElementById('file').click()"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21.4 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/></svg></button>
<input type="file" id="file" style="display:none" onchange="pickedFile(event)">
<input id="msg" placeholder="Message Pappu..." autocomplete="off">
<button class="btn" id="mic" title="Speak" onclick="toggleMic()"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 19v3"/></svg></button>
<button class="btn" id="send" title="Send" onclick="send()"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 2 11 13M22 2 15 22l-4-9-9-4 20-7z"/></svg></button>
</div>
<div class="screen" id="scr-media"><header><button class="back" onclick="closeScreen()">← Back</button><div style="flex:1;text-align:center;font-weight:700">📁 Media</div><div style="width:60px"></div></header><div class="body" id="mediaBody"></div></div>
<div class="screen" id="scr-memory"><header><button class="back" onclick="closeScreen()">← Back</button><div style="flex:1;text-align:center;font-weight:700">🧠 Memory</div><div style="width:60px"></div></header><div class="body" id="memoryBody"></div></div>
<div class="screen" id="scr-ideas"><header><button class="back" onclick="closeScreen()">← Back</button><div style="flex:1;text-align:center;font-weight:700">💡 Ideas</div><div style="width:60px"></div></header><div class="body"><input class="inp" id="ideaText" placeholder="New idea... (e.g. YouTube video idea)"><button class="go" onclick="addIdea()">Save idea</button><div id="ideasBody" style="margin-top:12px"></div></div></div>
<div class="screen" id="scr-learn"><header><button class="back" onclick="closeScreen()">← Back</button><div style="flex:1;text-align:center;font-weight:700">📚 Learnings</div><div style="width:60px"></div></header><div class="body"><input class="inp" id="learnText" placeholder="Teach Pappu... (e.g. My sister's name is ...)"><button class="go" onclick="addLearning()">Teach Pappu</button><p class="note">Nuvvu nerpinchindi ikkada save avuthundi — Pappu daanini gurtupettukuni aa pani chesthundi. Chat lo kuda "nerchuko: ..." ani cheppachu. Passwords, API keys, OTPs lanti secrets ekkada save cheyyavu.</p><div id="learnBody" style="margin-top:12px"></div></div></div>
<div class="screen" id="scr-english"><header><button class="back" onclick="closeScreen()">← Back</button><div style="flex:1;text-align:center;font-weight:700">📖 Learn English</div><div style="width:60px"></div></header><div class="body"><p class="note">Free English teacher in Pappu — pick the language you speak, get one short lesson a day, and practise sentences. Meanings come in your language; the speaking stays in English.</p><div class="row"><b id="engStreak">🔥 Streak: 0 days</b></div><label style="color:#94a3b8;font-size:13px">Your language</label><input class="inp" id="engLang" list="engLangs" placeholder="Your language, e.g. Telugu" autocomplete="off"><datalist id="engLangs"><option value="Telugu"><option value="Hindi"><option value="Tamil"><option value="Kannada"><option value="Malayalam"><option value="Bengali"><option value="Marathi"><option value="Punjabi"><option value="Gujarati"><option value="Urdu"><option value="Odia"><option value="Spanish"><option value="French"><option value="German"><option value="Portuguese"><option value="Arabic"><option value="Chinese"><option value="Japanese"><option value="Korean"><option value="Russian"><option value="Turkish"><option value="Vietnamese"><option value="Indonesian"></datalist><button class="go" onclick="setEnglishLang()">Save language</button><p class="note" id="engLangStatus"></p><h3 style="color:#a5f3fc;margin:18px 2px 10px;font-size:15px">Today's lesson</h3><div id="engLesson" style="white-space:pre-wrap;background:#0f172a;border:1px solid #1e293b;border-radius:12px;padding:12px;color:#e2e8f0;font-size:14px;line-height:1.6">Loading...</div><p class="note" id="engLessonNote"></p><button class="go" onclick="doneEnglishLesson()">✓ Lesson done</button><h3 style="color:#a5f3fc;margin:18px 2px 10px;font-size:15px">Practise a sentence</h3><input class="inp" id="engSentence" placeholder="Type a sentence in English..." autocomplete="off"><button class="go" onclick="checkEnglish()">Check my sentence</button><div id="engFeedback" style="white-space:pre-wrap;background:#0f172a;border:1px solid #1e293b;border-radius:12px;padding:12px;color:#e2e8f0;font-size:14px;line-height:1.6;margin-top:10px;display:none"></div></div></div>
<div class="screen" id="scr-wallet"><header><button class="back" onclick="closeScreen()">← Back</button><div style="flex:1;text-align:center;font-weight:700">🔐 Password Wallet</div><div style="width:60px"></div></header><div class="body" id="walletBody"></div></div>
<div class="screen" id="scr-goals"><header><button class="back" onclick="closeScreen()">← Back</button><div style="flex:1;text-align:center;font-weight:700">🎯 Goals</div><div style="width:60px"></div></header><div class="body"><input class="inp" id="goalTitle" placeholder="Goal... (e.g. Land a Fraud Analyst role)"><button class="go" onclick="addGoal()">Add goal</button><div id="goalsBody" style="margin-top:12px"></div></div></div>
<div class="screen" id="scr-connect"><header><button class="back" onclick="closeScreen()">← Back</button><div style="flex:1;text-align:center;font-weight:700">🔗 Connections</div><div style="width:60px"></div></header><div class="body"><select class="inp" id="connPlatform"><option>Instagram</option><option>Facebook</option><option>WhatsApp</option><option>LinkedIn</option><option>YouTube</option><option>Telegram</option><option>X</option></select><input class="inp" id="connUser" placeholder="Username"><input class="inp" id="connUrl" placeholder="Profile link (https://...)"><button class="go" onclick="addConn()">Connect account</button><div class="note">Accounts ikkada save avuthayi. Real login/connect official apps lo ne — agent login cheyyaledu, passwords adagadu.</div><div id="connBody" style="margin-top:12px"></div></div></div>
<div class="screen" id="scr-cloud"><header><button class="back" onclick="closeScreen()">← Back</button><div style="flex:1;text-align:center;font-weight:700">☁️ Cloud Backup</div><div style="width:60px"></div></header><div class="body"><p class="note">Nee agent data (memory, ideas, goals, logins, connections) laptop lo matrame untundi. Backup download chesi Google Drive / OneDrive lo save chesko — appudu data safe ga untundi.</p><button class="go" onclick="downloadBackup()">⬇ Download backup (.zip)</button><p class="note"><b>Auto-sync:</b> pappu-agent folder ni OneDrive lo move cheste, anni files automatic ga cloud lo sync avuthayi.</p><div id="cloudBody"></div></div></div>
<div class="screen" id="scr-monitor"><header><button class="back" onclick="closeScreen()">← Back</button><div style="flex:1;text-align:center;font-weight:700">👀 Monitor</div><div style="width:60px"></div></header><div class="body"><button class="go" id="pauseBtn" onclick="togglePause()">⏸ Pause agent</button><p class="note">Agent chese prathi pani ikkada live ga kanapaduthundi. Thappu unte chat lo correct cheyyi — agent nee correction follow avuthundi. Pause chesthe agent kottha pani cheyyadu, nee message kosam wait chesthundi.</p><div id="monitorBody"></div></div></div>
<div class="screen" id="scr-browser"><header><button class="back" onclick="closeScreen()">← Back</button><div style="flex:1;text-align:center;font-weight:700">🌐 Browser</div><div style="width:60px"></div></header><div class="body"><p class="note">Pappu's browser, live — the same page it is looking at right now. You watch while Pappu drives, and you can take over any time: tap the page to click it, type with the box below, or go to any address. When the browser lands on a login page for a site you saved in Settings → Saved Logins, it signs in by itself.</p><div class="browserRow"><input class="inp" id="browserUrlBar" placeholder="https://…" autocomplete="off"><button class="go" onclick="browserGo()">Go</button></div><p class="note" id="browserStatus">Pappu is not browsing right now.</p><p class="note" id="browserUrl" style="word-break:break-all"></p><img id="browserShot" alt="" style="width:100%;border:1px solid #1e293b;border-radius:12px;display:none;cursor:pointer" onclick="browserTap(event)"><div class="browserRow" style="margin-top:8px"><input class="inp" id="browserTypeBox" placeholder="Type into the page…" autocomplete="off"><button class="go" onclick="browserType()">Type</button></div><div style="display:flex;gap:6px;margin-top:8px"><button class="go" style="margin:0;flex:1" onclick="browserBack()">← Back</button><button class="go" style="margin:0;flex:1" onclick="browserStop()">■ Stop browser</button></div><p class="note" id="browserTakeover"></p><div id="browserSteps" style="margin-top:12px"></div></div></div>
<div class="screen" id="scr-admin"><header><button class="back" onclick="closeScreen()">← Back</button><div style="flex:1;text-align:center;font-weight:700">👑 Admin — owner only</div><div style="width:60px"></div></header><div class="body"><p class="note">Owner only — set PAPPU_OWNER_EMAIL on the server to the owner's account email to enable this view. It shows, per user: which AI providers they connected, whether each key is working or failing, the masked last 4 digits, usage/error counts, and activity (signup, last active, chats, jobs, replies, websites, video plans, auto-submits). <b>Keys are never shown here — not even to the owner — and no message contents or private data ever appear.</b> This view is read-only: it never tests a key, never spends quota, and cannot use anyone's keys.</p><div id="adminBody"></div></div></div>
<div class="screen" id="scr-settings"><header><button class="back" onclick="closeScreen()">← Back</button><div style="flex:1;text-align:center;font-weight:700">⚙️ Settings</div><div style="width:60px"></div></header><div class="body">
<h3 style="color:#a5f3fc;margin:4px 2px 10px;font-size:15px">Profile</h3>
<input class="inp" id="setCallName" placeholder="Display name — what Pappu calls you" autocomplete="off">
<input class="inp" id="setName" placeholder="Full name" autocomplete="off">
<input class="inp" id="setRole" placeholder="Target role" autocomplete="off">
<input class="inp" id="setLoc" placeholder="Location" autocomplete="off">
<label style="color:#94a3b8;font-size:13px">Reply language — English by default. If you write to Pappu in your own language, it replies in that language.</label>
<select class="inp" id="setLang"><option>English</option><option>Telugu</option><option>Hindi</option><option>Tamil</option><option>Kannada</option><option>Malayalam</option><option>Bengali</option><option>Marathi</option><option>Punjabi</option><option>Gujarati</option><option>Urdu</option><option>Spanish</option><option>French</option><option>German</option><option>Portuguese</option><option>Arabic</option><option>Russian</option><option>Chinese</option><option>Japanese</option><option>Korean</option><option>Turkish</option><option>Vietnamese</option><option>Indonesian</option></select>
<button class="go" onclick="saveProfile()">Save profile</button>
<p class="note" id="profileStatus"></p>
<h3 style="color:#a5f3fc;margin:18px 2px 10px;font-size:15px">💼 Jobs — LinkedIn & career portals</h3>
<p class="note" id="linkedinStatus"></p>
<label style="display:flex;align-items:center;gap:10px;color:#e2e8f0;font-size:14px"><input type="checkbox" id="setAutoSubmit" onchange="setAutoSubmit()" style="width:18px;height:18px"> Auto-submit job applications</label>
<p class="note">Off by default — turn it on only if you want Pappu to click submit on a job application by itself. It only ever submits jobs that pass every check (posted within 48 hours, honest fit 100, salary £34,000 or the advertised maximum when lower, UK role, no invented skills, no duplicate). Casino / gambling roles always need your decision, duplicates are never resubmitted, and CAPTCHA / verification links still need you. Every auto-submission is logged for your review.</p>
<p class="note" id="autoSubmitStatus"></p>
<div style="display:flex;gap:8px;align-items:center"><input class="inp" id="setDailyCap" type="number" min="1" max="20" placeholder="Daily apply cap (default 5)" autocomplete="off" style="flex:1;min-width:0"><button class="go" onclick="setDailyCap()" style="flex:0 0 auto">Save cap</button></div>
<p class="note" id="capStatus"></p>
<p class="note">Just ask in chat — "find LinkedIn jobs", "apply to this link" — and Pappu does it through the browser, saying plainly what happened. LinkedIn is slow by design (a few a day) so your account stays safe.</p>
<div id="jobsLog" style="margin-top:12px"></div>
<h3 style="color:#a5f3fc;margin:18px 2px 10px;font-size:15px">API keys</h3>
<p class="note">Pappu has no built-in AI keys — add your own free keys. They stay on this device, encrypted. A saved key shows right in its field as ✅ saved ••••last4, so you can see it is stored. Tap the 👁️ next to a field to see the full key (only you, on this screen — it is never sent anywhere else). Tap <b>Test</b> next to a key to check it really works — it sends one tiny "hi" through that provider only and shows ✅ working or ❌ + the reason. Any one key is enough to chat; more keys mean faster answers and automatic fallback when one provider is busy.</p>
<div style="display:flex;gap:8px;align-items:center"><input class="inp" id="setGemini" type="password" placeholder="Gemini API key" autocomplete="off" style="flex:1;min-width:0"><button type="button" class="keyEye" onclick="toggleKey('gemini', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#e2e8f0;border-radius:10px;padding:10px 12px;font-size:16px;cursor:pointer" title="Show key">👁️</button><button type="button" class="keyTest" onclick="testKey('gemini', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#22d3ee;border-radius:10px;padding:10px 12px;font-size:14px;cursor:pointer" title="Test this key">Test</button></div>
<p class="note">Free, no card needed — get one at <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener" style="color:#22d3ee">Google AI Studio</a>. Best understanding, tools, vision.</p>
<div style="display:flex;gap:8px;align-items:center"><input class="inp" id="setGroq" type="password" placeholder="Groq API key" autocomplete="off" style="flex:1;min-width:0"><button type="button" class="keyEye" onclick="toggleKey('groq', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#e2e8f0;border-radius:10px;padding:10px 12px;font-size:16px;cursor:pointer" title="Show key">👁️</button><button type="button" class="keyTest" onclick="testKey('groq', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#22d3ee;border-radius:10px;padding:10px 12px;font-size:14px;cursor:pointer" title="Test this key">Test</button></div>
<p class="note">Free, no card needed — get one at <a href="https://console.groq.com/keys" target="_blank" rel="noopener" style="color:#22d3ee">Groq Console</a>. Fastest casual chat.</p>
<div style="display:flex;gap:8px;align-items:center"><input class="inp" id="setOpenRouter" type="password" placeholder="OpenRouter API key" autocomplete="off" style="flex:1;min-width:0"><button type="button" class="keyEye" onclick="toggleKey('openrouter', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#e2e8f0;border-radius:10px;padding:10px 12px;font-size:16px;cursor:pointer" title="Show key">👁️</button><button type="button" class="keyTest" onclick="testKey('openrouter', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#22d3ee;border-radius:10px;padding:10px 12px;font-size:14px;cursor:pointer" title="Test this key">Test</button></div>
<p class="note">Free, no card needed — get one at <a href="https://openrouter.ai/keys" target="_blank" rel="noopener" style="color:#22d3ee">OpenRouter</a>. Many free models, incl. DeepSeek R1 (reasoning).</p>
<div style="display:flex;gap:8px;align-items:center"><input class="inp" id="setNvidia" type="password" placeholder="NVIDIA API key" autocomplete="off" style="flex:1;min-width:0"><button type="button" class="keyEye" onclick="toggleKey('nvidia', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#e2e8f0;border-radius:10px;padding:10px 12px;font-size:16px;cursor:pointer" title="Show key">👁️</button><button type="button" class="keyTest" onclick="testKey('nvidia', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#22d3ee;border-radius:10px;padding:10px 12px;font-size:14px;cursor:pointer" title="Test this key">Test</button></div>
<p class="note">Free, no card needed — get one at <a href="https://build.nvidia.com" target="_blank" rel="noopener" style="color:#22d3ee">NVIDIA NIM</a>. Big open models (Nemotron 3 Ultra, Llama, DeepSeek R1, Kimi).</p>
<div style="display:flex;gap:8px;align-items:center"><input class="inp" id="setMistral" type="password" placeholder="Mistral API key" autocomplete="off" style="flex:1;min-width:0"><button type="button" class="keyEye" onclick="toggleKey('mistral', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#e2e8f0;border-radius:10px;padding:10px 12px;font-size:16px;cursor:pointer" title="Show key">👁️</button><button type="button" class="keyTest" onclick="testKey('mistral', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#22d3ee;border-radius:10px;padding:10px 12px;font-size:14px;cursor:pointer" title="Test this key">Test</button></div>
<p class="note">Free mode — get one at <a href="https://console.mistral.ai/api-keys" target="_blank" rel="noopener" style="color:#22d3ee">Mistral Console</a>. Best free code model (Codestral).</p>
<div style="display:flex;gap:8px;align-items:center"><input class="inp" id="setSambaNova" type="password" placeholder="SambaNova API key" autocomplete="off" style="flex:1;min-width:0"><button type="button" class="keyEye" onclick="toggleKey('sambanova', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#e2e8f0;border-radius:10px;padding:10px 12px;font-size:16px;cursor:pointer" title="Show key">👁️</button><button type="button" class="keyTest" onclick="testKey('sambanova', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#22d3ee;border-radius:10px;padding:10px 12px;font-size:14px;cursor:pointer" title="Test this key">Test</button></div>
<p class="note">Free, no card needed — get one at <a href="https://cloud.sambanova.ai/apis" target="_blank" rel="noopener" style="color:#22d3ee">SambaNova Cloud</a>. DeepSeek + Llama free.</p>
<div style="display:flex;gap:8px;align-items:center"><input class="inp" id="setHF" type="password" placeholder="Hugging Face token" autocomplete="off" style="flex:1;min-width:0"><button type="button" class="keyEye" onclick="toggleKey('huggingface', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#e2e8f0;border-radius:10px;padding:10px 12px;font-size:16px;cursor:pointer" title="Show key">👁️</button><button type="button" class="keyTest" onclick="testKey('huggingface', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#22d3ee;border-radius:10px;padding:10px 12px;font-size:14px;cursor:pointer" title="Test this key">Test</button></div>
<p class="note">Free — get one at <a href="https://huggingface.co/settings/tokens" target="_blank" rel="noopener" style="color:#22d3ee">Hugging Face</a>. Only $0.10/month free credit — testing only, do not rely on it.</p>
<div style="display:flex;gap:8px;align-items:center"><input class="inp" id="setCloudflareToken" type="password" placeholder="Cloudflare API token" autocomplete="off" style="flex:1;min-width:0"><button type="button" class="keyEye" onclick="toggleKey('cloudflare_token', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#e2e8f0;border-radius:10px;padding:10px 12px;font-size:16px;cursor:pointer" title="Show key">👁️</button><button type="button" class="keyTest" onclick="testKey('cloudflare_token', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#22d3ee;border-radius:10px;padding:10px 12px;font-size:14px;cursor:pointer" title="Test this key">Test</button></div>
<div style="display:flex;gap:8px;align-items:center"><input class="inp" id="setCloudflareAccount" type="password" placeholder="Cloudflare account ID" autocomplete="off" style="flex:1;min-width:0"><button type="button" class="keyEye" onclick="toggleKey('cloudflare_account_id', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#e2e8f0;border-radius:10px;padding:10px 12px;font-size:16px;cursor:pointer" title="Show key">👁️</button><button type="button" class="keyTest" onclick="testKey('cloudflare_account_id', this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#22d3ee;border-radius:10px;padding:10px 12px;font-size:14px;cursor:pointer" title="Test this key">Test</button></div>
<p class="note">Free, no card needed — token + account ID at <a href="https://dash.cloudflare.com" target="_blank" rel="noopener" style="color:#22d3ee">Cloudflare dashboard</a>. 10,000 Neurons/day. The account ID is in your dashboard URL.</p>
<button class="go" onclick="saveKeys()">Save keys</button>
<p class="note" id="keysStatus"></p>
<h3 style="color:#a5f3fc;margin:18px 2px 10px;font-size:15px">Saved Logins</h3>
<p class="note">Website passwords, saved like a vault — encrypted on the server, only you can see them. A saved password shows as ••••••••; tap the 👁️ next to a login to see it (tap again to hide). When the browser lands on a login page for a saved site, it signs in by itself with that login — and you can take over the browser any time from menu → 🌐 Browser.</p>
<input class="inp" id="setLoginSite" placeholder="Site / App (e.g. LinkedIn)" autocomplete="off">
<input class="inp" id="setLoginUser" placeholder="Username / Email" autocomplete="off">
<input class="inp" id="setLoginPass" type="password" placeholder="Password" autocomplete="off">
<button class="go" onclick="saveLogin()">Save login</button>
<p class="note" id="loginsStatus"></p>
<div id="loginsBody" style="margin-top:12px"></div>
<h3 style="color:#a5f3fc;margin:18px 2px 10px;font-size:15px">Google</h3>
<p class="note">Connect your Google account once — Gmail, Calendar and Drive, read-only. Pappu can then read your mail (including OTP codes for job-site logins), show your upcoming events, and find your Drive files. It cannot send mail or change anything. Your Google tokens stay encrypted on the server, only you can use them, and you can disconnect any time.</p>
<div style="display:flex;gap:8px"><button class="go" onclick="connectGoogle()" style="flex:1">Connect Google</button><button class="go" onclick="disconnectGoogle()" style="flex:1;background:linear-gradient(90deg,#334155,#1e293b)">Disconnect</button></div>
<p class="note" id="googleStatus"></p>
<h3 style="color:#a5f3fc;margin:18px 2px 10px;font-size:15px">✉️ Gmail login</h3>
<p class="note">The simple way to sign in to Gmail — enter your Gmail email and password here once. Pappu signs in through its browser and reads your mail (including OTP codes for job-site logins). If Google asks you to verify, you finish that step yourself — Pappu never works around it. Your password stays encrypted on the server, only you can see it (tap 👁️ to view). You can also use Connect Google above instead — either way works.</p>
<input class="inp" id="setGmailEmail" placeholder="Gmail email" autocomplete="off">
<div style="display:flex;gap:8px;align-items:center"><input class="inp" id="setGmailPass" type="password" placeholder="Gmail password" autocomplete="off" style="flex:1;min-width:0"><button type="button" class="keyEye" onclick="toggleGmailPass(this)" style="flex:0 0 auto;background:#1e293b;border:1px solid #334155;color:#e2e8f0;border-radius:10px;padding:10px 12px;font-size:16px;cursor:pointer" title="Show password">👁️</button></div>
<div style="display:flex;gap:8px"><button class="go" onclick="saveGmailLogin()" style="flex:1">Save Gmail login</button><button class="go" onclick="signInGmail()" style="flex:1;background:linear-gradient(90deg,#334155,#1e293b)">Sign in now</button><button class="go" onclick="deleteGmailLogin()" style="flex:1;background:linear-gradient(90deg,#b91c1c,#7f1d1d)">Remove</button></div>
<p class="note" id="gmailLoginStatus"></p>
<h3 style="color:#a5f3fc;margin:18px 2px 10px;font-size:15px">Account</h3>
<div class="row"><b id="acctEmail"></b></div>
<button class="go" onclick="signOut()" style="background:linear-gradient(90deg,#b91c1c,#7f1d1d)">Sign out</button>
<p class="note">Signing out ends this session on this device. Your chats, keys and files stay saved on the server.</p>
</div></div>
<script>
var thread = document.getElementById('thread');
var input = document.getElementById('msg');
var speakOn = false;
function bubble(text, who){
  var d = document.createElement('div');
  d.className = 'msg ' + who;
  d.textContent = text;
  thread.appendChild(d);
  thread.scrollTop = thread.scrollHeight;
  return d;
}
bubble('Hey bro, nenu Pappu. Cheppu, em cheyyali?', 'pappu');
var pendingAttachment = null;
function fmtSize(n){
  if(n >= 1073741824) return (n/1073741824).toFixed(2) + ' GB';
  if(n >= 1048576) return (n/1048576).toFixed(1) + ' MB';
  if(n >= 1024) return Math.round(n/1024) + ' KB';
  return n + ' B';
}
function previewBubble(file, url){
  var d = document.createElement('div');
  d.className = 'msg me';
  var safe = file.name.replace(/</g, '&lt;');
  if(file.type.indexOf('image/') === 0){
    d.innerHTML = safe + '<br><img src="' + url + '" alt="">';
  }else if(file.type.indexOf('video/') === 0){
    d.innerHTML = safe + '<br><video src="' + url + '" controls playsinline></video>';
  }else{
    d.innerHTML = '<span class="filechip">' + safe + ' (' + fmtSize(file.size) + ')</span>';
  }
  thread.appendChild(d);
  thread.scrollTop = thread.scrollHeight;
  return d;
}
function pickedFile(e){
  var file = e.target.files[0];
  e.target.value = '';
  if(!file) return;
  if(file.size > 1073741824){
    bubble('Sorry bro, 1 GB kanna pedda file attach cheyyalem.', 'pappu');
    return;
  }
  var prog = bubble('Uploading ' + file.name + '... 0%', 'me');
  var xhr = new XMLHttpRequest();
  xhr.open('POST', '/api/upload', true);
  xhr.setRequestHeader('X-Filename', encodeURIComponent(file.name));
  xhr.setRequestHeader('X-Content-Type', file.type || 'application/octet-stream');
  xhr.upload.onprogress = function(ev){
    if(ev.lengthComputable){
      prog.textContent = 'Uploading ' + file.name + '... ' + Math.round(ev.loaded/ev.total*100) + '%';
    }
  };
  xhr.onload = function(){
    prog.remove();
    if(xhr.status !== 200){
      bubble('Upload fail ayyindi bro — ' + xhr.responseText, 'pappu');
      return;
    }
    var info = JSON.parse(xhr.responseText);
    pendingAttachment = info;
    var localUrl = URL.createObjectURL(file);
    previewBubble(file, info.kind === 'file' ? info.url : localUrl);
    input.focus();
  };
  xhr.onerror = function(){
    prog.remove();
    bubble('Upload fail ayyindi bro — laptop server run avuthunda chudu.', 'pappu');
  };
  xhr.send(file);
}
function typing(){
  var d = document.createElement('div');
  d.className = 'typing';
  d.innerHTML = '<span></span><span></span><span></span>';
  thread.appendChild(d);
  thread.scrollTop = thread.scrollHeight;
  return d;
}
function pickVoice(lang){
  var vs = speechSynthesis.getVoices() || [];
  var i, p;
  var pref = (lang === 'te') ? ['te-IN', 'te']
    : (lang === 'hi') ? ['hi-IN', 'hi']
    : (lang === 'ta') ? ['ta-IN', 'ta']
    : ['en-IN', 'en-GB', 'en-US', 'en'];
  for(p = 0; p < pref.length; p++){
    for(i = 0; i < vs.length; i++){
      if(vs[i].lang && vs[i].lang.indexOf(pref[p]) === 0) return vs[i];
    }
  }
  // Neerja by name when present (the agent's own voice on the phone).
  for(i = 0; i < vs.length; i++){ if(vs[i].name && vs[i].name.toLowerCase().indexOf('neerja') > -1) return vs[i]; }
  return vs.length ? vs[0] : null;
}
function detectSpeakLang(text){
  // Script-first, like the server: Telugu / Devanagari / Tamil chars.
  if(/[\u0C00-\u0C7F]/.test(text)) return 'te';
  if(/[\u0900-\u097F]/.test(text)) return 'hi';
  if(/[\u0B80-\u0BFF]/.test(text)) return 'ta';
  return 'en';
}
var speakAudio = null;
var speakSeq = 0;
function stopSpeak(){
  try{ if(speakAudio){ speakAudio.pause(); speakAudio = null; } }catch(e){}
  try{ if('speechSynthesis' in window) speechSynthesis.cancel(); }catch(e){}
}
function speakBrowser(text){
  // Fallback: the browser's own voice (robotic, but always there).
  if(!('speechSynthesis' in window) || !text) return;
  var lang = detectSpeakLang(text);
  try{
    speechSynthesis.cancel();
    // iOS Safari drops an utterance spoken right after cancel():
    // wait a beat, and resume if the engine paused itself.
    setTimeout(function(){
      try{
        if(speechSynthesis.paused) speechSynthesis.resume();
        var u = new SpeechSynthesisUtterance(text.slice(0, 500));
        u.rate = 1;
        u.lang = (lang === 'te') ? 'te-IN' : (lang === 'hi') ? 'hi-IN' : (lang === 'ta') ? 'ta-IN' : 'en-IN';
        var v = pickVoice(lang);
        if(v) u.voice = v;
        speechSynthesis.speak(u);
      }catch(e){}
    }, 120);
  }catch(e){}
}
function unlockAudio(){
  // iOS Safari blocks audio/speech started outside a user tap.
  // The voice toggle IS a tap, so unlock the audio session here:
  // resume the AudioContext and warm the voice list, so later
  // replies (which arrive after a network round-trip) can play.
  try{
    var AC = window.AudioContext || window.webkitAudioContext;
    if(AC){
      if(!window._ac) window._ac = new AC();
      if(window._ac.state === 'suspended') window._ac.resume();
    }
  }catch(e){}
  try{ speechSynthesis.getVoices(); }catch(e){}
}
function speak(text){
  if(!speakOn || !text) return;
  stopSpeak();
  var mySeq = ++speakSeq;
  // Human-like voice first (free Edge TTS, Neerja, via the server).
  // Any failure falls back to the browser's own voice.
  fetch('/api/speak', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({text: text.slice(0, 1000)})}).then(function(r){
    if(!r.ok) throw new Error('speak failed');
    return r.blob();
  }).then(function(b){
    if(mySeq !== speakSeq || !speakOn || !b || !b.size) return;
    var url = URL.createObjectURL(b);
    var a = new Audio(url);
    speakAudio = a;
    a.onended = function(){ URL.revokeObjectURL(url); if(speakAudio === a) speakAudio = null; };
    a.onerror = function(){ URL.revokeObjectURL(url); if(speakAudio === a){ speakAudio = null; if(mySeq === speakSeq) speakBrowser(text); } };
    a.play().catch(function(){ if(speakAudio === a){ speakAudio = null; if(mySeq === speakSeq) speakBrowser(text); } });
  }).catch(function(){
    if(mySeq !== speakSeq) return;
    if(!('speechSynthesis' in window)){
      // No server audio AND no browser voice: say so plainly
      // instead of staying silent.
      bubble('Voice could not play right now — the spoken reply failed. The text reply above is still there.', 'pappu');
      return;
    }
    speakBrowser(text);
  });
}
function toggleSpeak(){
  unlockAudio();
  speakOn = !speakOn;
  var b = document.getElementById('spk');
  b.textContent = speakOn ? 'voice on' : 'voice off';
  b.className = speakOn ? 'on' : '';
  if(speakOn) speak('Voice on bro, nenu Pappu.');
  else stopSpeak();
}
var clownOn = false;
async function toggleClown(){
  var d = await api('/api/clown', {on: !clownOn});
  clownOn = !!d.on;
  var b = document.getElementById('clownBtn');
  b.style.opacity = clownOn ? '1' : '.4';
  bubble(clownOn ? 'Clown mode ON bro! 🤡 Navvuthu pani chestha!' : 'Clown mode OFF bro — normal Pappu.', 'pappu');
}
(async function(){ try{ var d = await api('/api/clown'); clownOn = !!d.on; document.getElementById('clownBtn').style.opacity = clownOn ? '1' : '.4'; }catch(e){} })();
function route(text){
  if(text.indexOf('/jobs') === 0){
    var kw = text.slice(5).trim() || 'Fraud Analyst';
    return {path:'/api/jobs', body:{keywords:kw}};
  }
  if(text.indexOf('/todos') === 0) return {path:'/api/todos', body:{}};
  if(text.indexOf('/reply') === 0){
    var rest = text.slice(6).trim();
    var bar = rest.indexOf('|');
    var ch = bar > -1 ? rest.slice(0, bar).trim() : 'whatsapp';
    var inc = bar > -1 ? rest.slice(bar + 1).trim() : rest;
    return {path:'/api/reply', body:{channel:ch || 'whatsapp', incoming:inc}};
  }
  if(text.indexOf('/youtube') === 0){
    var song = text.slice(8).trim() || 'Twinkle Twinkle Little Star';
    return {path:'/api/youtube', body:{song:song, verses:[]}};
  }
  return {path:'/api/chat', body:{message:text}};
}
async function fetchRetry(url, opts){
  try{ return await fetch(url, opts); }
  catch(e){
    await new Promise(function(r){ setTimeout(r, 2000); });
    return await fetch(url, opts);
  }
}
async function send(){
  stopSpeak();
  var text = input.value.trim();
  if(!text && !pendingAttachment) return;
  input.value = '';
  if(text) bubble(text, 'me');
  var att = pendingAttachment;
  pendingAttachment = null;
  var t = typing();
  var r = route(text);
  try{
    if(r.path === '/api/chat'){
      // Streaming: words appear as the model produces them, like Muse.
      var chatBody = {message:text};
      if(att) chatBody.attachment = att;
      var res = await fetchRetry('/api/chat-stream', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(chatBody)});
      if(res.status === 401){ window.location.href = '/signin'; return; }
      t.remove();
      var b = bubble('', 'pappu');
      var reader = res.body.getReader();
      var dec = new TextDecoder();
      var full = '';
      while(true){
        var r2 = await reader.read();
        if(r2.done) break;
        full += dec.decode(r2.value, {stream:true});
        b.textContent = full;
        thread.scrollTop = thread.scrollHeight;
      }
      if(!full) b.textContent = '(empty reply)';
      speak(full);
      return;
    }
    var res = await fetchRetry(r.path, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(r.body)});
    if(res.status === 401){ window.location.href = '/signin'; return; }
    var out = await res.text();
    t.remove();
    bubble(out || '(empty reply)', 'pappu');
    speak(out);
  }catch(e){
    t.remove();
    bubble('Sorry bro, connection ledu — laptop lo server run avuthunda chudu. Black window open unda, Tailscale ON unda, laptop sleep avvaleda chudu.', 'pappu');
  }
}
// Live connection check: green dot = server reachable, red = connection lost.
function ping(){
  fetch('/api/health').then(function(r){
    var d = document.getElementById('connDot');
    var t = document.getElementById('connText');
    if(r.ok){ d.classList.remove('off'); t.textContent = 'online'; }
    else { d.classList.add('off'); t.textContent = 'offline'; }
  }).catch(function(){
    var d = document.getElementById('connDot');
    var t = document.getElementById('connText');
    d.classList.add('off'); t.textContent = 'offline';
  });
}
setInterval(ping, 15000); ping();
function quick(cmd){ input.value = cmd; send(); }
function fill(text){ input.value = text; input.focus(); }
input.addEventListener('keydown', function(e){ if(e.key === 'Enter'){ e.preventDefault(); send(); } });
var rec = null;
var mediaRec = null;
var mediaChunks = [];
function toggleMic(){
  var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  var btn = document.getElementById('mic');
  if(SR){
    if(rec){ rec.stop(); rec = null; btn.classList.remove('live'); return; }
    rec = new SR();
    rec.lang = 'en-IN';
    rec.interimResults = true;
    rec.onresult = function(e){
      var interim = '', finalTxt = '';
      for(var i = e.resultIndex; i < e.results.length; i++){
        if(e.results[i].isFinal) finalTxt += e.results[i][0].transcript;
        else interim += e.results[i][0].transcript;
      }
      input.value = finalTxt || interim;
      if(finalTxt) send();
    };
    rec.onend = function(){ rec = null; btn.classList.remove('live'); };
    rec.onerror = function(){ rec = null; btn.classList.remove('live'); };
    btn.classList.add('live');
    try{ rec.start(); }catch(e){ btn.classList.remove('live'); }
    return;
  }
  // iOS Safari has no SpeechRecognition — record with MediaRecorder
  // and send the clip to the server, which transcribes it with
  // Groq Whisper (free, your saved Groq key).
  if(!window.MediaRecorder || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia){
    bubble('Voice input is not available in this browser — type your message instead.', 'pappu');
    return;
  }
  if(mediaRec && mediaRec.state === 'recording'){ mediaRec.stop(); return; }
  navigator.mediaDevices.getUserMedia({audio: true}).then(function(stream){
    var mime = '';
    ['audio/webm', 'audio/mp4', 'audio/ogg'].forEach(function(m){
      if(!mime && window.MediaRecorder.isTypeSupported && window.MediaRecorder.isTypeSupported(m)) mime = m;
    });
    mediaChunks = [];
    try{ mediaRec = mime ? new MediaRecorder(stream, {mimeType: mime}) : new MediaRecorder(stream); }
    catch(e){ bubble('Could not start the mic — check the microphone permission in Safari settings.', 'pappu'); return; }
    mediaRec.ondataavailable = function(e){ if(e.data && e.data.size) mediaChunks.push(e.data); };
    mediaRec.onstop = function(){
      try{ stream.getTracks().forEach(function(t){ t.stop(); }); }catch(e){}
      btn.classList.remove('live');
      var blob = new Blob(mediaChunks, {type: (mediaRec && mediaRec.mimeType) || mime || 'audio/webm'});
      mediaRec = null;
      if(!blob.size){ bubble('Nothing was recorded — try again.', 'pappu'); return; }
      var fd = new FormData();
      var ext = (blob.type.indexOf('mp4') > -1) ? 'voice.m4a' : (blob.type.indexOf('ogg') > -1) ? 'voice.ogg' : 'voice.webm';
      fd.append('audio', blob, ext);
      fetch('/api/listen', {method: 'POST', body: fd}).then(function(r){ return r.json(); }).then(function(d){
        if(d && d.text){ input.value = d.text; send(); }
        else bubble((d && d.error) || 'Voice input did not hear anything — try again.', 'pappu');
      }).catch(function(){ bubble('Voice input failed — check your connection and try again.', 'pappu'); });
    };
    mediaRec.start();
    btn.classList.add('live');
    bubble('Listening… tap the mic again to stop.', 'pappu');
  }).catch(function(){
    bubble('Microphone is blocked — allow it in Safari (aA → Website Settings → Microphone), then tap the mic again.', 'pappu');
  });
}
// If this browser can do neither live recognition nor recording,
// grey the mic out so it is never a dead button.
(function initMic(){
  var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  var ok = !!SR || (!!window.MediaRecorder && !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia));
  var btn = document.getElementById('mic');
  if(btn && !ok){ btn.style.opacity = '.35'; btn.title = 'Voice input is not available in this browser — type your message instead.'; }
  try{
    if('speechSynthesis' in window){
      speechSynthesis.getVoices();
      speechSynthesis.onvoiceschanged = function(){ speechSynthesis.getVoices(); };
    }
  }catch(e){}
})();
function openMenu(){ document.getElementById('menu').classList.add('open'); }
function closeMenu(){ document.getElementById('menu').classList.remove('open'); }
var curScreen = null;
function openScreen(name){
  closeMenu();
  stopBrowserPoll();
  document.querySelectorAll('.screen').forEach(function(s){ s.classList.remove('open'); });
  document.getElementById('scr-' + name).classList.add('open');
  curScreen = name;
  if(name === 'media') loadMedia();
  if(name === 'memory') loadMemory();
  if(name === 'ideas') loadIdeas();
  if(name === 'learn') loadLearnings();
  if(name === 'english') loadEnglish();
  if(name === 'wallet') loadWallet();
  if(name === 'goals') loadGoals();
  if(name === 'connect') loadConn();
  if(name === 'cloud') loadCloud();
  if(name === 'monitor') loadMonitor();
  if(name === 'browser') startBrowserPoll();
  if(name === 'admin') loadAdmin();
  if(name === 'settings') loadSettings();
}
function closeScreen(){
  stopBrowserPoll();
  document.querySelectorAll('.screen').forEach(function(s){ s.classList.remove('open'); });
  curScreen = null;
}
// Browser view (v36): Pappu's browser, live in the app — the page
// it is on, a screenshot per step, and what it is doing right now.
// Polls every 2 seconds while the screen is open; stops on close.
var browserTimer = null;
async function loadBrowser(){
  var d = await api('/api/browser/view');
  var s = document.getElementById('browserStatus');
  var u = document.getElementById('browserUrl');
  var img = document.getElementById('browserShot');
  var steps = document.getElementById('browserSteps');
  if(!d || d.error){ s.textContent = 'Could not load the browser view — ' + ((d && d.error) || 'try again'); return; }
  if(!d.browsing && !d.url){ s.textContent = 'Pappu is not browsing right now — ask it to open a site in chat, or type an address above and tap Go.'; u.textContent = ''; img.style.display = 'none'; steps.innerHTML = ''; return; }
  s.textContent = (d.action || 'Browsing') + (d.updated_at ? ' • ' + String(d.updated_at).slice(11, 19) : '');
  if(d.needs_verification){ s.textContent += ' — the site asked for a verification code. Tap the code box on the page, then type the code with the Type box below.'; }
  u.textContent = d.url || '';
  if(d.has_screenshot){ img.src = '/api/browser/screenshot?t=' + Date.now(); img.style.display = 'block'; }
  else img.style.display = 'none';
  if(d.steps && d.steps.length){
    var html = '<p class="note"><b>What Pappu did</b></p>';
    d.steps.slice().reverse().forEach(function(st){
      html += '<p class="note">' + String(st.time || '').slice(11, 19) + ' — ' + String(st.action || '').replace(/</g,'&lt;') + '</p>';
    });
    steps.innerHTML = html;
  }
}
function startBrowserPoll(){ loadBrowser(); if(browserTimer) clearInterval(browserTimer); browserTimer = setInterval(loadBrowser, 2000); }
function stopBrowserPoll(){ if(browserTimer){ clearInterval(browserTimer); browserTimer = null; } }
// Live browser takeover (v37): tap the screenshot to click the
// page, type into the focused field, go to an address, back, stop.
// One request at a time (browserBusy) so taps cannot pile up.
var browserBusy = false;
async function browserTap(ev){
  if(browserBusy) return;
  var img = document.getElementById('browserShot');
  if(!img || img.style.display === 'none') return;
  var r = img.getBoundingClientRect();
  if(!r.width || !r.height) return;
  var x = (ev.clientX - r.left) / r.width;
  var y = (ev.clientY - r.top) / r.height;
  browserBusy = true;
  var d = await api('/api/browser/tap', {x: x, y: y});
  browserBusy = false;
  var t = document.getElementById('browserTakeover');
  if(d && d.error){ t.textContent = d.error; return; }
  t.textContent = '';
  loadBrowser();
}
async function browserGo(){
  if(browserBusy) return;
  var u = document.getElementById('browserUrlBar').value.trim();
  if(!u) return;
  if(!/^https?:\/\//i.test(u)) u = 'https://' + u;
  browserBusy = true;
  var d = await api('/api/browser/go', {url: u});
  browserBusy = false;
  var t = document.getElementById('browserTakeover');
  if(d && d.error){ t.textContent = d.error; return; }
  t.textContent = '';
  loadBrowser();
}
async function browserType(){
  if(browserBusy) return;
  var box = document.getElementById('browserTypeBox');
  var t = box.value;
  if(!t) return;
  browserBusy = true;
  var d = await api('/api/browser/type', {text: t});
  browserBusy = false;
  var note = document.getElementById('browserTakeover');
  if(d && d.error){ note.textContent = d.error; return; }
  note.textContent = '';
  box.value = '';
  loadBrowser();
}
async function browserBack(){
  if(browserBusy) return;
  browserBusy = true;
  await api('/api/browser/back', {});
  browserBusy = false;
  loadBrowser();
}
async function browserStop(){
  if(browserBusy) return;
  browserBusy = true;
  await api('/api/browser/stop', {});
  browserBusy = false;
  loadBrowser();
}
function esc(s){ return (s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }
async function api(path, body, headers){
  var o = {method: body ? 'POST' : 'GET', headers: Object.assign({'Content-Type':'application/json'}, headers || {})};
  if(body) o.body = JSON.stringify(body);
  var r = await fetch(path, o);
  if(r.status === 401){ window.location.href = '/signin'; return {error: 'signed out'}; }
  var t = await r.text();
  try{ return JSON.parse(t); }catch(e){ return {error: t}; }
}
async function loadMedia(){
  var b = document.getElementById('mediaBody');
  b.innerHTML = 'Loading...';
  var d = await api('/api/media');
  if(!d.items || !d.items.length){ b.innerHTML = '<p class="note">Inka files levu bro — chat lo 📎 button tho photo/video attach cheyyi.</p>'; return; }
  b.innerHTML = d.items.map(function(f){
    var prev = f.kind === 'image' ? '<img src="' + f.url + '" style="width:56px;height:56px;object-fit:cover;border-radius:10px">' : (f.kind === 'video' ? '🎬' : '📄');
    return '<div class="row">' + prev + '<b>' + esc(f.name) + '<small>' + f.size + ' • ' + f.kind + '</small></b><a href="' + f.url + '" target="_blank">Open</a></div>';
  }).join('');
}
async function loadMemory(){
  var b = document.getElementById('memoryBody');
  b.innerHTML = 'Loading...';
  var d = await api('/api/memory');
  var h = '<div class="row"><b>Remembered chats<small>never deleted — unlimited storage</small></b><span class="pill">' + d.count + ' exchanges</span></div>';
  h += (d.recent || []).map(function(x){
    return '<div class="row"><b>' + esc(x.user) + '<small>' + esc(x.reply).slice(0, 120) + '</small></b></div>';
  }).join('');
  b.innerHTML = h || '<p class="note">Inka memory ledu — chat cheyyi, anni gurtupettukunta.</p>';
}
async function loadIdeas(){
  var b = document.getElementById('ideasBody');
  var d = await api('/api/ideas');
  b.innerHTML = (d.items || []).map(function(t, i){
    return '<div class="row"><b>' + esc(t) + '</b><button onclick="delIdea(' + i + ')">Delete</button></div>';
  }).join('') || '<p class="note">Inka ideas levu.</p>';
}
async function addIdea(){
  var v = document.getElementById('ideaText').value.trim();
  if(!v) return;
  await api('/api/ideas/add', {text: v});
  document.getElementById('ideaText').value = '';
  loadIdeas();
}
async function delIdea(i){ await api('/api/ideas/del', {index: i}); loadIdeas(); }
async function loadLearnings(){
  var b = document.getElementById('learnBody');
  var d = await api('/api/learnings');
  b.innerHTML = (d.items || []).map(function(it, i){
    var idx = (it.index !== undefined && it.index !== null) ? it.index : i;
    return '<div class="row"><b>' + esc(it.text) + '<small>' + esc(it.added_on || '') + '</small></b><button onclick="delLearning(' + idx + ')">Delete</button></div>';
  }).join('') || '<p class="note">Inka emi nerpinchaledu — chat lo "nerchuko: ..." ani cheppu.</p>';
}
async function addLearning(){
  var v = document.getElementById('learnText').value.trim();
  if(!v) return;
  var d = await api('/api/learnings/add', {text: v});
  if(d.error){ alert(d.error); return; }
  document.getElementById('learnText').value = '';
  loadLearnings();
}
async function delLearning(i){ await api('/api/learnings/del', {index: i}); loadLearnings(); }
var walletToken = null;
async function loadWallet(){
  var b = document.getElementById('walletBody');
  if(!walletToken){
    b.innerHTML = '<input class="inp" id="pinInput" type="password" inputmode="numeric" placeholder="4-digit PIN"><button class="go" onclick="unlockWallet()">Unlock wallet</button><p class="note">First time aithe kottha PIN set avuthundi. PIN screen lock mathrame — passwords ippudu encrypted ga save avuthayi, server lo kuda plaintext lo undavu.</p>';
    return;
  }
  var d = await api('/api/wallet/list', {}, {'X-Wallet-Token': walletToken});
  if(d.error){ walletToken = null; loadWallet(); return; }
  var h = '<input class="inp" id="wSite" placeholder="Site / App (e.g. LinkedIn)"><input class="inp" id="wUser" placeholder="Username / Email"><input class="inp" id="wPass" placeholder="Password" type="password"><button class="go" onclick="addLogin()">Save login</button><div style="margin-top:12px">';
  h += (d.items || []).map(function(it, i){
    // Encrypted store (v33): masked password + eye toggle + id.
    // Plaintext fallback (only when encryption is unavailable on
    // the server): the password itself, deleted by index.
    var pass = (it.masked !== undefined)
      ? '<span id="wp-' + it.id + '">' + esc(it.masked) + '</span>'
      : esc(it.password);
    var eye = (it.id !== undefined && it.id !== null)
      ? '<button onclick="toggleWalletLogin(' + it.id + ', this)">👁️</button>' : '';
    var del = (it.id !== undefined && it.id !== null)
      ? '<button onclick="delLogin(' + it.id + ')">Delete</button>'
      : '<button onclick="delLoginIdx(' + i + ')">Delete</button>';
    return '<div class="row"><b>' + esc(it.site) + '<small>' + esc(it.username) + ' • ' + pass + '</small></b>' + eye + del + '</div>';
  }).join('') || '<p class="note">Inka logins levu.</p>';
  b.innerHTML = h + '</div>';
}
async function unlockWallet(){
  var pin = document.getElementById('pinInput').value.trim();
  if(pin.length < 4){ alert('4-digit PIN ivvu bro'); return; }
  var d = await api('/api/wallet/unlock', {pin: pin});
  if(d.token){ walletToken = d.token; loadWallet(); }
  else alert('Wrong PIN bro');
}
async function addLogin(){
  var s = document.getElementById('wSite').value.trim();
  var u = document.getElementById('wUser').value.trim();
  var p = document.getElementById('wPass').value;
  if(!s || !u || !p) return;
  await api('/api/wallet/add', {site: s, username: u, password: p}, {'X-Wallet-Token': walletToken});
  loadWallet();
}
async function delLogin(id){ await api('/api/wallet/del', {id: id}, {'X-Wallet-Token': walletToken}); loadWallet(); }
async function delLoginIdx(i){ await api('/api/wallet/del', {index: i}, {'X-Wallet-Token': walletToken}); loadWallet(); }
// Eye toggle for one wallet login (v33): the password is fetched
// for the signed-in owner only and lives only in this page.
async function toggleWalletLogin(id, btn){
  var span = document.getElementById('wp-' + id);
  if(!span) return;
  if(span.dataset.shown){ span.textContent = '••••••••'; delete span.dataset.shown; btn.textContent = '👁️'; return; }
  var d = await api('/api/logins/reveal?id=' + id, null, {'X-Wallet-Token': walletToken});
  if(d && d.password){ span.textContent = d.password; span.dataset.shown = '1'; btn.textContent = '🙈'; }
}
async function loadGoals(){
  var b = document.getElementById('goalsBody');
  var d = await api('/api/goals');
  b.innerHTML = (d.items || []).map(function(g, i){
    return '<div class="row"><b>' + esc(g.title) + '<span class="bar"><i style="width:' + (g.progress || 0) + '%"></i></span></b><span class="pill">' + (g.progress || 0) + '%</span><button onclick="goalProg(' + i + ')">+10%</button><button onclick="delGoal(' + i + ')">✕</button></div>';
  }).join('') || '<p class="note">Inka goals levu.</p>';
}
async function addGoal(){
  var v = document.getElementById('goalTitle').value.trim();
  if(!v) return;
  await api('/api/goals/add', {title: v});
  document.getElementById('goalTitle').value = '';
  loadGoals();
}
async function goalProg(i){ await api('/api/goals/prog', {index: i}); loadGoals(); }
async function delGoal(i){ await api('/api/goals/del', {index: i}); loadGoals(); }
async function loadConn(){
  var b = document.getElementById('connBody');
  var d = await api('/api/connections');
  b.innerHTML = (d.items || []).map(function(c, i){
    return '<div class="row"><b>' + esc(c.platform) + '<small>' + esc(c.username) + '</small></b><a href="' + esc(c.url) + '" target="_blank">Open</a><button onclick="delConn(' + i + ')">✕</button></div>';
  }).join('') || '<p class="note">Inka connections levu.</p>';
}
async function addConn(){
  var p = document.getElementById('connPlatform').value;
  var u = document.getElementById('connUser').value.trim();
  var l = document.getElementById('connUrl').value.trim();
  if(!u) return;
  await api('/api/connections/add', {platform: p, username: u, url: l});
  document.getElementById('connUser').value = '';
  document.getElementById('connUrl').value = '';
  loadConn();
}
async function delConn(i){ await api('/api/connections/del', {index: i}); loadConn(); }
async function loadCloud(){
  var d = await api('/api/cloud');
  document.getElementById('cloudBody').innerHTML = '<div class="row"><b>Stored on this laptop<small>memory ' + d.memory + ' • ideas ' + d.ideas + ' • goals ' + d.goals + ' • logins ' + d.logins + ' • media files ' + d.media + '</small></b></div>';
}
function downloadBackup(){ window.open('/api/backup', '_blank'); }
async function loadMonitor(){
  var d = await api('/api/activity');
  document.getElementById('pauseBtn').textContent = d.paused ? '▶ Resume agent' : '⏸ Pause agent';
  document.getElementById('monitorBody').innerHTML = (d.items || []).map(function(a){
    return '<div class="row"><b>' + esc(a.text) + '<small>' + esc(a.ts) + '</small></b></div>';
  }).join('') || '<p class="note">Inka activity ledu.</p>';
}
async function loadAdmin(){
  var d = await api('/api/admin');
  var el = document.getElementById('adminBody');
  if(d.error){ el.innerHTML = '<p class="note">' + esc(d.error) + '</p>'; return; }
  if(!d.users || !d.users.length){ el.innerHTML = '<p class="note">No users yet.</p>'; return; }
  el.innerHTML = d.users.map(function(u){
    var provs = Object.keys(u.providers || {}).map(function(pid){
      var p = u.providers[pid];
      var st = p.connected ? (p.status + (p.masked ? ' ' + esc(p.masked) : '')) : 'not connected';
      return '<div class="row"><b>' + esc(pid) + '<small>' + esc(st) +
        ' &bull; calls ' + (p.calls || 0) + ' &bull; errors ' + (p.errors || 0) +
        (p.last_used ? ' &bull; last used ' + esc(p.last_used) : '') + '</small></b></div>';
    }).join('');
    var a = u.activity || {};
    var f = a.features || {};
    function fc(name){ var v = f[name] || {}; return (v.calls || 0) + (v.errors ? ' (' + v.errors + ' err)' : ''); }
    var act = '<div class="row"><b>Activity<small>signup ' + esc(a.signup_at || '—') +
      ' &bull; last active ' + esc(a.last_active_at || 'never') +
      ' &bull; active days ' + (a.active_days || 0) + '</small></b></div>' +
      '<div class="row"><b>Chats: ' + (a.total_chats || 0) + '<small>jobs ' + fc('jobs') +
      ' &bull; replies ' + fc('replies') + ' &bull; websites ' + fc('websites') +
      ' &bull; video plans ' + fc('videos') + ' &bull; auto-submits ' + fc('auto_submit') +
      '</small></b></div>';
    return '<h3 style="color:#a5f3fc;margin:14px 2px 6px;font-size:15px">' + esc(u.email) + '</h3>' + provs + act;
  }).join('');
}
async function togglePause(){
  var d = await api('/api/pause', {});
  loadMonitor();
}
setInterval(function(){ if(curScreen === 'monitor') loadMonitor(); }, 5000);
async function loadSettings(){
  var me = await api('/api/auth/me');
  if(me.email) document.getElementById('acctEmail').textContent = me.email;
  var p = await api('/api/profile');
  if(!p.error){
    document.getElementById('setName').value = p.name || '';
    document.getElementById('setCallName').value = p.call_name || '';
    document.getElementById('setRole').value = p.target_role || '';
    document.getElementById('setLoc').value = p.location || '';
    document.getElementById('setLang').value = p.language || 'English';
  }
  document.getElementById('profileStatus').textContent = '';
  var a = await api('/api/auto-submit');
  if(a && typeof a.on === 'boolean') document.getElementById('setAutoSubmit').checked = a.on;
  await refreshKeyStatus();
  await loadLogins();
  await loadGoogle();
  await loadJobs();
  await loadGmailLogin();
}
async function setAutoSubmit(){
  var on = document.getElementById('setAutoSubmit').checked;
  var d = await api('/api/auto-submit', {on: on});
  var s = document.getElementById('autoSubmitStatus');
  if(d && typeof d.on === 'boolean'){
    document.getElementById('setAutoSubmit').checked = d.on;
    s.textContent = d.on ? 'Auto-submit ON — Pappu can submit jobs that pass every check.' : 'Auto-submit OFF.';
  } else s.textContent = 'Could not save — ' + ((d && d.error) || 'try again');
}
async function refreshKeyStatus(){
  var k = await api('/api/keys');
  function st(f){
    var v = k[f];
    return (v && v.set) ? ('✅ saved ' + v.masked) : '❌ not set';
  }
  document.getElementById('keysStatus').textContent =
    'Gemini: ' + st('gemini') + '  •  Groq: ' + st('groq') +
    '  •  OpenRouter: ' + st('openrouter') + '  •  NVIDIA: ' + st('nvidia') +
    '  •  Mistral: ' + st('mistral') + '  •  SambaNova: ' + st('sambanova') +
    '  •  Hugging Face: ' + st('huggingface') +
    '  •  Cloudflare: ' + st('cloudflare_token') +
    ' / account ' + st('cloudflare_account_id');
  // Show the saved state right in each field, so a saved key never
  // looks lost: the placeholder carries the masked value.
  var labels = {setGemini:['gemini','Gemini API key'], setGroq:['groq','Groq API key'],
    setOpenRouter:['openrouter','OpenRouter API key'], setNvidia:['nvidia','NVIDIA API key'],
    setMistral:['mistral','Mistral API key'], setSambaNova:['sambanova','SambaNova API key'],
    setHF:['huggingface','Hugging Face token'], setCloudflareToken:['cloudflare_token','Cloudflare API token'],
    setCloudflareAccount:['cloudflare_account_id','Cloudflare account ID']};
  Object.keys(labels).forEach(function(id){
    var el = document.getElementById(id);
    if(!el || el.type !== 'password' || el.value) return;
    var v = k[labels[id][0]];
    el.placeholder = (v && v.set) ? ('✅ saved ' + v.masked) : labels[id][1];
  });
}
// Eye toggle: show this provider's saved key in its field (tap again
// to hide it). The key is fetched for the signed-in owner only and
// lives only in this page — it is never sent anywhere else.
async function toggleKey(pid, btn){
  var map = {gemini:'setGemini', groq:'setGroq', openrouter:'setOpenRouter',
    nvidia:'setNvidia', mistral:'setMistral', sambanova:'setSambaNova',
    huggingface:'setHF', cloudflare_token:'setCloudflareToken',
    cloudflare_account_id:'setCloudflareAccount'};
  var el = document.getElementById(map[pid]);
  if(!el) return;
  if(el.type === 'text'){
    el.value = ''; el.type = 'password'; btn.textContent = '👁️';
    refreshKeyStatus();
    return;
  }
  var d = await api('/api/keys/reveal?provider=' + encodeURIComponent(pid));
  if(d && d.key){
    el.value = d.key; el.type = 'text'; btn.textContent = '🙈';
  } else {
    document.getElementById('keysStatus').textContent =
      'No key saved for ' + pid + ' yet — paste one above and tap Save keys.';
  }
}
// Test button (v34): send one tiny "hi" through ONLY this provider
// and show ✅ working or ❌ + the short reason. The key is never
// shown or sent anywhere by this — the server uses the saved key
// for this one call only.
async function testKey(pid, btn){
  var s = document.getElementById('keysStatus');
  btn.disabled = true;
  var old = btn.textContent; btn.textContent = '…';
  var d = await api('/api/keys/test', {provider: pid});
  btn.disabled = false; btn.textContent = old;
  if(d && d.ok){
    s.textContent = (d.name || pid) + ': ✅ working' +
      (d.reply ? ' — "' + d.reply + '"' : '') + '.';
  } else {
    s.textContent = (d && d.name ? d.name + ': ' : '') + '❌ ' +
      ((d && d.error) || 'test failed — try again');
  }
}
// Learn English (v32): one short lesson a day + sentence practice,
// taught from the language the user speaks.
async function loadEnglish(){
  var d = await api('/api/english');
  var box = document.getElementById('engLesson');
  if(!d || d.error){ box.textContent = 'Could not load — ' + ((d && d.error) || 'try again'); return; }
  document.getElementById('engLang').value = d.language || 'Telugu';
  document.getElementById('engStreak').textContent = '🔥 Streak: ' + d.streak + ' days • ' + d.lessons_done + ' lessons done' + (d.today_done ? ' • today done ✓' : '');
  var l = await api('/api/english/lesson');
  if(!l || l.error){ box.textContent = 'Could not load the lesson — ' + ((l && l.error) || 'try again'); return; }
  box.textContent = l.lesson || '';
  document.getElementById('engLessonNote').textContent = l.offline ? 'Offline starter lesson — add a free key in Settings for a fresh lesson every day.' : '';
}
async function setEnglishLang(){
  var v = document.getElementById('engLang').value;
  var d = await api('/api/english/language', {language: v});
  var s = document.getElementById('engLangStatus');
  if(d && d.ok){ s.textContent = 'Language saved: ' + d.language + '.'; loadEnglish(); }
  else s.textContent = 'Could not save — ' + ((d && d.error) || 'try again');
}
async function checkEnglish(){
  var v = document.getElementById('engSentence').value;
  var fb = document.getElementById('engFeedback');
  fb.style.display = 'block'; fb.textContent = 'Checking...';
  var d = await api('/api/english/practice', {sentence: v});
  fb.textContent = (d && d.feedback) ? d.feedback : ('Could not check — ' + ((d && d.error) || 'try again'));
}
async function doneEnglishLesson(){
  var d = await api('/api/english/done', {});
  if(d && d.ok){
    document.getElementById('engLessonNote').textContent = 'Done! 🔥 Streak: ' + d.streak + ' days.';
    loadEnglish();
  }
}
async function saveProfile(){
  var d = await api('/api/profile', {
    name: document.getElementById('setName').value,
    call_name: document.getElementById('setCallName').value,
    target_role: document.getElementById('setRole').value,
    location: document.getElementById('setLoc').value,
    language: document.getElementById('setLang').value});
  var s = document.getElementById('profileStatus');
  s.textContent = d.ok ? 'Saved.' : ('Could not save — ' + (d.error || 'try again'));
}
async function saveKeys(){
  var fields = [['setGemini', 'gemini_key'], ['setGroq', 'groq_key'],
    ['setOpenRouter', 'openrouter_key'], ['setNvidia', 'nvidia_key'],
    ['setMistral', 'mistral_key'], ['setSambaNova', 'sambanova_key'],
    ['setHF', 'hf_key'], ['setCloudflareToken', 'cloudflare_token'],
    ['setCloudflareAccount', 'cloudflare_account_id']];
  var body = {};
  var any = false;
  fields.forEach(function(f){
    var v = document.getElementById(f[0]).value.trim();
    if(v){ body[f[1]] = v; any = true; }
  });
  var s = document.getElementById('keysStatus');
  if(!any){ s.textContent = 'Paste a key first.'; return; }
  var d = await api('/api/keys', body);
  if(d.ok){
    // Only clear the fields once the server confirmed the save —
    // on a failed save the pasted keys stay put so they can be
    // checked and retried instead of vanishing. Also reset any open
    // eye toggles back to hidden.
    fields.forEach(function(f){
      var el = document.getElementById(f[0]);
      el.value = ''; el.type = 'password';
    });
    document.querySelectorAll('.keyEye').forEach(function(b){ b.textContent = '👁️'; });
    await refreshKeyStatus(); s.textContent += ' — saved.';
  }
  else s.textContent = 'Could not save keys — ' + (d.error || 'try again') + ' (your pasted keys are still in the fields above — check them and tap Save keys again)';
}
// Saved Logins (v33): same vault as the Password Wallet screen,
// encrypted on the server. Passwords show masked; the eye toggle
// reveals one login's password for the signed-in owner only.
async function loadLogins(){
  var b = document.getElementById('loginsBody');
  var d = await api('/api/logins');
  if(!d || d.error){ b.innerHTML = '<p class="note">Could not load logins — ' + ((d && d.error) || 'try again') + '</p>'; return; }
  b.innerHTML = (d.items || []).map(function(it){
    return '<div class="row"><b>' + esc(it.site) + '<small>' + esc(it.username) + ' • <span id="lp-' + it.id + '">' + esc(it.masked) + '</span></small></b><button onclick="toggleSavedLogin(' + it.id + ', this)">👁️</button><button onclick="delSavedLogin(' + it.id + ')">Delete</button></div>';
  }).join('') || '<p class="note">Inka logins levu.</p>';
}
async function saveLogin(){
  var s = document.getElementById('setLoginSite').value.trim();
  var u = document.getElementById('setLoginUser').value.trim();
  var p = document.getElementById('setLoginPass').value;
  var st = document.getElementById('loginsStatus');
  if(!s || !u || !p){ st.textContent = 'Site, username and password — all three needed.'; return; }
  var d = await api('/api/logins', {site: s, username: u, password: p});
  if(d && d.ok){
    document.getElementById('setLoginSite').value = '';
    document.getElementById('setLoginUser').value = '';
    document.getElementById('setLoginPass').value = '';
    st.textContent = 'Saved.';
    loadLogins();
  } else st.textContent = 'Could not save — ' + ((d && d.error) || 'try again');
}
async function toggleSavedLogin(id, btn){
  var span = document.getElementById('lp-' + id);
  if(!span) return;
  if(span.dataset.shown){ span.textContent = '••••••••'; delete span.dataset.shown; btn.textContent = '👁️'; return; }
  var d = await api('/api/logins/reveal?id=' + id);
  if(d && d.password){ span.textContent = d.password; span.dataset.shown = '1'; btn.textContent = '🙈'; }
}
async function delSavedLogin(id){
  await api('/api/logins/delete', {id: id});
  loadLogins();
}
// Google (v35): one Connect links Gmail + Calendar + Drive
// (read-only). Status shows which of the three are covered.
// After a Connect redirect back from Google (?google=connected),
// show the result once and clean the URL.
async function loadGoogle(){
  var s = document.getElementById('googleStatus');
  if(!s) return;
  var d = await api('/api/google/status');
  if(!d || d.error){ s.textContent = 'Could not load Google status — ' + ((d && d.error) || 'try again'); return; }
  if(d.connected){
    var parts = [];
    if(d.gmail) parts.push('Gmail');
    if(d.calendar) parts.push('Calendar');
    if(d.drive) parts.push('Drive');
    s.textContent = '✅ Connected: ' + (d.email || '') + ' — ' + (parts.join(', ') || 'Google') + ' ready.';
  } else {
    s.textContent = 'Not connected — tap Connect Google to link Gmail, Calendar and Drive (read-only).';
  }
  try{
    var q = new URLSearchParams(location.search);
    if(q.get('google') === 'connected') s.textContent = '✅ Google connected — Gmail, Calendar and Drive are ready.';
    if(q.get('google')) history.replaceState({}, '', '/');
  }catch(e){}
}
function connectGoogle(){ window.location.href = '/api/google/connect'; }
async function disconnectGoogle(){
  var s = document.getElementById('googleStatus');
  var d = await api('/api/google/disconnect', {});
  if(d && d.ok){ await loadGoogle(); }
  else if(s) s.textContent = 'Could not disconnect — ' + ((d && d.error) || 'try again');
}
// Jobs (v36): LinkedIn status, daily cap, applications log.
// The user talks in chat to apply — this screen only shows
// what happened and the few settings that need a number.
async function loadJobs(){
  var s = document.getElementById('linkedinStatus');
  var d = await api('/api/linkedin/status');
  if(!d || d.error){ s.textContent = 'Jobs status could not load — ' + ((d && d.error) || 'try again'); return; }
  s.textContent = (d.linkedin_login_saved ? '✅ LinkedIn login saved' + (d.linkedin_username ? ' (' + d.linkedin_username + ')' : '') : 'LinkedIn login not saved — save it in Saved Logins above to apply on LinkedIn.') +
    '  •  Today: ' + d.today_submitted + ' submitted (cap ' + d.daily_cap + ').' +
    '  •  Auto-apply is ' + (d.auto_apply_on ? 'ON' : 'OFF') + '.';
  var cap = document.getElementById('setDailyCap');
  if(cap && !cap.value) cap.value = d.daily_cap;
  var log = document.getElementById('jobsLog');
  var l = await api('/api/linkedin/log');
  if(!l || l.error){ log.textContent = ''; return; }
  if(!l.entries || !l.entries.length){ log.innerHTML = '<p class="note">No applications yet.</p>'; return; }
  var html = '<p class="note"><b>Recent applications</b></p>';
  l.entries.forEach(function(e){
    var t = (e.title || 'Role') + ' — ' + (e.company || '');
    var st = e.status || '';
    var note = e.note || e.confirmation || '';
    html += '<p class="note">' + String(t).replace(/</g,'&lt;') + ' — <b>' + st + '</b>' + (note ? ' — ' + String(note).replace(/</g,'&lt;').slice(0,120) : '') + '</p>';
  });
  log.innerHTML = html;
}
async function setDailyCap(){
  var v = parseInt(document.getElementById('setDailyCap').value, 10);
  var s = document.getElementById('capStatus');
  var d = await api('/api/linkedin/cap', {cap: v});
  if(d && d.ok){ s.textContent = 'Daily cap saved: ' + d.cap + ' applications a day.'; loadJobs(); }
  else s.textContent = 'Could not save — ' + ((d && d.error) || 'try again');
}
// Gmail login (v36): the simple Gmail sign-in — email + password,
// encrypted like Saved Logins, eye toggle to view, Sign in now
// to connect straight away. A Google security check comes back
// as a plain message for the user to finish themselves.
async function loadGmailLogin(){
  var s = document.getElementById('gmailLoginStatus');
  var d = await api('/api/gmail-login');
  if(!d || d.error){ s.textContent = 'Could not load Gmail login status — ' + ((d && d.error) || 'try again'); return; }
  window._gmailLoginId = d.login_id || null;
  if(d.saved){
    s.textContent = '✅ Gmail login saved for ' + d.email + ' — Pappu can sign in and read your mail.';
    var el = document.getElementById('setGmailEmail');
    if(el && !el.value) el.value = d.email;
    var p = document.getElementById('setGmailPass');
    if(p && !p.value) p.placeholder = '✅ saved ••••••••';
  } else {
    s.textContent = 'Not saved yet — enter your Gmail email + password above, or use Connect Google instead.';
  }
}
async function saveGmailLogin(){
  var e = document.getElementById('setGmailEmail').value;
  var p = document.getElementById('setGmailPass').value;
  var s = document.getElementById('gmailLoginStatus');
  var d = await api('/api/gmail-login', {email: e, password: p});
  if(d && d.ok){ s.textContent = '✅ Gmail login saved for ' + d.email + '.'; document.getElementById('setGmailPass').value = ''; loadGmailLogin(); }
  else s.textContent = 'Could not save — ' + ((d && d.error) || 'try again');
}
async function signInGmail(){
  var s = document.getElementById('gmailLoginStatus');
  s.textContent = 'Signing in to Gmail… (this can take a few seconds)';
  var d = await api('/api/gmail-login/signin', {});
  if(d && d.ok){ s.textContent = '✅ Signed in to Gmail — mail and OTP codes are ready.'; }
  else if(d && d.needs_verification){ s.textContent = '⚠️ Google asked for a security check — finish it in your browser once, then tap Sign in now again.'; }
  else s.textContent = 'Could not sign in — ' + ((d && d.error) || 'try again');
}
async function toggleGmailPass(btn){
  var el = document.getElementById('setGmailPass');
  if(el.type === 'text'){ el.value = ''; el.type = 'password'; btn.textContent = '👁️'; loadGmailLogin(); return; }
  if(window._gmailLoginId){
    var d = await api('/api/logins/reveal?id=' + window._gmailLoginId);
    if(d && d.password){ el.value = d.password; el.type = 'text'; btn.textContent = '🙈'; return; }
  }
  el.type = 'text'; btn.textContent = '🙈';
}
async function deleteGmailLogin(){
  var d = await api('/api/gmail-login/delete', {});
  if(d && d.ok){ document.getElementById('setGmailPass').value = ''; document.getElementById('setGmailPass').placeholder = 'Gmail password'; loadGmailLogin(); }
  else document.getElementById('gmailLoginStatus').textContent = 'Could not remove — ' + ((d && d.error) || 'try again');
}
async function signOut(){
  try{ await fetch('/api/auth/signout', {method:'POST'}); }catch(e){}
  window.location.href = '/signin';
}
// If the session expired while this page was open, go to sign-in.
(async function(){ try{ var r = await fetch('/api/auth/me'); if(!r.ok) window.location.href = '/signin'; }catch(e){} })();
// After a Google Connect redirect back (?google=connected), open
// Settings so the result shows right away.
(function(){ try{ if(new URLSearchParams(location.search).get('google')) openScreen('settings'); }catch(e){} })();
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    # ------------------------------------------------------------ helpers
    def _send(self, text, code=200, ctype="text/html", extra_headers=None):
        data = text.encode() if isinstance(text, str) else text
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, obj, code=200, extra_headers=None):
        self._send(json.dumps(obj), code, "application/json", extra_headers)

    def _unauthorized(self):
        self._send_json({"error": "not signed in — sign in first"},
                        401)

    def _get_cookie(self, name):
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            part = part.strip()
            if part.startswith(name + "="):
                return part[len(name) + 1:]
        return ""

    def _current_ctx(self):
        """UserContext for the session cookie, or None when there is
        no valid session. Never raises."""
        try:
            token = self._get_cookie(COOKIE_NAME)
            user = get_user_by_token(token) if token else None
            if not user:
                return None
            return build_context(user)
        except Exception:
            return None

    def _require_auth(self):
        """UserContext, or sends 401 JSON and returns None."""
        ctx = self._current_ctx()
        if ctx is None:
            self._unauthorized()
            return None
        return ctx

    def _send_stream(self, gen):
        """Write generator chunks as they arrive (no Content-Length,
        connection closes at the end) so the phone shows words as the
        model produces them, like Muse's chat."""
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        # v30.2: tell proxies (Railway's included) not to buffer the
        # stream — words must reach the phone as they arrive, not
        # only when the whole reply is done.
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            for chunk in gen:
                if chunk:
                    self.wfile.write(chunk.encode())
                    self.wfile.flush()
        except AgentError as e:
            self.wfile.write(f"\n[Error: {e}]".encode())
            self.wfile.flush()
        except Exception as e:
            self.wfile.write(f"\n[Error: {e}]".encode())
            self.wfile.flush()

    def _handle_upload(self, ctx):
        """Raw file upload, streamed to disk in chunks so even a 1 GB
        file never sits whole in memory. The phone sends the raw bytes
        with X-Filename / X-Content-Type headers; progress is shown by
        the client's upload-progress events. Lands in the signed-in
        user's own uploads/ folder."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_UPLOAD_BYTES:
            return self._send("File too big (max 1 GB) or empty",
                              400, "text/plain")
        filename = self.headers.get("X-Filename", "file")
        mime = (self.headers.get("X-Content-Type", "")
                or mimetypes.guess_type(filename)[0]
                or "application/octet-stream")
        fpath, saved, url = _upload_path(filename, ctx)
        try:
            remaining = length
            with open(fpath, "wb") as f:
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    f.write(chunk)
                    remaining -= len(chunk)
            if remaining > 0:
                raise IOError("upload cut off")
        except Exception as e:
            try:
                os.remove(fpath)
            except OSError:
                pass
            return self._send(f"Upload failed: {e}", 500, "text/plain")
        size = os.path.getsize(fpath)
        kind = ("image" if mime.startswith("image/")
                else "video" if mime.startswith("video/") else "file")
        log_action(f"Uploaded {saved} ({_fmt_size(size)})", ctx)
        self._send(json.dumps({"name": saved, "url": url, "size": size,
                               "kind": kind, "mime": mime}),
                   200, "application/json")

    def _handle_listen(self, ctx):
        """Voice input (v36): the phone records with MediaRecorder
        (iOS Safari has no SpeechRecognition) and posts the audio
        as multipart/form-data (field "audio"). Transcribed with
        Groq Whisper on the user's own saved Groq key (tts.py).
        The audio is transcribed and dropped — never stored, never
        logged. Max 5 MB / ~1 minute of speech. Returns
        {"ok": true, "text": ...} or {"error": ...} with a plain
        message (no key? -> add the free Groq key in Settings)."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > 5 * 1024 * 1024:
            return self._send_json(
                {"error": "No audio, or the clip is too long "
                          "(keep it under a minute)."}, 400)
        ctype = self.headers.get("Content-Type", "") or ""
        if "multipart/form-data" not in ctype:
            return self._send_json(
                {"error": "Voice input needs the audio file."}, 400)
        boundary = None
        for part in ctype.split(";"):
            part = part.strip()
            if part.startswith("boundary="):
                boundary = part.split("=", 1)[1].strip().strip('"')
        if not boundary:
            return self._send_json(
                {"error": "Voice input needs the audio file."}, 400)
        raw = self.rfile.read(length)
        data, filename = None, "voice.webm"
        sep = ("--" + boundary).encode()
        for chunk in raw.split(sep):
            if b'name="audio"' not in chunk:
                continue
            head, _, body = chunk.partition(b"\r\n\r\n")
            if not body:
                continue
            m = re.search(rb'filename="([^"]*)"', head)
            if m:
                filename = m.group(1).decode("utf-8", "ignore") \
                    or "voice.webm"
            data = body
            if data.endswith(b"\r\n"):
                data = data[:-2]
            break
        if not data:
            return self._send_json(
                {"error": "No audio was recorded — try again."}, 400)
        try:
            from tts import transcribe_audio, TranscribeError
            text = transcribe_audio(data, filename, ctx)
        except TranscribeError as e:
            return self._send_json({"error": str(e)}, 400)
        except Exception as e:
            return self._send_json(
                {"error": f"Voice input failed: {e}"}, 502)
        return self._send_json({"ok": True, "text": text or ""})

    # ---------------------------------------------------------------- GET
    def do_GET(self):
        p = urlparse(self.path).path
        # --- Public (no sign-in): TWA / PWA files. Play's verifier and
        # browsers fetch these without a session, so they stay open.
        if p == "/.well-known/assetlinks.json":
            fpath = os.path.join(app_dir(), "assetlinks.json")
            if not os.path.isfile(fpath):
                return self._send("assetlinks.json not installed yet",
                                  404, "text/plain")
            with open(fpath, "rb") as f:
                data = f.read()
            return self._send(data, 200, "application/json")
        if p == "/manifest.json":
            manifest = {"name": "Pappu", "short_name": "Pappu",
                        "start_url": "/", "display": "standalone"}
            for icon_name in ("icon-512.png", "pappu-512.png"):
                if os.path.isfile(os.path.join(app_dir(), icon_name)):
                    manifest["icons"] = [
                        {"src": f"/{icon_name}", "sizes": "512x512",
                         "type": "image/png"}]
                    break
            return self._send_json(manifest)
        if p.startswith("/uploads/"):
            # Served only to the signed-in owner of the file.
            ctx = self._require_auth()
            if ctx is None:
                return
            name = os.path.basename(p[len("/uploads/"):])
            fpath = os.path.join(str(_upload_dir(ctx)), name)
            if not name or not os.path.isfile(fpath):
                return self._send("Not found", 404, "text/plain")
            ctype, _ = mimetypes.guess_type(fpath)
            with open(fpath, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        # --- Public: the sign-in / sign-up page. Already signed in?
        # Send them straight to the chat instead.
        if p in ("/signin", "/signin.html"):
            if self._current_ctx() is not None:
                self.send_response(302)
                self.send_header("Location", "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return self._send(AUTH_PAGE)
        # --- Everything below needs a signed-in user.
        if p in ("/", "/index.html"):
            ctx = self._current_ctx()
            if ctx is None:
                # No session: send the browser to the sign-in screen
                # (built by the UI step; /signin is its route).
                self.send_response(302)
                self.send_header("Location", "/signin")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return self._send(PAGE)
        ctx = self._require_auth()
        if ctx is None:
            return
        if p == "/api/health":
            self._send_json({"ok": True})
        elif p == "/api/auth/me":
            self._send_json({"logged_in": True, "email": ctx.email,
                             "name": ctx.display_name})
        elif p == "/api/profile":
            # The editable profile fields the Settings screen shows.
            # (Full profile.json is never sent — it holds far more.)
            job_hunt = ctx.profile.get("job_hunt")
            if not isinstance(job_hunt, dict):
                job_hunt = {}
            self._send_json({
                "name": ctx.profile.get("name", ""),
                "call_name": ctx.profile.get("call_name", ""),
                "target_role": job_hunt.get("target_role", ""),
                "location": ctx.profile.get("location", ""),
                "language": ctx.profile.get("language", "English"),
            })
        elif p == "/api/keys/reveal":
            # Eye toggle: return this signed-in user's OWN saved key
            # for one provider, so Settings can show it in the field.
            # Only the owner ever sees it — never another user, never
            # the Admin view, never a log. Unknown provider or no key
            # saved → 400, no value.
            prov = parse_qs(urlparse(self.path).query).get(
                "provider", [""])[0]
            try:
                keys = get_user_keys(ctx.user_id)
            except KeyStoreError as e:
                return self._send_json({"error": str(e)}, 503)
            if prov not in keys or not keys.get(prov):
                return self._send_json(
                    {"error": "No key saved for that provider."}, 400)
            self._send_json({"key": keys[prov]})
        elif p == "/api/keys":
            try:
                self._send_json(get_masked_keys(ctx.user_id))
            except KeyStoreError as e:
                self._send_json({"error": str(e)}, 503)
        elif p == "/api/logins":
            # Saved Logins (v33): this user's logins, password
            # masked. Never another user's, never full passwords.
            try:
                self._send_json({"items": list_logins(ctx.user_id)})
            except KeyStoreError as e:
                self._send_json({"error": str(e)}, 503)
        elif p == "/api/logins/reveal":
            # Eye toggle: return this signed-in user's OWN saved
            # password for one login, so Settings / the wallet can
            # show it. Only the owner ever sees it — never another
            # user, never the Admin view, never a log. Unknown id
            # or another user's id → 404, no value.
            try:
                login_id = int(parse_qs(
                    urlparse(self.path).query).get("id", [""])[0])
            except (TypeError, ValueError):
                return self._send_json({"error": "Bad login id."}, 400)
            try:
                item = reveal_login(ctx.user_id, login_id)
            except KeyStoreError as e:
                return self._send_json({"error": str(e)}, 503)
            if item is None:
                return self._send_json({"error": "No such login."}, 404)
            self._send_json(item)
        elif p in ("/api/google/connect", "/api/gmail/connect"):
            # Google OAuth start (v35): send the browser to Google's
            # sign-in. When the server has no OAuth client yet, show
            # the plain setup message instead of crashing.
            try:
                url = build_auth_url(ctx.user_id)
            except GoogleNotConfigured as e:
                return self._send(
                    _google_error_page(str(e)), 200, "text/html")
            except KeyStoreError as e:
                return self._send(
                    _google_error_page(str(e)), 200, "text/html")
            self.send_response(302)
            self.send_header("Location", url)
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif p in ("/api/google/callback", "/api/gmail/callback"):
            # Google OAuth callback (v35): Google redirects here
            # after the user signs in. The state token must match
            # this signed-in user; the code is swapped for tokens
            # and stored encrypted; then back to the app.
            q = parse_qs(urlparse(self.path).query)
            if q.get("error", [""])[0]:
                return self._send(_google_error_page(
                    "Google sign-in was cancelled or refused: "
                    + q.get("error", [""])[0]), 200, "text/html")
            code = q.get("code", [""])[0]
            state = q.get("state", [""])[0]
            if not code or not consume_state(state, ctx.user_id):
                return self._send(_google_error_page(
                    "This Google sign-in link expired or was already "
                    "used — tap Connect Google in Settings and try "
                    "again."), 200, "text/html")
            try:
                tokens = exchange_code_for_tokens(code)
                email = get_profile_email(tokens["access_token"])
                save_google_tokens(ctx.user_id, tokens, email)
            except GoogleNotConfigured as e:
                return self._send(
                    _google_error_page(str(e)), 200, "text/html")
            except KeyStoreError as e:
                return self._send(
                    _google_error_page(str(e)), 200, "text/html")
            except GoogleError as e:
                return self._send(
                    _google_error_page(str(e)), 200, "text/html")
            except Exception as e:
                return self._send(
                    _google_error_page(f"Google sign-in failed: {e}"),
                    200, "text/html")
            self.send_response(302)
            self.send_header("Location", "/?google=connected")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif p in ("/api/google/status", "/api/gmail/status"):
            # Google connection status for Settings: connected?
            # which Google account? which of Gmail / Calendar /
            # Drive are covered? Never any token value.
            try:
                self._send_json(get_google_status(ctx.user_id))
            except KeyStoreError as e:
                self._send_json({"error": str(e)}, 503)
        elif p == "/api/english":
            import learn_english
            self._send_json(learn_english.get_state(ctx.user_id))
        elif p == "/api/english/lesson":
            import learn_english
            self._send_json(learn_english.today_lesson(ctx.user_id, ctx))
        elif p == "/api/media":
            items = []
            try:
                upload_dir = _upload_dir(ctx)
                for name in sorted(os.listdir(upload_dir), reverse=True):
                    fpath = os.path.join(str(upload_dir), name)
                    if not os.path.isfile(fpath):
                        continue
                    mime = mimetypes.guess_type(fpath)[0] or ""
                    kind = ("image" if mime.startswith("image/")
                            else "video" if mime.startswith("video/")
                            else "file")
                    size = os.path.getsize(fpath)
                    items.append({"name": name, "url": f"/uploads/{name}",
                                  "size": _fmt_size(size), "kind": kind})
            except OSError:
                pass
            self._send_json({"items": items})
        elif p == "/api/memory":
            try:
                from memory import _load_exchanges, count_exchanges
                pairs = _load_exchanges(max_pairs=10, ctx=ctx)
                total = count_exchanges(ctx)
            except Exception:
                pairs = []
                total = 0
            recent = [{"user": u, "reply": r}
                      for u, r in pairs[-10:]][::-1]
            self._send_json({"count": total, "recent": recent})
        elif p == "/api/cloud":
            try:
                from memory import count_learnings
                n_learn = count_learnings(ctx)
            except Exception:
                n_learn = 0
            self._send_json({
                "memory": _count_lines("memory.jsonl", ctx) // 2,
                "ideas": len(_load_list("ideas.json", ctx)),
                "goals": len(_load_list("goals.json", ctx)),
                "learnings": n_learn,
                "logins": _count_logins(ctx),
                "media": len(os.listdir(_upload_dir(ctx)))
                         if os.path.isdir(_upload_dir(ctx)) else 0,
            })
        elif p == "/api/ideas":
            self._send_json({"items": _load_list("ideas.json", ctx)})
        elif p == "/api/learnings":
            try:
                from memory import load_learnings_tail
                # Most recent 200, each with its TRUE index in the full
                # file — the screen never loads the whole file, and
                # Delete still removes the right item.
                items = load_learnings_tail(200, ctx)
            except Exception:
                items = []
            self._send_json({"items": items})
        elif p == "/api/goals":
            self._send_json({"items": _load_list("goals.json", ctx)})
        elif p == "/api/connections":
            self._send_json({"items": _load_list("connections.json", ctx)})
        elif p == "/api/activity":
            items = []
            try:
                from memory import tail_jsonl_lines
                lines = tail_jsonl_lines(_data_path("activity.jsonl", ctx), 30)
                items = [json.loads(line) for line in lines]
            except (OSError, ValueError):
                pass
            self._send_json({"items": items[::-1],
                             "paused": _is_paused(ctx)})
        elif p == "/api/clown":
            profile = ctx.profile
            self._send_json({"on": bool(profile.get("clown_mode"))})
        elif p == "/api/admin":
            # Owner admin view (v30, read-only status). Disabled when
            # PAPPU_OWNER_EMAIL is unset (fail closed); anyone else
            # gets 403. The payload has NO key values and NO message
            # contents — masked last-4s, counts and timestamps only.
            from admin import admin_enabled, get_admin_overview, is_owner
            if not admin_enabled():
                return self._send_json(
                    {"error": "Admin view is disabled — the server "
                              "owner has not set PAPPU_OWNER_EMAIL."}, 403)
            if not is_owner(ctx):
                return self._send_json(
                    {"error": "Admin view is for the owner only."}, 403)
            try:
                self._send_json(get_admin_overview())
            except Exception as e:
                self._send_json({"error": f"Admin view failed: {e}"}, 500)
        elif p == "/api/auto-submit":
            # Per-user auto-submit toggle state (v30). Missing key
            # means OFF. Never another user's state, never the owner's.
            self._send_json({"on": _auto_submit_state(ctx)})
        elif p == "/api/linkedin/status":
            # Jobs status for Settings → Jobs (v36): LinkedIn login
            # saved? auto-apply on? daily cap? today's counts?
            # Never any password value.
            from linkedin_apply import linkedin_status
            self._send_json(linkedin_status(ctx))
        elif p == "/api/linkedin/log":
            # This user's application log, newest first (v36).
            from auto_submit import read_log_entries
            entries = read_log_entries(ctx)
            self._send_json({"entries": entries[-20:][::-1],
                             "total": len(entries)})
        elif p == "/api/gmail-login":
            # Gmail login status (v36): saved? which address?
            # Never any password value.
            from gmail_browser import gmail_login_status
            self._send_json(gmail_login_status(ctx.user_id))
        elif p == "/api/browser/view":
            # Visible Browser view (v36): what Pappu's browser is
            # doing right now — URL, title, action, last steps.
            # Never any password or form content.
            from browser_tools import browser_view_state
            self._send_json(browser_view_state(ctx))
        elif p == "/api/browser/health":
            # Browser diagnostics (v37.1): is Playwright installed,
            # where is Chromium and does the binary exist, is the
            # driver alive, what did the last launch try? Session-
            # gated like the other browser routes. ?probe=1 actually
            # launches Chromium (throwaway profile, about:blank)
            # and closes it — the proof the driver works on this
            # server. Never raises: a broken browser reports
            # itself plainly instead of crashing the endpoint.
            from browser_tools import browser_health
            qs = parse_qs(urlparse(self.path).query)
            self._send_json(browser_health(
                probe=qs.get("probe", [""])[0] == "1"))
        elif p == "/api/browser/screenshot":
            # The Browser view's live screenshot (v36): this user's
            # own latest browser screenshot, or 404 when Pappu has
            # not browsed yet. Session-gated like everything else.
            from browser_tools import browser_screenshot_path
            shot = browser_screenshot_path(ctx)
            if shot is None or not os.path.isfile(shot):
                return self._send_json(
                    {"error": "No browser screenshot yet."}, 404)
            data = shot.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif p == "/api/backup":
            # Zip of THIS user's data files (not media — it can be
            # 1 GB; media stays on the device). Never includes
            # token.json / credentials (Gmail OAuth secrets).
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                for name in ("memory.jsonl", "activity.jsonl", "ideas.json",
                             "goals.json", "connections.json", "logins.json",
                             "learnings.json", "auto_submit_log.jsonl",
                             "profile.json", "memory.json"):
                    fpath = _data_path(name, ctx)
                    if os.path.isfile(fpath):
                        z.write(fpath, name)
            data = buf.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition",
                             "attachment; filename=pappu-backup.zip")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self._send("Not found", 404, "text/plain")

    # --------------------------------------------------------------- POST
    def do_POST(self):
        path = urlparse(self.path).path
        # --- Public auth endpoints (no session yet) ---
        if path in ("/api/auth/signup", "/api/auth/signin",
                    "/api/auth/signout", "/api/auth/reset-password"):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                return self._send_json({"error": "Bad JSON"}, 400)
            return self._handle_auth(path, body)
        # --- Uploads need auth first (raw body, handled on its own). ---
        if path == "/api/upload":
            ctx = self._require_auth()
            if ctx is None:
                return
            return self._handle_upload(ctx)
        # --- Voice input needs raw audio (multipart), not JSON. ---
        if path == "/api/listen":
            ctx = self._require_auth()
            if ctx is None:
                return
            return self._handle_listen(ctx)
        # --- Everything below needs a signed-in user. ---
        ctx = self._require_auth()
        if ctx is None:
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._send("Bad JSON", 400, "text/plain")
        if path == "/api/keys":
            return self._handle_keys(ctx, body)
        if path == "/api/keys/test":
            # Test ONE saved provider key (v34 — the Test button in
            # Settings). Sends a tiny "hi" through only that
            # provider and reports ✅ working or ❌ + short reason.
            # Auth is already required by do_POST above (401 without
            # a session). The key is never returned or logged.
            prov = str(body.get("provider", "") or "").strip()
            if not prov:
                return self._send_json(
                    {"error": "No provider given."}, 400)
            try:
                result = test_provider_key(prov, ctx)
            except Exception as e:
                return self._send_json(
                    {"error": f"Test failed: {e}"}, 502)
            return self._send_json(result)
        if path == "/api/logins":
            return self._handle_logins(ctx, body)
        if path == "/api/logins/delete":
            try:
                login_id = int(body.get("id", 0))
            except (TypeError, ValueError):
                return self._send_json({"error": "Bad login id."}, 400)
            try:
                ok = delete_login(ctx.user_id, login_id)
            except KeyStoreError as e:
                return self._send_json({"error": str(e)}, 503)
            if not ok:
                return self._send_json({"error": "No such login."}, 404)
            return self._send_json({"ok": True})
        if path in ("/api/browser/go", "/api/browser/tap",
                    "/api/browser/type", "/api/browser/back",
                    "/api/browser/stop"):
            # Live in-app browser takeover (v37): the user drives
            # Pappu's browser from the Browser view — go to an
            # address, tap the page, type into the focused field,
            # go back, stop. Auth is already required above, and
            # every action only ever touches this user's own
            # browser. Passwords never pass through here: typing
            # into a password field is refused in live_type, and
            # sign-in only ever uses the saved vault.
            try:
                from live_browser import (live_back, live_go,
                                          live_stop, live_tap,
                                          live_type)
                if path == "/api/browser/go":
                    url = str(body.get("url", "") or "").strip()
                    if not url:
                        return self._send_json(
                            {"error": "Type an address first."}, 400)
                    return self._send_json(live_go(ctx, url))
                if path == "/api/browser/tap":
                    return self._send_json(live_tap(
                        ctx, body.get("x"), body.get("y")))
                if path == "/api/browser/type":
                    return self._send_json(live_type(
                        ctx, body.get("text", "")))
                if path == "/api/browser/back":
                    return self._send_json(live_back(ctx))
                return self._send_json(live_stop(ctx))
            except Exception as e:
                return self._send_json(
                    {"error": f"Browser action failed: {e}"}, 502)
        if path == "/api/linkedin/cap":
            # Daily apply cap (v36): 1-20, saved in this user's own
            # profile job_hunt. Never another user's.
            try:
                cap = int(body.get("cap", 0))
            except (TypeError, ValueError):
                return self._send_json({"error": "Bad cap value."}, 400)
            from apply_common import set_daily_cap
            from tools import load_profile, save_profile
            profile = load_profile(ctx)
            cap = set_daily_cap(profile, cap)
            save_profile(profile, ctx)
            return self._send_json({"ok": True, "cap": cap})
        if path == "/api/gmail-login":
            # Save the Gmail login (v36): email + password,
            # encrypted per-user in the v33 vault. The password
            # value is never logged.
            from gmail_browser import save_gmail_login
            result = save_gmail_login(
                ctx.user_id, body.get("email", ""),
                body.get("password", ""))
            if not result.get("ok"):
                return self._send_json(
                    {"error": result.get("error")}, 400)
            log_action("Gmail login saved", ctx)
            return self._send_json(result)
        if path == "/api/gmail-login/signin":
            # Sign in to Gmail now with the saved login (v36).
            # Runs the browser sign-in; Google may ask for a
            # security check — that comes back as needs_verification
            # for the user to finish themselves.
            from gmail_browser import gmail_sign_in
            try:
                result = gmail_sign_in(ctx)
            except Exception as e:
                return self._send_json(
                    {"error": f"Gmail sign-in failed: {e}"}, 502)
            return self._send_json(result)
        if path == "/api/gmail-login/delete":
            # Remove the saved Gmail login (v36).
            from gmail_browser import delete_gmail_login
            result = delete_gmail_login(ctx.user_id)
            if not result.get("ok"):
                return self._send_json(
                    {"error": result.get("error")}, 400)
            return self._send_json(result)
        if path in ("/api/google/disconnect", "/api/gmail/disconnect"):
            # Disconnect Google (v35): revoke the token at Google
            # (best effort) and delete the stored tokens. The user
            # reconnects from Settings whenever they want.
            try:
                disconnect_google(ctx.user_id)
            except KeyStoreError as e:
                return self._send_json({"error": str(e)}, 503)
            return self._send_json({"ok": True})
        if path == "/api/english/language":
            import learn_english
            lang = learn_english.set_language(
                ctx.user_id, body.get("language", ""))
            return self._send_json({"ok": True, "language": lang})
        if path == "/api/english/practice":
            import learn_english
            state = learn_english.get_state(ctx.user_id)
            return self._send_json(learn_english.check_sentence(
                body.get("sentence", ""), state["language"], ctx))
        if path == "/api/english/done":
            import learn_english
            result = learn_english.mark_done(ctx.user_id)
            result["ok"] = True
            return self._send_json(result)
        if path == "/api/chat-stream":
            # Streaming chat: words arrive as the model produces them.
            # Casual chat takes the fast no-tools stream; task-like
            # messages take the full tool-using stream.
            msg = body.get("message", "")
            if _is_paused(ctx):
                self._send_stream(iter([
                    "Paused bro — Resume kotti malli try cheyyi. "
                    "Monitor screen lo Resume button untundi."]))
                return
            # Teach Pappu: learn/list/forget commands are answered
            # locally, without spending a model call.
            learn_reply = handle_learn_command(msg, ctx)
            if learn_reply is not None:
                try:
                    from memory import save_exchange
                    save_exchange(msg, learn_reply, ctx)
                except Exception:
                    pass
                log_action(f"Learn: {(msg or '')[:60]}", ctx)
                from activity import record_event
                record_event(ctx.user_id, "chat", ok=True)
                self._send_stream(iter([learn_reply]))
                return
            att = body.get("attachment") or {}
            image = None
            if att.get("name"):
                # The file is already in this user's uploads/.
                fpath = os.path.join(
                    str(_upload_dir(ctx)), os.path.basename(att["name"]))
                if os.path.isfile(fpath):
                    mime = att.get("mime", "") or (
                        mimetypes.guess_type(fpath)[0] or "")
                    if (att.get("kind") == "image"
                            or mime.startswith("image/")) \
                            and os.path.getsize(fpath) <= 20 * 1024 * 1024:
                        with open(fpath, "rb") as f:
                            image = (f.read(), mime or "image/jpeg")
                    else:
                        size_kb = os.path.getsize(fpath) // 1024
                        note = (f"[User shared a file: {att['name']} "
                                f"({mime}, {size_kb} KB). It is saved in "
                                f"uploads.]")
                        msg = note + ("\n" + msg if msg else "")
            if image is not None:
                # Photos go to Gemini (it can see them).
                gen = chat_stream(msg, image=image, ctx=ctx)
            elif _TASK_RE.search(msg.lower()):
                gen = chat_stream(msg, ctx=ctx)
            elif _needs_code(msg):
                # Code question: best free code model first
                # (Codestral / Nemotron 3 Ultra / gpt-oss-120b / R1).
                gen = chat_stream_code(msg, ctx=ctx)
            elif _needs_reasoning(msg):
                # Long complex question: best free reasoning model
                # first (DeepSeek R1 / Qwen3-32B, Gemini 2.5 Pro for
                # the hardest tasks).
                gen = chat_stream_reasoning(msg, ctx=ctx)
            elif _needs_strong_model(msg):
                # Telugu/Tanglish or long/complex: Gemini understands
                # far better than the small fast Groq model — but
                # use the no-tools fast stream, NOT the full tool path.
                # Tool declarations make the first word much slower,
                # and these messages need understanding, not tools.
                gen = chat_stream_fast(msg, ctx=ctx)
            else:
                # Fast path: the free-provider chain (Groq 20b first,
                # then OpenRouter, NVIDIA, Mistral, SambaNova, Hugging
                # Face, Cloudflare, then Gemini) for casual chat.
                # No env key is ever used here — the user's own keys.
                gen = chat_stream_fast_chain(msg, ctx=ctx)
            log_action(f"Chat: {(msg or '[file]')[:60]}", ctx)
            # Activity log (counts only — the message is never recorded).
            from activity import record_event
            record_event(ctx.user_id, "chat", ok=True)
            self._send_stream(gen)
            return
        if path == "/api/speak":
            # Spoken reply (v36, tts.py): free Edge TTS first, then
            # free Google TTS — Edge alone fails from this server
            # (its websocket TLS handshake is rejected through the
            # egress proxy; Google TTS is plain HTTPS and works).
            # The voice follows the reply language (Neerja for
            # English, Shruti for Telugu, Swara for Hindi...).
            # Any failure -> JSON error; the browser falls back to
            # its built-in voice, so voice never goes silent.
            text = str(body.get("text", "") or "")[:1000].strip()
            if not text:
                return self._send(json.dumps({"error": "no text"}),
                                  400, "application/json")
            lang = str(body.get("lang", "") or "").strip()[:5] or None
            voice = ((ctx.profile.get("calls") or {}).get("voice_edge")
                     or None)
            try:
                from tts import synthesize
                data, source = synthesize(text, voice=voice,
                                          language=lang)
            except Exception as e:
                return self._send(
                    json.dumps({"error": f"tts failed: {e}"}),
                    502, "application/json")
            if not data:
                return self._send(json.dumps({"error": "empty audio"}),
                                  502, "application/json")
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-TTS-Source", source)
            self.end_headers()
            self.wfile.write(data)
            return
        try:
            if path == "/api/chat":
                _learn = handle_learn_command(body.get("message", ""), ctx)
                if _learn is not None:
                    try:
                        from memory import save_exchange
                        save_exchange(body.get("message", ""), _learn, ctx)
                    except Exception:
                        pass
                    out = _learn
                else:
                    out = chat_once(body.get("message", ""), ctx=ctx)
                    from activity import record_event
                    record_event(ctx.user_id, "chat", ok=True)
            elif path == "/api/profile":
                # Save only the profile fields actually sent; anything
                # absent is left untouched. All fields live in this
                # user's own profile.json — never another user's.
                profile = ctx.profile if isinstance(ctx.profile, dict) else {}
                if "name" in body:
                    profile["name"] = str(body.get("name") or "")[:100].strip()
                if "call_name" in body:
                    profile["call_name"] = str(body.get("call_name") or "")[:100].strip()
                if "target_role" in body:
                    job_hunt = profile.get("job_hunt")
                    if not isinstance(job_hunt, dict):
                        job_hunt = {}
                        profile["job_hunt"] = job_hunt
                    job_hunt["target_role"] = str(body.get("target_role") or "")[:200].strip()
                if "location" in body:
                    profile["location"] = str(body.get("location") or "")[:200].strip()
                if "language" in body:
                    # Reply-language default (v36): English unless
                    # the user picks another language here. Only
                    # names from language.LANGUAGES are accepted.
                    try:
                        from language import LANGUAGES
                        _names = {n for _c, n in LANGUAGES}
                        _lang = str(body.get("language") or "").strip()
                        if _lang in _names:
                            profile["language"] = _lang
                    except Exception:
                        pass
                _save_json("profile.json", profile, ctx)
                jh = profile.get("job_hunt") or {}
                out = json.dumps({"ok": True, "profile": {
                    "name": profile.get("name", ""),
                    "call_name": profile.get("call_name", ""),
                    "target_role": jh.get("target_role", "")
                                   if isinstance(jh, dict) else "",
                    "location": profile.get("location", ""),
                    "language": profile.get("language", "English")}})
            elif path == "/api/reply":
                d = draft_reply(body.get("incoming", ""),
                                body.get("channel", "whatsapp"), ctx=ctx)
                out = f"[{d['channel']}] draft ({d['source']}):\n{d['draft']}"
            elif path == "/api/jobs":
                roles = find_roles(body.get("keywords", "Fraud Analyst"))
                from activity import record_event
                record_event(ctx.user_id, "jobs", ok=True)
                if not roles:
                    out = ("No roles found right now bro — search konchem "
                           "aagi malli try cheyyi, leka vere keywords tho "
                           "/jobs try cheyyi.")
                else:
                    out = "\n\n".join(
                        f"- {r['title']}\n  {r['url']}\n  {r['snippet']}"
                        for r in roles)
                    out += ("\n\nCheck the posting date on the employer's own "
                            "page — only apply to roles posted in the last 48 hours.")
            elif path == "/api/youtube":
                out = json.dumps(make_video_package(
                    body.get("song", ""),
                    body.get("verses", []), ctx=ctx), indent=2, ensure_ascii=False)
            elif path == "/api/todos":
                out = list_todos(ctx)
            elif path == "/api/ideas/add":
                items = _load_list("ideas.json", ctx)
                items.append(body.get("text", "")[:500])
                _save_json("ideas.json", items, ctx)
                log_action(f"Idea saved: {body.get('text', '')[:60]}", ctx)
                out = json.dumps({"ok": True})
            elif path == "/api/ideas/del":
                items = _load_list("ideas.json", ctx)
                try:
                    items.pop(int(body.get("index", -1)))
                except (IndexError, ValueError):
                    pass
                _save_json("ideas.json", items, ctx)
                out = json.dumps({"ok": True})
            elif path == "/api/learnings/add":
                from memory import save_learning
                text = str(body.get("text", "") or "")[:500].strip()
                profile = ctx.profile
                ok, reason = validate_learning(text, profile)
                if not ok:
                    out = json.dumps({"error": reason})
                else:
                    save_learning(text, ctx)
                    log_action(f"Learning saved: {text[:60]}", ctx)
                    out = json.dumps({"ok": True})
            elif path == "/api/learnings/del":
                from memory import delete_learning
                try:
                    delete_learning(int(body.get("index", -1)), ctx)
                except (IndexError, ValueError, TypeError):
                    pass
                out = json.dumps({"ok": True})
            elif path == "/api/goals/add":
                items = _load_list("goals.json", ctx)
                items.append({"title": body.get("title", "")[:200],
                              "progress": 0})
                _save_json("goals.json", items, ctx)
                log_action(f"Goal added: {body.get('title', '')[:60]}", ctx)
                out = json.dumps({"ok": True})
            elif path == "/api/goals/prog":
                items = _load_list("goals.json", ctx)
                try:
                    g = items[int(body.get("index", -1))]
                    g["progress"] = min(100, int(g.get("progress", 0)) + 10)
                    _save_json("goals.json", items, ctx)
                except (IndexError, ValueError, TypeError):
                    pass
                out = json.dumps({"ok": True})
            elif path == "/api/goals/del":
                items = _load_list("goals.json", ctx)
                try:
                    items.pop(int(body.get("index", -1)))
                except (IndexError, ValueError):
                    pass
                _save_json("goals.json", items, ctx)
                out = json.dumps({"ok": True})
            elif path == "/api/connections/add":
                items = _load_list("connections.json", ctx)
                items.append({"platform": body.get("platform", ""),
                              "username": body.get("username", "")[:100],
                              "url": body.get("url", "")[:300]})
                _save_json("connections.json", items, ctx)
                log_action(f"Connected: {body.get('platform', '')} "
                           f"{body.get('username', '')[:40]}", ctx)
                out = json.dumps({"ok": True})
            elif path == "/api/connections/del":
                items = _load_list("connections.json", ctx)
                try:
                    items.pop(int(body.get("index", -1)))
                except (IndexError, ValueError):
                    pass
                _save_json("connections.json", items, ctx)
                out = json.dumps({"ok": True})
            elif path == "/api/wallet/unlock":
                pin = str(body.get("pin", ""))
                wallet = _load_json("logins.json", {}, ctx)
                pin_hash = hashlib.sha256(pin.encode()).hexdigest()
                if not wallet.get("pin_hash"):
                    wallet["pin_hash"] = pin_hash
                    wallet.setdefault("items", [])
                    _save_json("logins.json", wallet, ctx)
                    log_action("Wallet PIN set", ctx)
                if pin_hash != wallet.get("pin_hash"):
                    out = json.dumps({"error": "wrong pin"})
                else:
                    token = secrets.token_hex(16)
                    _WALLET_TOKENS[token] = ctx.user_id
                    out = json.dumps({"token": token})
            elif path == "/api/wallet/list":
                token = self.headers.get("X-Wallet-Token", "")
                if _WALLET_TOKENS.get(token) != ctx.user_id:
                    out = json.dumps({"error": "locked"})
                elif not logins_available():
                    # Degraded: encryption unavailable — read the old
                    # plaintext file like before (never write new
                    # plaintext from this path).
                    wallet = _load_json("logins.json", {}, ctx)
                    out = json.dumps({"items": wallet.get("items", [])})
                else:
                    # v33: the wallet reads the encrypted store
                    # (logins.py, same as Settings -> Saved Logins).
                    # Any logins saved the old way (plaintext in
                    # logins.json) are moved into it once, then the
                    # plaintext copies are wiped.
                    _migrate_wallet_logins(ctx)
                    try:
                        items = list_logins(ctx.user_id)
                    except KeyStoreError as e:
                        out = json.dumps({"error": str(e)})
                    else:
                        out = json.dumps({"items": items})
            elif path == "/api/wallet/add":
                token = self.headers.get("X-Wallet-Token", "")
                if _WALLET_TOKENS.get(token) != ctx.user_id:
                    out = json.dumps({"error": "locked"})
                elif not logins_available():
                    # Degraded: old plaintext path (see list above).
                    wallet = _load_json("logins.json", {}, ctx)
                    wallet.setdefault("items", []).append({
                        "site": str(body.get("site", ""))[:100],
                        "username": str(body.get("username", ""))[:150],
                        "password": str(body.get("password", ""))[:300]})
                    _save_json("logins.json", wallet, ctx)
                    log_action(f"Login saved: {body.get('site', '')[:40]}", ctx)
                    out = json.dumps({"ok": True})
                else:
                    try:
                        save_login(ctx.user_id, body.get("site", ""),
                                   body.get("username", ""),
                                   body.get("password", ""))
                    except ValueError as e:
                        out = json.dumps({"error": str(e)})
                    except KeyStoreError as e:
                        out = json.dumps({"error": str(e)})
                    else:
                        log_action(f"Login saved: {body.get('site', '')[:40]}", ctx)
                        out = json.dumps({"ok": True})
            elif path == "/api/wallet/del":
                token = self.headers.get("X-Wallet-Token", "")
                if _WALLET_TOKENS.get(token) != ctx.user_id:
                    out = json.dumps({"error": "locked"})
                elif (body.get("id") is not None and logins_available()):
                    try:
                        ok = delete_login(ctx.user_id, int(body.get("id")))
                    except (TypeError, ValueError):
                        out = json.dumps({"error": "Bad login id."})
                    except KeyStoreError as e:
                        out = json.dumps({"error": str(e)})
                    else:
                        out = json.dumps({"ok": bool(ok)})
                else:
                    # Legacy index delete on the plaintext file
                    # (degraded mode only).
                    wallet = _load_json("logins.json", {}, ctx)
                    try:
                        wallet.get("items", []).pop(int(body.get("index", -1)))
                    except (IndexError, ValueError):
                        pass
                    _save_json("logins.json", wallet, ctx)
                    out = json.dumps({"ok": True})
            elif path == "/api/pause":
                paused = not _is_paused(ctx)
                _save_json("paused.json", {"paused": paused}, ctx)
                log_action("Agent paused" if paused else "Agent resumed", ctx)
                out = json.dumps({"paused": paused})
            elif path == "/api/clown":
                # GET (no body): current state. POST {on}: flip clown mode.
                profile = ctx.profile
                if body and "on" in body:
                    profile["clown_mode"] = bool(body["on"])
                    _save_json("profile.json", profile, ctx)
                    log_action("Clown mode ON" if profile["clown_mode"]
                               else "Clown mode OFF", ctx)
                out = json.dumps({"on": bool(profile.get("clown_mode"))})
            elif path == "/api/auto-submit":
                # GET (no body): current state. POST {on}: set it for
                # THIS user only (see _set_auto_submit). The agent
                # obeys the toggle state.
                if body and "on" in body:
                    _set_auto_submit(ctx, body["on"])
                out = json.dumps({"on": _auto_submit_state(ctx)})
            else:
                return self._send("Not found", 404, "text/plain")
        except AgentError as e:
            # Activity log: a failed chat / job search counts as an
            # error for that feature (counts only, no details).
            try:
                from activity import record_event
                if path in ("/api/chat", "/api/chat-stream"):
                    record_event(ctx.user_id, "chat", ok=False)
                elif path == "/api/jobs":
                    record_event(ctx.user_id, "jobs", ok=False)
            except Exception:
                pass
            return self._send(str(e), 200, "text/plain")
        except Exception as e:
            return self._send(f"Error: {e}", 500, "text/plain")
        self._send(out, 200, "text/plain")

    # ------------------------------------------------------- auth + keys
    def _handle_auth(self, path, body):
        """POST /api/auth/signup | signin | signout | reset-password
        (public)."""
        if path == "/api/auth/signout":
            token = self._get_cookie(COOKIE_NAME)
            delete_session(token)
            self._send_json({"ok": True},
                            extra_headers=[("Set-Cookie",
                                            clear_session_cookie_header(
                                                self.headers))])
            return
        email = (body.get("email") or "").strip().lower()
        password = body.get("password") or ""
        if path == "/api/auth/reset-password":
            # v30.3: owner-only recovery. The reset key is the
            # server's PAPPU_SECRET_KEY (Railway -> Variables). No
            # email sending exists on this server, so the secret is
            # the recovery credential — keep it private: anyone with
            # it can reset any user's password.
            secret = os.environ.get("PAPPU_SECRET_KEY", "")
            if not secret or not hmac.compare_digest(
                    (body.get("reset_key") or "").strip(), secret):
                return self._send_json(
                    {"error": "Wrong reset key."}, 403)
            if reset_password(email, password):
                return self._send_json({"ok": True})
            return self._send_json(
                {"error": "No account with that email, or the new "
                          "password is too short (8+ characters)."},
                400)
        if path == "/api/auth/signup":
            try:
                user = create_user(email, password,
                                   body.get("name") or "")
            except AuthError as e:
                return self._send_json({"error": str(e)}, 400)
            token = create_session(user["id"])
            self._send_json(
                {"ok": True, "email": user["email"],
                 "name": user["name"]},
                extra_headers=[("Set-Cookie",
                                session_cookie_header(token, self.headers))])
            return
        # signin
        user = verify_user(email, password)
        if user is None:
            return self._send_json(
                {"error": "Wrong email or password."}, 401)
        token = create_session(user["id"])
        ctx = build_context(user)
        self._send_json(
            {"ok": True, "email": user["email"],
             "name": ctx.display_name},
            extra_headers=[("Set-Cookie",
                            session_cookie_header(token, self.headers))])

    def _handle_logins(self, ctx, body):
        """POST /api/logins {site, username, password} — save one
        website login, encrypted. Same site + username saves over
        the old password instead of duplicating. Fails closed (503)
        when the login store cannot encrypt. The password value is
        never logged — only the site name."""
        if not logins_available():
            return self._send_json(
                {"error": "Login storage is unavailable on this server "
                          "(the 'cryptography' package is not installed). "
                          "Logins are never stored in plaintext."}, 503)
        site = body.get("site", "")
        username = body.get("username", "")
        password = body.get("password", "")
        if not all(isinstance(v, str) for v in (site, username, password)):
            return self._send_json(
                {"error": "site, username and password must be text."}, 400)
        try:
            login_id = save_login(ctx.user_id, site, username, password)
        except ValueError as e:
            return self._send_json({"error": str(e)}, 400)
        except KeyStoreError as e:
            return self._send_json({"error": str(e)}, 503)
        log_action(f"Login saved: {site.strip()[:40]}", ctx)
        self._send_json({"ok": True, "id": login_id})

    def _handle_keys(self, ctx, body):
        """POST /api/keys {gemini_key?, groq_key?, openrouter_key?,
        nvidia_key?, mistral_key?, sambanova_key?, hf_key?,
        cloudflare_token?, cloudflare_account_id?} — save encrypted.

        Only the keys actually present in the body are changed; an
        absent key is left alone, "" clears it. Fails closed (503)
        when the key store cannot encrypt.
        """
        from keys import KEY_POST_FIELDS
        if not keys_available():
            return self._send_json(
                {"error": "Key storage is unavailable on this server "
                          "(the 'cryptography' package is not installed). "
                          "Keys are never stored in plaintext."}, 503)
        values = {}
        for post_field in KEY_POST_FIELDS.values():
            if post_field in body:
                values[post_field] = body.get(post_field)
        if not values:
            return self._send_json(
                {"error": "Nothing to save — send at least one key."}, 400)
        for label, value in values.items():
            if value is not None and not isinstance(value, str):
                return self._send_json(
                    {"error": f"{label} must be a string."}, 400)
            if isinstance(value, str) and len(value) > 500:
                return self._send_json(
                    {"error": f"{label} looks too long to be a key."}, 400)
        try:
            set_user_keys(ctx.user_id, **values)
        except KeyStoreError as e:
            return self._send_json({"error": str(e)}, 503)
        # Refresh this request's context so the new keys apply at once.
        try:
            fresh = build_context({"id": ctx.user_id, "email": ctx.email})
            for attr in ("gemini_key", "groq_key", "openrouter_key",
                         "nvidia_key", "mistral_key", "sambanova_key",
                         "hf_key", "cloudflare_token",
                         "cloudflare_account_id"):
                setattr(ctx, attr, getattr(fresh, attr))
        except Exception:
            pass
        self._send_json({"ok": True})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    # 0.0.0.0 so the phone can reach it over Tailscale (laptop IP
    # 100.100.71.61) as well as on this machine. Only devices on his
    # own tailnet (his laptop + his phone) can open it.
    # PORT env var: cloud hosts (Render, etc.) assign a port — use it
    # when set, otherwise 8000 for the laptop.
    port = int(os.environ.get("PORT", "8000"))
    print("Pappu web UI running:", flush=True)
    print(f"  Laptop: http://localhost:{port}", flush=True)
    print(f"  Phone (Tailscale ON): http://100.100.71.61:{port}", flush=True)
    print("  (Ctrl+C to stop)", flush=True)
    # v37.1: prove the browser can start, in the Railway log, at
    # boot — Playwright installed? Chromium binary present? This
    # only LOCATES Chromium; it never launches it (a launch at
    # boot would slow startup and could crash it). The live proof
    # is GET /api/browser/health?probe=1. Never blocks booting.
    try:
        from browser_tools import browser_health
        h = browser_health(probe=False)
        print("  Browser: playwright installed="
              f"{h.get('playwright_installed')}, chromium="
              f"{h.get('chromium') or '(not found)'}, exists="
              f"{h.get('chromium_exists')}"
              + (f", note: {h['error']}" if h.get("error") else ""),
              flush=True)
    except Exception as e:
        print(f"  Browser: health check failed: {e}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
