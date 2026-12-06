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
import time
from datetime import datetime, timezone
from pathlib import Path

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
        entry.update({"url": url, "title": title, "action": label,
                      "updated_at": now})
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
        "steps": list(state.get("steps", [])),
    }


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
    """
    user_id = ctx.user_id if ctx is not None else None
    if _STATE["user_id"] is not None and _STATE["user_id"] != user_id:
        _close_browser()
    if _STATE["page"] is not None:
        try:
            if not _STATE["page"].is_closed():
                return _STATE["page"]
        except Exception:
            pass
        _STATE["page"] = None
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RuntimeError(
            "Playwright is not installed. Run setup.bat (or: "
            "pip install playwright && python -m playwright install "
            "chromium), then try again.")
    pw = sync_playwright().start()
    profile_dir, _ = _user_dirs(ctx)
    profile_dir.mkdir(parents=True, exist_ok=True)
    context = pw.chromium.launch_persistent_context(
        str(profile_dir),
        headless=not headed,
        args=["--no-sandbox"],
        user_agent=USER_AGENT,
    )
    page = context.new_page() if not context.pages else context.pages[0]
    _STATE.update({"playwright": pw, "context": context, "page": page,
                   "user_id": user_id})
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
                  "watch": ("The user can watch this live in the "
                            "Browser view (menu → 🌐 Browser) — tell "
                            "them so when you reply.")}
        notice = _blocked_notice(page)
        if notice:
            result["blocked_notice"] = notice
        _record_step(page, ctx, f"Opened {page.url}")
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
        return json.dumps({"ok": True, "clicked": label,
                           "url": page.url, "title": page.title()})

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
    Saved Logins vault (v33).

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

    def _first_present(selectors):
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if loc.count() > 0:
                    return loc
            except Exception:
                continue
        return None

    user_field = _first_present((
        "#username", "input[name='session_key']",
        "input[type='email']", "input[autocomplete='username']",
        "input[name*='user']", "input[name*='email']",
        "input[type='text']",
    ))
    pass_field = _first_present((
        "#password", "input[type='password']",
    ))
    if user_field is None or pass_field is None:
        return json.dumps({
            "ok": False,
            "error": "Could not find the sign-in form on that page — "
                     "the site may have changed, or you may already "
                     "be signed in. Open the page and check."})
    try:
        user_field.fill(creds["username"], timeout=10000)
        pass_field.fill(creds["password"], timeout=10000)
        submit = _first_present((
            "button[type='submit']",
            "button:has-text('Sign in')",
        ))
        if submit is not None:
            submit.click(timeout=10000)
        else:
            pass_field.press("Enter")
        page.wait_for_timeout(2500)
    except Exception as e:
        return _err(f"Sign-in did not go through: {e}")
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
    if pass_field is not None:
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
    user saved in Settings → Gmail login (v36, "Gmail login like
    Muse").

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
