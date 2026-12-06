"""Gmail login like Muse (v36) — sign in with saved credentials
through the app's browser, then read Gmail through that session.

The user asked for this plainly: the v35 OAuth "Connect Google"
flow is too complicated — he wants a simple login, the way Muse
does it: enter Gmail email + password once in the app, the app
signs in, and he handles any verification step himself.

HONEST LIMITS — read before relying on it:
- Google no longer accepts a plain password for Gmail API / IMAP
  access, so the saved credentials can ONLY sign in through the
  web page (Playwright browser, system libs via nixpacks.toml).
  There is no API route for this login — the browser IS the route.
  OAuth (v35 Connect Google) stays as the other option; OAuth is
  the reliable one for reading mail, the browser route is the
  simple one the user asked for.
- The browser session lives in the user's own browser profile
  (per-user, never shared). The first sign-in may ask Google for
  a security check — that stops the flow plainly and the user
  finishes it in their browser; it is never worked around.
- Reading mail through the Gmail web page is best-effort: the
  page is JavaScript-heavy and its visible text is messy, so
  search results are parsed heuristically and the OTP finder
  returns the NEWEST code it can see. The 15-minute rule is
  best-effort here — the web page does not reliably show when a
  message arrived, so the newest code is returned and the user
  should check it arrived just now. OAuth (when connected) is
  always tried FIRST for search and OTP, because it has exact
  timestamps; the browser route is the fallback.
- Credentials: encrypted per-user in the same Fernet vault as
  v33 Saved Logins (site "Gmail"), never logged, never shown in
  chat or activity, never sent to the LLM. Password fields are
  never sent to the LLM — the password is read from the vault
  server-side only (browser_tools.gmail_sign_in).

All browser calls go through `driver` (browser_tools.browser in
production). Tests pass a fake driver serving canned Gmail pages
— no live Gmail login ever happens in tests.
"""

import json
import re
import urllib.parse

GMAIL_INBOX_URL = "https://mail.google.com/mail/u/0/#inbox"
GMAIL_SEARCH_URL = "https://mail.google.com/mail/u/0/#search/{}"

# A 4-8 digit code standing on its own (OTP / verification code).
_CODE_RE = re.compile(r"(?<![0-9])([0-9]{4,8})(?![0-9])")

# Words that mark a Google security check on the sign-in page.
_VERIFY_MARKERS = (
    "verify it's you", "2-step verification",
    "two-step verification", "confirm your recovery",
    "try another way", "isn't recognized",
    "unusual activity", "confirm it's you",
    "verify your identity",
)


def _driver(driver, ctx):
    if driver is not None:
        return driver
    from browser_tools import browser
    return browser


def _call(driver, action, ctx=None, **kw):
    try:
        raw = driver(action, ctx=ctx, **kw)
    except Exception as e:
        return {"ok": False, "error": str(e)}
    if isinstance(raw, dict):
        return raw
    try:
        got = json.loads(raw)
        return got if isinstance(got, dict) else {"ok": False,
                                                  "error": str(raw)[:200]}
    except (TypeError, ValueError):
        return {"ok": False, "error": str(raw)[:200]}


# ------------------------------------------------------------ storage
def gmail_login_status(user_id: int) -> dict:
    """What Settings → Gmail login shows: is a Gmail login saved,
    and for which address? Never any password value — only the
    email, so the user can see which account is stored."""
    from logins import list_logins
    try:
        for entry in list_logins(user_id):
            if (entry.get("site") or "").strip().lower() == "gmail":
                return {"saved": True,
                        "email": entry.get("username") or "",
                        "login_id": entry.get("id")}
    except Exception:
        pass
    return {"saved": False, "email": "", "login_id": None}


def save_gmail_login(user_id: int, email: str, password: str) -> dict:
    """Save the user's Gmail email + password, encrypted per-user
    in the v33 vault (site "Gmail"). Same address saves over the
    old password instead of duplicating. Returns {"ok": True,
    "email": ...} or {"ok": False, "error": ...}."""
    from logins import save_login
    email = (email or "").strip()
    if not email or "@" not in email:
        return {"ok": False,
                "error": "That does not look like an email address."}
    if "gmail.com" not in email.lower() \
            and "googlemail.com" not in email.lower():
        return {"ok": False,
                "error": "Use a Gmail address (ending gmail.com)."}
    if not password:
        return {"ok": False, "error": "Password is empty."}
    try:
        login_id = save_login(user_id, "Gmail", email, password)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"Could not save: {e}"}
    return {"ok": True, "email": email, "login_id": login_id}


