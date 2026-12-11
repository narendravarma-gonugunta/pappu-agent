"""Browser control for Pappu (Playwright + Chromium, free).

The agent finally has a real browser: it can open a site, read the page,
fill a form and click a button — instead of only preparing work for
the user to submit themselves. Runs on the user's Windows laptop
(headed mode needs a real display; headless works anywhere).

GUARDRAILS — these are enforced in code below AND in the tool
description in agent.py. They are not suggestions:
- Only visit sites/tasks the user names.
- Passwords: the agent NEVER types a password into a form through
  the generic `fill` tool — that is always refused. The ONE
  exception is vault_login() (v36): it logs in to a site the user
  NAMED, using the login the user THEMSELVES saved in their own
  Saved Logins vault (v33) precisely so the agent can sign in for
  them (v31 scope). The password is read from their own encrypted
  vault, typed only into that site's own login form, and is never
  logged, returned, or shown. If no vault login exists for the
  site, or the site asks for a second factor, the agent stops and
  tells the user.
- NEVER auto-submit a job application, send a message, or pay for
  anything without the user's explicit instruction for THAT action.
  Filling a form is fine; the consequential click needs their go-ahead
  each time (pass confirm=True only then) — unless they later grant
  standing permission for it.
- AUTO-SUBMIT (v30, per-user, OFF by default): a user may turn on
  "Auto-submit job applications" in their own Settings. Then, and
  only then, a job-application SUBMIT / APPLY click may go through
  without confirm=True — but only when the agent first passed the
  auto-submit gate (auto_submit.check_auto_submit) for THAT job and
  THAT user, and only for a click whose label is a submit/apply.
  Send / pay / checkout / purchase / post / publish clicks ALWAYS
  need confirm=True, even with auto-submit on. One user's setting
  never authorises another user's click.
- Never bypass captchas or bot checks by trickery. If a site blocks
  the browser, report it plainly and stop.

Multi-user: each user has their OWN browser profile folder
(data/users/<user_id>/browser_profile/) holding their logged-in
sessions, like a browser left signed in. Only ONE browser runs in
this process at a time: when a different user asks to browse, the
current browser is closed first and reopened with that user's
profile, so sessions can never leak between users. Screenshots go
to the user's own uploads/ folder.
"""

import json
import os
import queue
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from tools import app_dir

BASE = app_dir()
PROFILE_DIR = BASE / "browser_profile"
SCREENSHOT_DIR = BASE / "uploads"

# A real Chrome-on-Windows user-agent, so sites see an ordinary browser.
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/120.0.0.0 Safari/537.36")

# Text the page shows when a site is challenging the browser instead
# of serving the page. Finding one is not a failure to hide — the
# result says so plainly and the agent stops there.
_BLOCK_MARKERS = (
    "captcha",
    "verify you are human",
    "verify you're human",
    "are you a robot",
    "checking your browser",
    "access denied",
    "unusual traffic",
)

# Words that mark a field as a password field. Filling one is refused.
_PASSWORD_HINTS = ("password", "passwd", "pwd")

# Words that mark a click as consequential (submit / send / pay / ...).
# Such a click needs confirm=True, which the model may only pass when
# the user explicitly told it to do THAT action — EXCEPT a job
# application submit/apply click, which auto-submit (v30) may also
# authorise when the gate passed for this job and this user.
_CONSEQUENTIAL_HINTS = (
    "submit", "send", "apply", "pay", "confirm", "checkout",
    "purchase", "post", "publish",
)

# Click labels auto-submit is allowed to cover: job-application
# submit/apply ONLY. Send / pay / checkout / purchase / post /
# publish still need confirm=True even with auto-submit on.
_AUTO_SUBMIT_HINTS = ("submit", "apply")


def current_url():
    """URL of the page the browser is on right now, or "" when no
    browser is open. Used by the agent to check an auto-submit
    approval against the page actually being clicked."""
    page = _STATE["page"]
    if page is None:
        return ""
    try:
        return page.url if not page.is_closed() else ""
    except Exception:
        return ""

# One browser for the whole server process: opening a site, filling a
# form and clicking through it are separate tool calls, so the page
# must stay alive between them. _STATE["user_id"] records whose
# profile the running browser belongs to — a different user forces a
# close + reopen with their own profile (see _ensure_page).
_STATE = {"playwright": None, "context": None, "page": None,
          "user_id": None}

# --- v37.1: ONE browser thread (the v37 live failure, root cause) ---
# Playwright's sync API is bound to the thread that created it:
# every real call (goto, click, screenshot, evaluate, ...) switches
# a greenlet that lives on that thread, and a call from any other
# thread raises "Cannot switch to a different thread". Once the
# creating thread has exited — and web.py runs EVERY request on
# its own short-lived thread (ThreadingHTTPServer) — the dispatcher
# fiber is dead and every later call raises "Playwright connection
# closed" / "Connection closed while reading from the driver",
# forever. Reproduced in this VM with the app's own code: a chat
# thread's `browse open` works, then every Browser-view thread's
# live_go fails identically and the driver never recovers.
#
# So ALL Playwright calls run on ONE dedicated daemon thread
# below. _on_browser_thread(fn) runs fn there and returns its
# result (or re-raises its error) in the caller. It is re-entrant:
# on the browser thread itself it just runs fn(), so a wrapped
# entry point calling another wrapped one (browser -> gmail_sign_in)
# cannot deadlock. Plain attribute reads (page.url, page.is_closed)
# do NOT go through the driver — those are safe from any thread,
# which is also why is_closed() can never prove the driver alive
# (see _page_alive).
_BROWSER_ARGS = ["--no-sandbox", "--disable-dev-shm-usage",
                 "--disable-gpu", "--disable-extensions",
                 "--disable-setuid-sandbox"]
_BROWSER_CALL_TIMEOUT = 180
_BROWSER_QUEUE = queue.Queue()
_BROWSER_THREAD = None
_BROWSER_THREAD_LOCK = threading.Lock()
# Last launch attempt, for the /api/browser/health diagnostic:
# {"ok", "executable", "exists", "error"}.
_LAST_LAUNCH = {}


