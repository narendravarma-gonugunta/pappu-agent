"""Browser control for Pappu (Playwright + Chromium, free).

The agent finally has a real browser: it can open a site, read the page,
fill a form and click a button — instead of only preparing work for
the user to submit themselves. Runs on the user's Windows laptop
(headed mode needs a real display; headless works anywhere).

GUARDRAILS — these are enforced in code below AND in the tool
description in agent.py. They are not suggestions:
- Only visit sites/tasks the user names.
- NEVER type, store or handle passwords. Logins must already exist:
  the user logs in once manually in this browser profile (headed mode)
  and the saved session (cookies) is reused afterwards. If a page asks
  for a password, stop and tell the user.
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
from datetime import datetime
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
            confirm=False, wait_s=0, ctx=None, auto_submit=False):
    """One entry point for the agent's `browse` tool. Returns JSON.

    action: open | fill | click | text | screenshot | wait | status | close
    - open: url required. Returns title + a text preview.
    - fill: selector + text required. Refuses password fields.
    - click: selector or text required. A consequential click (submit /
      send / apply / pay / ...) needs confirm=True, else it is refused.
      auto_submit=True (v30) also authorises a click — but ONLY when
      the click label is a job-application submit/apply ("submit" or
      "apply" in the label). Send / pay / checkout / purchase / post /
      publish clicks still need confirm=True even with auto_submit.
      The caller (agent.py) only ever passes auto_submit=True when
      the per-user gate passed for this job and this user.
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
                  "text_preview": _page_text(page, 2000)}
        notice = _blocked_notice(page)
        if notice:
            result["blocked_notice"] = notice
        return json.dumps(result)

    # Everything below needs an open browser.
    try:
        page = _ensure_page(headed=headed, ctx=ctx)
    except RuntimeError as e:
        return _err(str(e))
    except Exception as e:
        return _err(f"Could not start the browser: {e}")

    if action == "fill":
        if not selector or text == "":
            return _err("fill needs a selector and text.")
        if _is_password_field(page, selector):
            return _err(
                "That looks like a password field — the agent never "
                "types passwords. Tell the user to log in once in this "
                "browser (headed mode) so the saved session is reused.")
        try:
            page.fill(selector, text, timeout=10000)
        except Exception as e:
            return _err(f"Could not fill {selector}: {e}")
        return json.dumps({"ok": True, "filled": selector})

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
        return json.dumps({"ok": True, "clicked": label,
                           "url": page.url, "title": page.title()})

    if action == "text":
        result = {"ok": True, "url": page.url, "title": page.title(),
                  "text": _page_text(page)}
        notice = _blocked_notice(page)
        if notice:
            result["blocked_notice"] = notice
        return json.dumps(result)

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
                "click, text, screenshot, wait, status or close.")