def delete_gmail_login(user_id: int) -> dict:
    """Delete the saved Gmail login. True when one was removed."""
    from logins import delete_login
    status = gmail_login_status(user_id)
    if not status.get("saved"):
        return {"ok": False, "error": "No Gmail login saved."}
    ok = delete_login(user_id, status["login_id"])
    return {"ok": bool(ok)}


def gmail_login_saved(user_id: int) -> bool:
    return bool(gmail_login_status(user_id).get("saved"))


# ------------------------------------------------------------ session
def gmail_session_status(ctx, driver=None):
    """Is Gmail signed in in the browser right now? Opens the
    inbox and reads what the page shows. Returns one of:
    {"signed_in": True} / {"signed_in": False, "needs_sign_in":
    True} / {"signed_in": False, "needs_verification": True, ...}
    / {"signed_in": False, "error": ...}."""
    drv = _driver(driver, ctx)
    opened = _call(drv, "open", url=GMAIL_INBOX_URL, ctx=ctx)
    if not opened.get("ok"):
        return {"signed_in": False,
                "error": opened.get("error", "Could not open Gmail.")}
    got = _call(drv, "text", ctx=ctx)
    text = (got.get("text") or "").lower()
    title = (got.get("title") or "").lower()
    if "compose" in text and "inbox" in text:
        return {"signed_in": True}
    if any(m in text for m in _VERIFY_MARKERS):
        return {"signed_in": False, "needs_verification": True,
                "error": ("Google asked for a security check — "
                          "finish it in your browser once, then ask "
                          "again.")}
    if "sign in" in text or "sign in" in title \
            or "create your google account" in text:
        return {"signed_in": False, "needs_sign_in": True,
                "error": "Gmail is not signed in yet."}
    return {"signed_in": False,
            "error": "Gmail did not open as expected — try again."}


def gmail_sign_in(ctx, driver=None):
    """Sign in to Gmail with the saved login (2-step Google flow).
    In production this runs browser_tools.gmail_sign_in (real
    browser, vault credentials, never via the generic fill tool).
    `driver` is only for tests: a fake driver serving canned
    sign-in pages, driven through the same steps. Returns the
    gmail_sign_in result dict."""
    if driver is not None:
        # Test seam: drive the fake sign-in pages through the
        # driver interface (open / fill / click / text).
        opened = _call(driver, "open", url=GMAIL_INBOX_URL, ctx=ctx)
        if not opened.get("ok"):
            return {"ok": False,
                    "error": opened.get("error", "Could not open Gmail.")}
        got = _call(driver, "text", ctx=ctx)
        text = (got.get("text") or "").lower()
        if "compose" in text and "inbox" in text:
            return {"ok": True, "already": True}
        if any(m in text for m in _VERIFY_MARKERS):
            return {"ok": False, "needs_verification": True,
                    "error": "Google asked for a security check."}
        if "sign in" not in text:
            return {"ok": False,
                    "error": "Gmail did not show a sign-in page."}
        return {"ok": False, "needs_sign_in": True,
                "error": ("Fake driver: sign-in steps are covered by "
                          "the browser_tools.gmail_sign_in unit tests, "
                          "not by this seam.")}
    from browser_tools import gmail_sign_in as _real_sign_in
    raw = _real_sign_in(ctx)
    try:
        got = json.loads(raw) if isinstance(raw, str) else raw
        return got if isinstance(got, dict) else {"ok": False,
                                                  "error": str(raw)[:200]}
    except (TypeError, ValueError):
        return {"ok": False, "error": str(raw)[:200]}


def ensure_gmail_signed_in(ctx, driver=None):
    """Make sure the Gmail browser session is signed in: check the
    inbox, sign in with the saved login when needed. Returns
    {"ok": True} or {"ok": False, "needs_verification": bool,
    "error": ...} — the caller says the error plainly in chat."""
    status = gmail_session_status(ctx, driver=driver)
    if status.get("signed_in"):
        return {"ok": True}
    if status.get("needs_verification"):
        return {"ok": False, "needs_verification": True,
                "error": status.get("error", "")}
    if not gmail_login_saved(ctx.user_id if ctx is not None else None):
        return {"ok": False,
                "error": ("No Gmail login saved — save your Gmail "
                          "email + password in Settings → Gmail login "
                          "first.")}
    signed = gmail_sign_in(ctx, driver=driver)
    if signed.get("ok"):
        return {"ok": True}
    return {"ok": False,
            "needs_verification": bool(signed.get("needs_verification")),
            "error": signed.get("error", "Gmail sign-in failed.")}