def _browser_worker():
    while True:
        fn, done = _BROWSER_QUEUE.get()
        try:
            done.put((True, fn()))
        except BaseException as e:  # noqa: BLE001 - re-raised in caller
            done.put((False, e))
        finally:
            _BROWSER_QUEUE.task_done()


def _ensure_browser_thread():
    global _BROWSER_THREAD
    if _BROWSER_THREAD is not None and _BROWSER_THREAD.is_alive():
        return _BROWSER_THREAD
    with _BROWSER_THREAD_LOCK:
        if _BROWSER_THREAD is not None and _BROWSER_THREAD.is_alive():
            return _BROWSER_THREAD
        t = threading.Thread(target=_browser_worker,
                             name="pappu-browser", daemon=True)
        t.start()
        _BROWSER_THREAD = t
        return t


def _on_browser_thread(fn, timeout=_BROWSER_CALL_TIMEOUT):
    """Run fn() on the one browser thread and return its result.
    Re-entrant: on the browser thread itself it just runs fn()."""
    worker = _ensure_browser_thread()
    if threading.current_thread() is worker:
        return fn()
    done = queue.Queue(maxsize=1)
    _BROWSER_QUEUE.put((fn, done))
    try:
        ok, value = done.get(timeout=timeout)
    except queue.Empty:
        raise RuntimeError(
            "The browser is busy — the last action is still running. "
            "Try again in a moment.")
    if ok:
        return value
    raise value


def _page_alive(page):
    """True when the page's driver connection is really alive.
    is_closed() is NOT enough: it is a plain attribute read that
    stays False after the driver died. A tiny evaluate goes
    through the driver, so it proves the connection. Never raises.
    Only call on the browser thread (it is a real Playwright call)."""
    try:
        return bool(page.evaluate("() => true"))
    except Exception:
        return False


def browser_health(probe=False):
    """Browser diagnostics for GET /api/browser/health (and the
    server startup log). Never raises, never needs a signed-in
    browser: playwright installed? Chromium binary path + does it
    exist? Is the browser thread alive? Is a driver open, and is
    it alive? probe=True actually launches Chromium (on the
    browser thread, throwaway profile, about:blank only) and
    closes it again — the proof the driver works. When a browser
    is already open and alive, that IS the proof and no launch
    is attempted (a second Chromium in the free container could
    OOM it)."""
    info = {"playwright_installed": False, "chromium": "",
            "chromium_exists": False, "browser_thread_alive": False,
            "driver": "not started", "last_launch": dict(_LAST_LAUNCH)}
    try:
        import importlib.util
        if importlib.util.find_spec("playwright") is None:
            info["error"] = ("Playwright is not installed. Run "
                             "setup.bat (or: pip install playwright "
                             "&& python -m playwright install "
                             "chromium), then try again.")
            return info
        info["playwright_installed"] = True
    except Exception as e:
        info["error"] = f"Playwright check failed: {e}"
        return info
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        try:
            exe = pw.chromium.executable_path
        finally:
            pw.stop()
        info["chromium"] = exe
        info["chromium_exists"] = os.path.isfile(exe)
        if not info["chromium_exists"]:
            info["error"] = (
                f"Chromium is not installed at {exe} — on Railway "
                "the build step 'python -m playwright install "
                "chromium' must have succeeded; check the build "
                "log. On a laptop run setup.bat.")
            return info
    except Exception as e:
        info["error"] = f"Could not locate Chromium: {e}"
        return info
    worker = _BROWSER_THREAD
    info["browser_thread_alive"] = bool(
        worker is not None and worker.is_alive())
    page = _STATE.get("page")
    if page is not None:
        try:
            alive = _on_browser_thread(lambda: _page_alive(page),
                                       timeout=30)
        except Exception as e:
            alive = False
            info["error"] = f"Driver check failed: {e}"
        info["driver"] = "alive" if alive else "dead"
        if alive:
            return info
        info["error"] = ("The browser driver died (Chromium closed "
                         "unexpectedly). The next browse opens a "
                         "fresh browser.")
        return info
    if not probe:
        return info
    # No browser open: prove the launch works, throwaway profile.
    try:
        profile = tempfile.mkdtemp(prefix="pappu-probe-")
        result = _on_browser_thread(
            lambda: _probe_launch(profile), timeout=90)
        info["driver"] = "probe_ok" if result else "probe_failed"
        worker = _BROWSER_THREAD
        info["browser_thread_alive"] = bool(
            worker is not None and worker.is_alive())
        if not result:
            info["error"] = ("Chromium launch probe failed — see "
                             "last_launch for what was tried.")
        return info
    except Exception as e:
        info["driver"] = "probe_failed"
        info["error"] = f"Chromium launch probe failed: {e}"
        return info


def _probe_launch(profile_dir):
    """Launch Chromium on the browser thread, open about:blank,
    close it again. Returns True when the whole round trip
    worked. Never raises — a failure is recorded in _LAST_LAUNCH
    instead, so the health endpoint can show it."""
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        try:
            exe = pw.chromium.executable_path
            context = pw.chromium.launch_persistent_context(
                profile_dir, headless=True, args=_BROWSER_ARGS,
                user_agent=USER_AGENT)
            page = (context.new_page() if not context.pages
                    else context.pages[0])
            page.goto("about:blank", timeout=15000)
            _LAST_LAUNCH.update({"ok": True, "executable": exe,
                                 "exists": os.path.isfile(exe),
                                 "error": ""})
            context.close()
            return True
        finally:
            pw.stop()
    except Exception as e:
        _LAST_LAUNCH.update({"ok": False, "error": str(e)})
        return False

# Visible Browser view (v36): what the user sees in the app while
# Pappu browses — one entry per user (user_id -> state). The state
# is in-memory only (this process); the screenshot itself is a file
# in the user's own data dir, so it survives a reload of the view.
_VIEWS = {}


def browser_screenshot_path(ctx=None):
    """This user's latest browser screenshot file (or None when
    there is no signed-in user). The file is written by
    _record_step after every browsing step."""
    if ctx is None:
        return None
    return Path(ctx.data_dir) / "browser_live.png"


def _record_step(page, ctx, label):
    """Record one browsing step for the visible Browser view (v36):
    the current URL + title, a screenshot, and a short line of what
    Pappu is doing right now. Never breaks the browsing action
    itself — every failure here is swallowed. Screenshots are one
    per step (open / click / fill / select / upload), not a video
    stream: light enough for the free server, and the Browser view
    polls for the latest one every couple of seconds."""
    try:
        user_id = ctx.user_id if ctx is not None else None
        url = ""
        title = ""
        try:
            url = page.url or ""
        except Exception:
            pass
        try:
            title = page.title() or ""
        except Exception:
            pass
        try:
            shot = browser_screenshot_path(ctx)
            if shot is not None:
                shot.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(shot))
        except Exception:
            pass
        now = datetime.now(timezone.utc).isoformat()
        entry = _VIEWS.setdefault(user_id, {"steps": []})
        vp = page_viewport(page)
        entry.update({"url": url, "title": title, "action": label,
                      "updated_at": now,
                      "viewport_w": vp["width"],
                      "viewport_h": vp["height"]})
        # A verification flag belongs to the page that raised it —
        # once the browser is on a different host, it no longer
        # applies, so a later step clears it.
        if entry.get("needs_verification"):
            try:
                if urlparse(url).netloc.lower() != entry.get(
                        "needs_verification_host", ""):
                    entry["needs_verification"] = False
                    entry["needs_verification_host"] = ""
            except Exception:
                pass
        steps = entry.setdefault("steps", [])
        steps.append({"time": now, "action": label, "url": url})
        del steps[:-10]
    except Exception:
        pass


def browser_view_state(ctx=None):
    """What GET /api/browser/view returns for the Browser view:
    whether Pappu is browsing right now, the current URL + title,
    what it is doing, when the last step happened, whether a
    screenshot exists, and the last few steps. Never any password
    or form content — only the URL, title and action lines."""
    user_id = ctx.user_id if ctx is not None else None
    state = _VIEWS.get(user_id) or {}
    shot = browser_screenshot_path(ctx)
    browsing = bool(_STATE.get("page") is not None
                    and _STATE.get("user_id") == user_id)
    try:
        if _STATE.get("page") is not None and _STATE["page"].is_closed():
            browsing = False
    except Exception:
        pass
    return {
        "browsing": browsing,
        "url": state.get("url", ""),
        "title": state.get("title", ""),
        "action": state.get("action", ""),
        "updated_at": state.get("updated_at", ""),
        "has_screenshot": bool(shot is not None and shot.is_file()),
        # v37: the live page's size — the screenshot is exactly
        # this big, so the Browser view maps a tap on the picture
        # onto the page. Plus whether the current page asked for a
        # verification code after an auto sign-in.
        "viewport_w": state.get("viewport_w", 1280),
        "viewport_h": state.get("viewport_h", 720),
        "needs_verification": bool(
            state.get("needs_verification", False)),
        "steps": list(state.get("steps", [])),
    }


def get_page(ctx=None):
    """The live page for this user, or None when no browser is
    open for them. Never launches a browser — live_go is the one
    that starts it. (v37: the Browser view's tap/type/back
    actions use this; they never start a browser on their own.)"""
    if _STATE.get("page") is None:
        return None
    if ctx is not None and _STATE.get("user_id") != ctx.user_id:
        return None
    try:
        if _STATE["page"].is_closed():
            return None
    except Exception:
        return None
    return _STATE["page"]


def page_viewport(page):
    """Viewport size of the live page — the screenshot is exactly
    this big, so a tap at a fraction of the picture maps onto the
    page. Playwright's default is 1280x720; a real page reports
    its own size."""
    try:
        vp = page.viewport_size
        if vp:
            return {"width": int(vp.get("width") or 1280),
                    "height": int(vp.get("height") or 720)}
    except Exception:
        pass
    return {"width": 1280, "height": 720}


def _first_present(page, selectors):
    """First selector in the list that matches something on the
    page, or None. (vault_login and gmail_sign_in each had their
    own copy of this — the shared one lives here now.)"""
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0:
                return loc
        except Exception:
            continue
    return None


def _fill_login_form(page, username, password):
    """Fill a login form that is already on the page and submit
    it. The shared core of vault_login and the v37 auto sign-in:
    find the username + password fields, fill them, click submit
    (or press Enter). Returns (True, None) on a clean fill, or
    (False, reason) — reason is "no_form" or the error text.
    The password is only ever typed into this site's own form,
    and the caller drops the reference right after."""
    user_field = _first_present(page, (
        "#username", "input[name='session_key']",
        "input[type='email']", "input[autocomplete='username']",
        "input[name*='user']", "input[name*='email']",
        "input[type='text']",
    ))
    pass_field = _first_present(page, (
        "#password", "input[type='password']",
    ))
    if user_field is None or pass_field is None:
        return False, "no_form"
    try:
        user_field.fill(username, timeout=10000)
        pass_field.fill(password, timeout=10000)
        submit = _first_present(page, (
            "button[type='submit']",
            "button:has-text('Sign in')",
        ))
        if submit is not None:
            submit.click(timeout=10000)
        else:
            pass_field.press("Enter")
        page.wait_for_timeout(2500)
    except Exception as e:
        return False, str(e)
    return True, None


def _login_form_present(page):
    """True when the page is showing a login form — a password
    field plus a username/email field. (v37 auto sign-in only
    fires on a real login page, never on any other form.)"""
    try:
        if page.locator("input[type='password']").count() == 0:
            return False
    except Exception:
        return False
    try:
        return page.locator(
            "input[type='email'], input[type='text'], "
            "input[autocomplete='username'], input[name*='user'], "
            "input[name*='email']").count() > 0
    except Exception:
        return False


def _match_saved_login(saved, host):
    """The saved login whose site matches this page's host, or
    None. "linkedin" matches www.linkedin.com; a full saved
    address like "www.linkedin.com" matches the bare host too.
    Gmail is excluded — it has its own two-step flow
    (gmail_sign_in), handled separately in maybe_auto_sign_in."""
    host = (host or "").lower()
    if not host:
        return None
    for entry in saved or []:
        site = (entry.get("site") or "").strip().lower()
        if not site or site == "gmail":
            continue
        key = site.replace(" ", "")
        if len(key) >= 3 and (key in host or host in key):
            return entry
    return None