# ------------------------------------------------------------ reading
def _parse_search_text(text: str, n: int):
    """Best-effort parse of a Gmail search page's visible text
    into [{from, subject, date, snippet}]. The web page's text
    is messy, so each non-empty line group becomes one row when
    it looks like a message; anything else is kept as a snippet.
    Rows are newest-first as Gmail shows them."""
    rows = []
    lines = [ln.strip() for ln in (text or "").splitlines()
             if ln.strip()]
    # Skip Gmail's own chrome lines.
    skip = ("compose", "inbox", "search mail", "primary", "social",
            "promotions", "settings", "sign in", "google account")
    body = [ln for ln in lines
            if ln.lower() not in skip and len(ln) > 1]
    i = 0
    while i < len(body) and len(rows) < n:
        sender = body[i]
        subject = body[i + 1] if i + 1 < len(body) else ""
        snippet = body[i + 2] if i + 2 < len(body) else ""
        rows.append({"from": sender, "subject": subject,
                     "date": "", "snippet": snippet})
        i += 3
    return rows


def gmail_browser_search(ctx, query: str, n: int = 5, driver=None):
    """Search Gmail through the browser session (fallback when
    OAuth is not connected). Returns {"results": [...]} or
    {"error": ...} — the error says plainly what to do (save the
    login, finish verification) instead of a how-to guide."""
    ready = ensure_gmail_signed_in(ctx, driver=driver)
    if not ready.get("ok"):
        return {"error": ready.get("error", "Gmail is not signed in.")}
    drv = _driver(driver, ctx)
    url = GMAIL_SEARCH_URL.format(
        urllib.parse.quote(str(query or "").strip() or "in:inbox"))
    opened = _call(drv, "open", url=url, ctx=ctx)
    if not opened.get("ok"):
        return {"error": opened.get("error", "Could not open Gmail.")}
    got = _call(drv, "text", ctx=ctx)
    text = got.get("text") or ""
    if "compose" not in text.lower() and "inbox" not in text.lower():
        return {"error": "Gmail did not open the search — try again."}
    rows = _parse_search_text(text, n)
    return {"results": rows}


def gmail_browser_otp(ctx, minutes: int = 15, driver=None):
    """Newest OTP / verification code visible in Gmail through
    the browser session (fallback when OAuth is not connected).
    Returns {"code", "from", "subject"} or None. Honest limit:
    the web page does not reliably show when a message arrived,
    so this is the NEWEST code Gmail shows — the 15-minute rule
    is best-effort here, and the user should check it arrived
    just now."""
    found = gmail_browser_search(
        ctx, "OTP OR verification OR code", n=5, driver=driver)
    if found.get("error"):
        return {"error": found["error"]}
    for row in found.get("results") or []:
        hay = f"{row.get('subject', '')} {row.get('snippet', '')}"
        m = _CODE_RE.search(hay)
        if m:
            return {"code": m.group(1),
                    "from": row.get("from", ""),
                    "subject": row.get("subject", ""),
                    "note": ("Newest code Gmail shows in the browser "
                             "— check it arrived just now; the web "
                             "page does not show exact times.")}
    return None


# ------------------------------------------------------------ agent entry points
def gmail_search_for_user_browser(ctx, query: str, n: int = 5):
    """Agent-facing Gmail search via the browser session (used
    when OAuth is not connected). Raises ValueError with a plain
    message when Gmail cannot be read this way."""
    found = gmail_browser_search(ctx, query, n)
    if found.get("error"):
        raise ValueError(found["error"])
    return found.get("results") or []


def gmail_otp_for_user_browser(ctx, minutes: int = 15):
    """Agent-facing OTP via the browser session (used when OAuth
    is not connected). Returns the code dict or None. Raises
    ValueError with a plain message when Gmail cannot be read."""
    found = gmail_browser_otp(ctx, minutes)
    if isinstance(found, dict) and found.get("error"):
        raise ValueError(found["error"])
    return found