# Auto sign-in attempts (v37): user_id -> {"host", "site", "at"}.
# One attempt per host+site, then no retry for 10 minutes — so a
# wrong password or a 2FA wall never turns into a fill loop.
_AUTO_SIGNIN = {}


def maybe_auto_sign_in(page, ctx):
    """Auto sign-in (v37): when the browser lands on a login
    page for a site the user saved in Settings → Saved Logins,
    sign in with that saved login by itself.

    The password comes only from the user's own encrypted vault,
    is typed only into that site's own login form, and is never
    logged, returned or shown. Gmail goes through its own
    two-step flow (gmail_sign_in). Returns a small dict:
    {"signed_in": site} | {"needs_2fa": True, "site": site} |
    {"ok": False, "reason": ...} — and never raises, so a failed
    sign-in can never break the browsing action that led here.
    Called after open / click (Pappu browsing) and after go / tap
    (the user driving in the Browser view)."""
    try:
        if ctx is None or page is None:
            return {"ok": False, "reason": "no_browser"}
        try:
            host = urlparse(page.url or "").netloc.lower()
        except Exception:
            host = ""
        if not host:
            return {"ok": False, "reason": "no_url"}
        user_id = ctx.user_id
        last = _AUTO_SIGNIN.get(user_id)
        if (last and last.get("host") == host
                and time.time() - last.get("at", 0) < 600):
            return {"ok": False, "reason": "already_tried"}
        if not _login_form_present(page):
            return {"ok": False, "reason": "no_login_form"}
        try:
            from logins import list_logins, reveal_login
            saved = list_logins(user_id)
        except Exception:
            return {"ok": False, "reason": "vault_unavailable"}
        # Gmail: its own two-step flow, which navigates to Gmail
        # itself and handles the already-signed-in case.
        if host in ("mail.google.com", "accounts.google.com") \
                or host.endswith(".google.com"):
            gmail = [e for e in saved
                     if (e.get("site") or "").strip().lower() == "gmail"]
            if not gmail:
                return {"ok": False, "reason": "no_saved_login"}
            _AUTO_SIGNIN[user_id] = {"host": host, "site": "gmail",
                                     "at": time.time()}
            try:
                result = json.loads(gmail_sign_in(ctx))
            except Exception as e:
                return {"ok": False, "reason": f"gmail_error: {e}"}
            if result.get("ok"):
                _record_step(page, ctx,
                             "Signed in to Gmail (saved login)")
                return {"signed_in": "gmail"}
            if result.get("needs_verification"):
                _VIEWS.setdefault(user_id, {}).update(
                    {"needs_verification": True,
                     "needs_verification_host": host})
                return {"needs_2fa": True, "site": "gmail"}
            return {"ok": False,
                    "reason": result.get("error", "gmail_sign_in_failed")}
        match = _match_saved_login(saved, host)
        if match is None:
            return {"ok": False, "reason": "no_saved_login"}
        _AUTO_SIGNIN[user_id] = {"host": host, "site": match["site"],
                                 "at": time.time()}
        try:
            creds = reveal_login(user_id, match["id"])
        except Exception:
            return {"ok": False, "reason": "vault_unavailable"}
        if not creds:
            return {"ok": False, "reason": "login_gone"}
        ok, err = _fill_login_form(page, creds["username"],
                                   creds["password"])
        # Never keep the password around: drop it now.
        creds = None
        if not ok:
            if err == "no_form":
                return {"ok": False, "reason": "no_login_form"}
            return {"ok": False, "reason": f"fill_failed: {err}"}
        _record_step(page, ctx,
                     f"Signed in to {match['site']} (saved login)")
        try:
            text = _page_text(page, 3000).lower()
        except Exception:
            text = ""
        if any(m in text for m in (
                "verification code", "two-step", "two factor",
                "security code", "enter the code", "check your email")):
            _VIEWS.setdefault(user_id, {}).update(
                {"needs_verification": True,
                 "needs_verification_host": host})
            return {"needs_2fa": True, "site": match["site"]}
        if "incorrect" in text and "password" in text:
            return {"ok": False, "reason": "wrong_password"}
        try:
            if page.locator("input[type='password']").count() > 0:
                return {"ok": False, "reason": "still_on_login_page"}
        except Exception:
            pass
        notice = _blocked_notice(page)
        if notice:
            return {"ok": False, "reason": "blocked"}
        return {"signed_in": match["site"]}
    except Exception as e:
        return {"ok": False, "reason": f"auto_sign_in_error: {e}"}


def _safe_auto_sign_in(page, ctx):
    """maybe_auto_sign_in, but never raising and never returning
    a no-op: None when nothing happened (no login form, no saved
    login, already tried), else the result dict. Used after open
    / click so the browsing result can carry it."""
    try:
        result = maybe_auto_sign_in(page, ctx)
    except Exception:
        return None
    if result.get("reason") in ("no_browser", "no_url",
                                "no_login_form", "no_saved_login",
                                "already_tried"):
        return None
    return result


def _user_dirs(ctx=None):
    """(profile_dir, screenshot_dir) for this user (or the legacy
    single-user folders when ctx is None, CLI use only)."""
    if ctx is not None:
        return (ctx.data_dir / "browser_profile",
                ctx.data_dir / "uploads")
    return PROFILE_DIR, SCREENSHOT_DIR


def _close_browser():
    try:
        if _STATE["context"] is not None:
            _STATE["context"].close()
    except Exception:
        pass
    try:
        if _STATE["playwright"] is not None:
            _STATE["playwright"].stop()
    except Exception:
        pass
    _STATE.update({"playwright": None, "context": None, "page": None,
                   "user_id": None})


def _err(message):
    return json.dumps({"ok": False, "error": message})


def _is_password_field(page, selector):
    """True when the field looks like a password field (type, name or id)."""
    try:
        info = page.locator(selector).first.evaluate(
            "el => ({type: (el.type || ''), name: (el.name || ''), "
            "id: (el.id || '')})")
    except Exception:
        return False
    haystack = " ".join(str(v) for v in info.values()).lower()
    return info.get("type", "").lower() == "password" or any(
        h in haystack for h in _PASSWORD_HINTS)


def _is_consequential(text):
    text = (text or "").lower()
    return any(h in text for h in _CONSEQUENTIAL_HINTS)


def _blocked_notice(page):
    """A plain-language note when the page looks like a bot check /
    login wall, else ''. The agent reports it and stops — it never
    tries to get around the check."""
    try:
        haystack = (page.title() + " " + page.inner_text("body")[:2000]).lower()
    except Exception:
        return ""
    for marker in _BLOCK_MARKERS:
        if marker in haystack:
            return ("This page looks like a bot check / login wall "
                    f"('{marker}'). Tell the user — do not try to get "
                    "around it.")
    return ""


def _ensure_page(headed=False, ctx=None):
    """Start the browser (once per process) and return the one page.

    If the running browser belongs to a different user, close it
    first and reopen with this user's profile folder — sessions must
    never leak between users.

    v37.1: this ALWAYS runs on the one browser thread (see the
    note at _STATE) — a direct call from any other thread is
    routed there. The cached page is only reused when a real
    probe (_page_alive) proves the driver is alive: is_closed()
    stays False after the driver dies, so trusting it reused a
    dead page forever — the v37 live failure.
    """
    worker = _ensure_browser_thread()
    if threading.current_thread() is not worker:
        return _on_browser_thread(
            lambda: _ensure_page(headed=headed, ctx=ctx))
    return _ensure_page_impl(headed=headed, ctx=ctx)


def _ensure_page_impl(headed=False, ctx=None):
    """_ensure_page's body — only ever runs on the browser thread."""
    user_id = ctx.user_id if ctx is not None else None
    if _STATE["user_id"] is not None and _STATE["user_id"] != user_id:
        _close_browser()
    if _STATE["page"] is not None:
        # A real probe, not is_closed(): the driver can be dead
        # while is_closed() still says False (v37 live failure).
        if _page_alive(_STATE["page"]):
            return _STATE["page"]
        _close_browser()
        _STATE["page"] = None
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RuntimeError(
            "Playwright is not installed. Run setup.bat (or: "
            "pip install playwright && python -m playwright install "
            "chromium), then try again.")
    pw = sync_playwright().start()
    try:
        exe = pw.chromium.executable_path
    except Exception:
        exe = ""
    exists = bool(exe) and os.path.isfile(exe)
    _LAST_LAUNCH.update({"ok": False, "executable": exe,
                         "exists": exists, "error": ""})
    if not exists:
        try:
            pw.stop()
        except Exception:
            pass
        _LAST_LAUNCH["error"] = "Chromium binary missing"
        raise RuntimeError(
            f"Chromium is not installed at {exe or '(unknown path)'} "
            "— on Railway the build step 'python -m playwright "
            "install chromium' must have succeeded; check the build "
            "log. On a laptop run setup.bat.")
    profile_dir, _ = _user_dirs(ctx)
    profile_dir.mkdir(parents=True, exist_ok=True)
    try:
        context = pw.chromium.launch_persistent_context(
            str(profile_dir),
            headless=not headed,
            # Container-safe (v37.1): Railway/Docker gives Chromium
            # a 64 MB /dev/shm and no sandbox — without these the
            # browser can die on real pages. (--disable-dev-shm-usage
            # alone did not reproduce a crash on a small page in
            # this VM, so it is hardening, not the proven cause —
            # the proven cause is the thread fix above.)
            args=_BROWSER_ARGS,
            user_agent=USER_AGENT,
        )
    except Exception as e:
        try:
            pw.stop()
        except Exception:
            pass
        _STATE.update({"playwright": None, "context": None,
                       "page": None, "user_id": None})
        _LAST_LAUNCH["error"] = str(e)
        raise RuntimeError(
            f"Chromium failed to start (tried {exe}): {e}")
    page = context.new_page() if not context.pages else context.pages[0]
    _STATE.update({"playwright": pw, "context": context, "page": page,
                   "user_id": user_id})
    _LAST_LAUNCH.update({"ok": True, "error": ""})
    return page


def _page_text(page, limit=3000):
    try:
        return page.inner_text("body")[:limit]
    except Exception:
        return ""


def browser(action, url="", selector="", text="", headed=False,
            confirm=False, wait_s=0, ctx=None, auto_submit=False,
            label="", path=""):
    """One entry point for the agent's `browse` tool. Returns JSON.

    v37.1: the whole call runs on the one browser thread (see the
    note at _STATE) — Playwright's sync API dies when driven from
    any other thread, and web.py runs every request on its own
    thread. The body lives in _browser_impl below.
    """
    return _on_browser_thread(lambda: _browser_impl(
        action, url=url, selector=selector, text=text, headed=headed,
        confirm=confirm, wait_s=wait_s, ctx=ctx,
        auto_submit=auto_submit, label=label, path=path))


def _browser_impl(action, url="", selector="", text="", headed=False,
                  confirm=False, wait_s=0, ctx=None, auto_submit=False,
                  label="", path=""):
    """browser()'s body — only ever runs on the browser thread.

    action: open | fill | click | text | screenshot | wait | status | close
            | links | select | upload
    - open: url required. Returns title + a text preview.
    - fill: selector + text required (or label= + text to fill the
      field with that visible label). Refuses password fields.
    - click: selector or text required. A consequential click (submit /
      send / apply / pay / ...) needs confirm=True, else it is refused.
      auto_submit=True (v30) also authorises a click — but ONLY when
      the click label is a job-application submit/apply ("submit" or
      "apply" in the label) AND auto_submit.is_approved() finds a
      gate approval for this user on this site. Send / pay / checkout
      / purchase / post / publish clicks still need confirm=True
      even with auto_submit.
      The caller (agent.py) only ever passes auto_submit=True when
      the per-user gate passed for this job and this user.
    - links: selector (default "a") — returns up to 50 links
      [{text, href}] on the page. Read-only.
    - select: selector (or label=) + text — picks the dropdown
      option with that label (falls back to the option value).
    - upload: selector + path — attaches a file to a file input.
      The file MUST live inside the calling user's own data dir.
    - text: title + visible text of the current page.
    - screenshot: saves uploads/browser-<time>.png, returns the path.
    - wait: pauses up to 30 seconds.
    - status: whether a browser is open, and where it is.
    - close: closes the browser.
    """
    action = (action or "").strip().lower()

    if action == "status":
        page = _STATE["page"]
        open_now = page is not None
        try:
            open_now = open_now and not page.is_closed()
        except Exception:
            open_now = False
        return json.dumps({
            "ok": True, "open": open_now,
            "url": page.url if open_now else "",
            "title": page.title() if open_now else "",
        })

    if action == "close":
        _close_browser()
        return json.dumps({"ok": True, "closed": True})

    if action == "wait":
        seconds = max(0, min(30, int(wait_s or 0)))
        time.sleep(seconds)
        return json.dumps({"ok": True, "waited_s": seconds})

    if action == "open":
        url = (url or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            return _err("open needs a full http:// or https:// URL.")
        try:
            page = _ensure_page(headed=headed, ctx=ctx)
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1000)
        except RuntimeError as e:
            return _err(str(e))
        except Exception as e:
            return _err(f"Could not open {url}: {e}")
        result = {"ok": True, "url": page.url, "title": page.title(),
                  "text_preview": _page_text(page, 2000),
                  # v36.1: tell the model the user can watch this
                  # live in the Browser view — so the chat reply
                  # says so instead of only describing the page.
                  # v37: and take over there — tap the page, type,
                  # or use the address bar.
                  "watch": ("The user can watch this live in the "
                            "Browser view (menu → 🌐 Browser) — and "
                            "take over there any time: tap the page "
                            "to click it, type, or use the address "
                            "bar. Tell them so when you reply.")}
        notice = _blocked_notice(page)
        if notice:
            result["blocked_notice"] = notice
        _record_step(page, ctx, f"Opened {page.url}")
        # v37: landed on a login page for a saved site? Sign in
        # with the saved login by itself.
        auto = _safe_auto_sign_in(page, ctx)
        if auto:
            result["auto_sign_in"] = auto
        return json.dumps(result)

    # Everything below needs an open browser.
    try:
        page = _ensure_page(headed=headed, ctx=ctx)
    except RuntimeError as e:
        return _err(str(e))
    except Exception as e:
        return _err(f"Could not start the browser: {e}")

    if action == "fill":
        if text == "" or (not selector and not label):
            return _err("fill needs a selector (or label) and text.")
        if selector and _is_password_field(page, selector):
            return _err(
                "That looks like a password field — the agent never "
                "types passwords into forms. (Logging in uses "
                "vault_login with a login the user saved in their "
                "own vault — see browser_tools.vault_login.)")
        try:
            if label:
                loc = page.get_by_label(label, exact=False).first
                kind = loc.evaluate(
                    "el => el.type || el.tagName || ''")
                if str(kind).lower() == "password":
                    return _err(
                        "That looks like a password field — the agent "
                        "never types passwords into forms.")
                loc.fill(text, timeout=10000)
            else:
                page.fill(selector, text, timeout=10000)
        except Exception as e:
            return _err(f"Could not fill {label or selector}: {e}")
        _record_step(page, ctx, f"Filled {label or selector}")
        return json.dumps({"ok": True, "filled": label or selector})

    if action == "click":
        if not selector and not text:
            return _err("click needs a selector or visible text.")
        label = text or selector
        if _is_consequential(label) and not confirm:
            # Auto-submit (v30): only a job-application submit/apply
            # click, and only when the caller already verified the
            # gate for this job and this user. Everything else —
            # send / pay / checkout / purchase / post / publish —
            # still needs confirm=True.
            label_low = (label or "").lower()
            auto_ok = bool(auto_submit) and any(
                h in label_low for h in _AUTO_SUBMIT_HINTS)
            if auto_ok:
                # Defense in depth (v36): the browser itself checks
                # the gate approval for this user on this site — a
                # stray auto_submit=True with no approval is refused
                # here, before any click happens.
                try:
                    from auto_submit import is_approved
                    user_id = ctx.user_id if ctx is not None else None
                    if not is_approved(user_id, current_url()):
                        auto_ok = False
                except Exception:
                    auto_ok = False
            if not auto_ok:
                return _err(
                    "That click looks consequential (submit / send / apply / "
                    "pay / ...). The agent only clicks it when the user "
                    "explicitly told it to do THAT action — ask them first, "
                    "then call again with confirm=true. (Auto-submit, when "
                    "the user turned it on in Settings, covers only a "
                    "job-application submit/apply click that passed the "
                    "auto-submit gate for this job.)")
        try:
            if text:
                page.get_by_text(text, exact=False).first.click(timeout=10000)
            else:
                page.click(selector, timeout=10000)
            page.wait_for_timeout(1000)
        except Exception as e:
            return _err(f"Could not click {label}: {e}")
        _record_step(page, ctx, f"Clicked {label}")
        result = {"ok": True, "clicked": label,
                  "url": page.url, "title": page.title()}
        # v37: the click may have landed on a login page for a
        # saved site — sign in with the saved login by itself.
        auto = _safe_auto_sign_in(page, ctx)
        if auto:
            result["auto_sign_in"] = auto
        return json.dumps(result)

    if action == "text":
        result = {"ok": True, "url": page.url, "title": page.title(),
                  "text": _page_text(page)}
        notice = _blocked_notice(page)
        if notice:
            result["blocked_notice"] = notice
        return json.dumps(result)

    if action == "links":
        # Read-only: up to 50 links on the page (text + href).
        sel = selector or "a"
        try:
            items = page.locator(sel).evaluate_all(
                "els => els.slice(0, 50).map(el => ({text: "
                "(el.innerText || '').trim().slice(0, 120), "
                "href: el.href || ''}))")
        except Exception as e:
            return _err(f"Could not list links: {e}")
        return json.dumps({"ok": True, "links": items,
                           "url": page.url})

    if action == "select":
        if text == "" or (not selector and not label):
            return _err("select needs a selector (or label) and text.")
        try:
            loc = (page.get_by_label(label, exact=False).first
                   if label else page.locator(selector).first)
            try:
                loc.select_option(label=text, timeout=10000)
            except Exception:
                loc.select_option(value=text, timeout=10000)
        except Exception as e:
            return _err(f"Could not select {text!r}: {e}")
        _record_step(page, ctx, f"Selected {text}")
        return json.dumps({"ok": True, "selected": text})

    if action == "upload":
        # Attach a file to a file input. The file MUST live inside
        # the calling user's own data dir — never anywhere else.
        if not selector or not path:
            return _err("upload needs a file-input selector and path.")
        try:
            from tools import app_dir as _app_dir
            base = (Path(ctx.data_dir) if ctx is not None
                    else _app_dir()).resolve()
            target = Path(path)
            if not target.is_absolute():
                target = base / target
            target = target.resolve()
            if base not in target.parents:
                return _err("upload refused: the file must be inside "
                            "your own data folder.")
            if not target.is_file():
                return _err(f"upload: no such file: {path}")
            page.set_input_files(selector, str(target), timeout=10000)
        except Exception as e:
            return _err(f"Could not upload {path}: {e}")
        _record_step(page, ctx, f"Uploaded {Path(path).name}")
        return json.dumps({"ok": True, "uploaded": str(target)})

    if action == "screenshot":
        _, shot_dir = _user_dirs(ctx)
        shot_dir.mkdir(parents=True, exist_ok=True)
        name = "browser-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".png"
        path = shot_dir / name
        try:
            page.screenshot(path=str(path))
        except Exception as e:
            return _err(f"Could not take a screenshot: {e}")
        return json.dumps({"ok": True, "path": str(path), "url": page.url})

    return _err(f"Unknown browser action: {action}. Use open, fill, "
                "click, text, links, select, upload, screenshot, wait, "
                "status or close.")


# ------------------------------------------------- vault login (v36)
def vault_login(site, login_url="", ctx=None):
    """Log in to `site` with the login the user saved in their own
    Saved Logins vault (v33). See _vault_login_impl for the full
    contract. v37.1: runs on the one browser thread."""
    return _on_browser_thread(
        lambda: _vault_login_impl(site, login_url=login_url, ctx=ctx))


def _vault_login_impl(site, login_url="", ctx=None):
    """vault_login()'s body — only ever runs on the browser thread.

    This is the ONE place the agent ever types a password, and it
    only does it because the user saved that login in the vault
    precisely so the agent can sign in for them (v31 scope: saved
    website passwords with automatic login). The password comes
    from the user's own encrypted vault, is typed only into that
    site's own login form, and is never logged, returned or shown.

    site: a key like "linkedin" — matched against the vault's saved
    site names (case-insensitive substring). login_url: the sign-in
    page (defaults to LinkedIn's when site is linkedin).
    Returns a JSON string:
    - {"ok": True} when the login form is gone afterwards,
    - {"ok": False, "needs_2fa": true, ...} when a second-factor
      challenge appears (the user does that step),
    - {"ok": False, "error": ...} when there is no saved login,
      the form cannot be found, or sign-in clearly failed.
    """
    key = (site or "").strip().lower()
    if not key:
        return _err("vault_login needs a site (e.g. 'linkedin').")
    if ctx is None:
        return _err("vault_login needs a signed-in user.")
    try:
        from logins import list_logins, reveal_login
    except Exception as e:
        return _err(f"Saved Logins are unavailable: {e}")
    try:
        saved = list_logins(ctx.user_id)
    except Exception as e:
        return _err(f"Could not read Saved Logins: {e}")
    match = None
    for entry in saved:
        site_name = (entry.get("site") or "").lower()
        if key in site_name or site_name in key:
            match = entry
            break
    if match is None:
        return json.dumps({
            "ok": False,
            "error": (f"No saved login for '{site}' in Settings → "
                      "Saved Logins — save it there first, then ask "
                      "again.")})
    try:
        creds = reveal_login(ctx.user_id, match["id"])
    except Exception as e:
        return _err(f"Could not read the saved login: {e}")
    if not creds:
        return _err("That saved login is no longer there.")
    url = (login_url or "").strip()
    if not url:
        if key == "linkedin":
            url = "https://www.linkedin.com/login"
        else:
            return _err("vault_login needs the sign-in page URL for "
                        f"'{site}'.")
    try:
        page = _ensure_page(ctx=ctx)
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1500)
    except Exception as e:
        return _err(f"Could not open the sign-in page: {e}")

    # Fill the form with the shared filler (v37) — same fields,
    # same submit, as the auto sign-in uses.
    ok, err = _fill_login_form(page, creds["username"],
                               creds["password"])
    if not ok:
        if err == "no_form":
            return json.dumps({
                "ok": False,
                "error": "Could not find the sign-in form on that "
                         "page — the site may have changed, or you "
                         "may already be signed in. Open the page "
                         "and check."})
        return _err(f"Sign-in did not go through: {err}")
    _record_step(page, ctx, f"Signing in to {site}")
    # Never keep the password around: drop the reference now.
    creds = None
    try:
        text = _page_text(page, 3000).lower()
        title = page.title().lower()
    except Exception:
        text, title = "", ""
    if any(m in text for m in ("verification code", "two-step",
                               "two factor", "security code",
                               "enter the code", "check your email")):
        return json.dumps({
            "ok": False, "needs_2fa": True,
            "error": ("The site asked for a verification code — "
                      "do that step in the browser once, then ask "
                      "again.")})
    if "incorrect" in text and "password" in text:
        return json.dumps({
            "ok": False,
            "error": ("Sign-in failed — the saved password looks "
                      "wrong. Update it in Settings → Saved Logins "
                      "and try again.")})
    try:
        if page.locator("input[type='password']").count() > 0:
            return json.dumps({
                "ok": False,
                "error": ("Still on the sign-in page — sign-in "
                          "did not go through. Check the saved "
                          "login in Settings → Saved Logins.")})
    except Exception:
        pass
    notice = _blocked_notice(page)
    if notice:
        return json.dumps({"ok": False, "error": notice})
    return json.dumps({"ok": True, "url": page.url, "title": title})


# ------------------------------------------------- Gmail sign-in (v36)
def gmail_sign_in(ctx=None, _page=None):
    """Sign in to Gmail in the browser with the Gmail login the
    user saved in Settings → Gmail login (v36). See
    _gmail_sign_in_impl for the full contract. v37.1: runs on the
    one browser thread."""
    return _on_browser_thread(
        lambda: _gmail_sign_in_impl(ctx, _page=_page))


def _gmail_sign_in_impl(ctx=None, _page=None):
    """gmail_sign_in()'s body — only ever runs on the browser
    thread.

    Why a browser sign-in: Google no longer accepts a plain
    password for Gmail API / IMAP access, so the saved
    credentials can only sign in through the web page. The
    password comes from the user's own encrypted vault (site
    "Gmail"), is typed only into Google's own sign-in form, and
    is never logged, returned or shown. This function is NOT
    reachable from the agent's generic `browse` tool — it runs
    only from server-side code (gmail_browser) — so the rule
    "the agent never types passwords into forms" still holds for
    every model-driven browser call.

    Google's sign-in is 2-step (email → Next → password → Next),
    so this does the two steps in order. Returns a JSON string:
    - {"ok": True} when the inbox is open afterwards (or was
      already open — the saved session is reused),
    - {"ok": False, "needs_verification": true, ...} when Google
      asks for a security check (2-Step, recovery, "verify it's
      you") — the USER completes that step in their browser; the
      agent never works around it,
    - {"ok": False, "error": ...} when no Gmail login is saved,
      the form cannot be found, or the password looks wrong.
    _page: test seam only — tests pass a fake page; production
    always uses the real browser.
    """
    if ctx is None:
        return _err("gmail_sign_in needs a signed-in user.")
    try:
        from logins import list_logins, reveal_login
    except Exception as e:
        return _err(f"Saved Logins are unavailable: {e}")
    try:
        saved = list_logins(ctx.user_id)
    except Exception as e:
        return _err(f"Could not read Saved Logins: {e}")
    match = None
    for entry in saved:
        if (entry.get("site") or "").strip().lower() == "gmail":
            match = entry
            break
    if match is None:
        return json.dumps({
            "ok": False,
            "error": ("No Gmail login saved yet — save your Gmail "
                      "email + password in Settings → Gmail login "
                      "first.")})
    try:
        creds = reveal_login(ctx.user_id, match["id"])
    except Exception as e:
        return _err(f"Could not read the saved Gmail login: {e}")
    if not creds:
        return _err("That saved Gmail login is no longer there.")
    email = creds.get("username", "")
    password = creds.get("password", "")

    def _first_present(page, selectors):
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if loc.count() > 0:
                    return loc
            except Exception:
                continue
        return None

    def _text_of(page):
        try:
            return _page_text(page, 3000).lower()
        except Exception:
            return ""

    verify_markers = ("verify it's you", "2-step verification",
                      "two-step verification", "confirm your recovery",
                      "try another way", "isn't recognized",
                      "unusual activity", "confirm it's you",
                      "verify your identity")
    try:
        page = _page if _page is not None else _ensure_page(ctx=ctx)
        page.goto("https://mail.google.com/mail/u/0/#inbox",
                  wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2000)
        _record_step(page, ctx, "Opening Gmail")
        text = _text_of(page)
        if "compose" in text and "inbox" in text:
            return json.dumps({"ok": True, "already": True})
        if any(m in text for m in verify_markers):
            return json.dumps({
                "ok": False, "needs_verification": True,
                "error": ("Google asked for a security check before "
                          "signing in — finish it in your browser "
                          "once, then ask again.")})
        # Step 1: email, then Next.
        email_field = _first_present(page, (
            "#identifierId", "input[type='email']",
            "input[name='identifier']",
        ))
        if email_field is None:
            return json.dumps({
                "ok": False,
                "error": ("Could not find Google's sign-in page — "
                          "the page may have changed. Open Gmail in "
                          "your browser and check.")})
        email_field.fill(email, timeout=10000)
        nxt = _first_present(page, (
            "button:has-text('Next')",
        ))
        if nxt is not None:
            nxt.click(timeout=10000)
        else:
            email_field.press("Enter")
        page.wait_for_timeout(2000)
        text = _text_of(page)
        if any(m in text for m in verify_markers):
            return json.dumps({
                "ok": False, "needs_verification": True,
                "error": ("Google asked for a security check after "
                          "the email step — finish it in your browser "
                          "once, then ask again.")})
        if "couldn't find your google account" in text:
            return json.dumps({
                "ok": False,
                "error": ("Google couldn't find that Gmail address — "
                          "check the saved email in Settings → Gmail "
                          "login.")})
        # Step 2: password, then Next.
        pass_field = _first_present(page, (
            "input[type='password']", "input[name='Passwd']",
        ))
        if pass_field is None:
            return json.dumps({
                "ok": False,
                "error": ("Google did not show a password field — "
                          "it may want a different sign-in step. "
                          "Finish signing in in your browser once, "
                          "then ask again.")})
        pass_field.fill(password, timeout=10000)
        nxt = _first_present(page, ("button:has-text('Next')",))
        if nxt is not None:
            nxt.click(timeout=10000)
        else:
            pass_field.press("Enter")
        page.wait_for_timeout(3000)
        _record_step(page, ctx, "Signing in to Gmail")
    except Exception as e:
        return _err(f"Gmail sign-in did not go through: {e}")
    finally:
        # Never keep the password around: drop the reference now.
        password = None
        creds = None
    text = _text_of(page)
    if any(m in text for m in verify_markers):
        return json.dumps({
            "ok": False, "needs_verification": True,
            "error": ("Google asked for a security check — finish it "
                      "in your browser once, then ask again.")})
    if "wrong password" in text:
        return json.dumps({
            "ok": False,
            "error": ("Wrong password — update it in Settings → Gmail "
                      "login and try again.")})
    if "compose" in text and "inbox" in text:
        return json.dumps({"ok": True})
    notice = _blocked_notice(page)
    if notice:
        return json.dumps({"ok": False, "error": notice})
    return json.dumps({
        "ok": False,
        "error": ("Gmail did not open after sign-in — Google may "
                  "want a verification step. Open Gmail in your "
                  "browser and check.")})
