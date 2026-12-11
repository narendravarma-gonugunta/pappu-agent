"""Live in-app browser (v37) — Pappu's browser, live AND takeable over.

The user asked for a browser like Muse's own live browser: a real
browser running in the cloud that opens pages, signs in with saved
logins, clicks and fills forms — and shows the live page to the
user as it works, letting them watch AND take over (click/type in
the page themselves) at any time.

What v36 already had: the Browser view (menu → 🌐 Browser) showed
a live screenshot + URL + one line of what Pappu was doing — but
screenshot-only. You could watch; you could not touch.

v37.1: every function here runs on browser_tools' ONE browser
thread — Playwright's sync API dies when driven from a web
request thread (the v37 live failure: "Connection closed while
reading from the driver"), so the wrappers below route each call
there. The bodies never touch the page from a request thread.

What v37 adds — the takeover, all through the Browser view:
- Tap the screenshot: clicks that point in the live page (the tap
  is mapped from the picture onto the page by viewport size).
- Type box: types into whatever field is focused on the page.
- Address bar: go to any https:// address.
- Back / Stop: go back a page, or close the browser.
- Auto sign-in (browser_tools.maybe_auto_sign_in): when the
  browser lands on a login page for a site saved in Settings →
  Saved Logins, it signs in with that saved login by itself —
  whether Pappu drove there or the user tapped there.

The session itself is the same one Pappu's `browse` tool drives
(browser_tools): one Chromium per server process, one user's
profile at a time, screenshots after every step. The Browser view
polls /api/browser/view every 2 seconds and shows the latest
screenshot — one per step, not a video stream, so it stays light
on the free server.

GUARDRAILS (same as browser_tools, and they apply here too):
- A user tap is the user's OWN click — like clicking in their own
  browser. Pappu never clicks submit / send / pay on its own:
  agent-driven consequential clicks still need confirm=True or
  the auto-submit gate, exactly as before.
- Typing into a PASSWORD field is refused here — passwords only
  ever come from the saved-login vault (auto sign-in), never typed
  through this box, never from chat. A verification CODE (2FA)
  is not a password, so typing a code into a code box works.
- Typing is never logged: the step line says "You typed into
  the page", never what was typed.
- Bot-checks / CAPTCHAs still need the user — the browser never
  works around them, and a blocked page says so plainly.
- Everything here is session-gated (web.py do_POST requires a
  signed-in user) and per-user: a tap only ever touches the
  browser running under YOUR profile.
"""

from browser_tools import (_STATE, _close_browser, _ensure_page,
                           _on_browser_thread, _record_step,
                           browser_view_state, get_page,
                           maybe_auto_sign_in, page_viewport)

# Typing is for short text into a field (a search box, a code box,
# a form field) — not for pasting documents.
_TYPE_MAX = 500


def _try_auto(page, ctx):
    """Auto sign-in after a navigation, best effort. Returns the
    result dict when something happened (signed in / needs 2FA /
    wrong password), else None. Never raises."""
    try:
        result = maybe_auto_sign_in(page, ctx)
    except Exception:
        return None
    if result.get("reason") in ("no_browser", "no_url",
                                "no_login_form", "no_saved_login",
                                "already_tried"):
        return None
    return result


def _state_after(page, ctx, label):
    """Record this step (fresh screenshot + URL + action line)
    and return the Browser view state for the response."""
    _record_step(page, ctx, label)
    state = browser_view_state(ctx)
    state["ok"] = True
    return state


def _page_or_error(ctx):
    """The live page for this user, or (None, error dict) when no
    browser is open for them. Tap / type / back never start a
    browser on their own — the address bar (live_go) does."""
    page = get_page(ctx)
    if page is None:
        return None, {
            "ok": False,
            "error": ("The browser is not open — open a page with "
                      "the address bar above, or ask Pappu to open "
                      "a site in chat.")}
    return page, None


def live_go(ctx, url):
    """Go to an address from the Browser view's address bar.
    v37.1: runs on the one browser thread (see browser_tools) —
    Playwright's sync API dies when driven from a request thread.
    The body lives in _live_go_impl below."""
    return _on_browser_thread(lambda: _live_go_impl(ctx, url))


def _live_go_impl(ctx, url):
    """live_go()'s body — only ever runs on the browser thread.
    Starts the browser when it is not open yet. Validates the
    address, navigates, then auto sign-in if it is a login page
    for a saved site."""
    url = (url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return {"ok": False,
                "error": "Type a full address starting with https://"}
    try:
        page = _ensure_page(ctx=ctx)
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1000)
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"Could not open {url}: {e}"}
    auto = _try_auto(page, ctx)
    state = _state_after(page, ctx, f"You opened {page.url}")
    if auto:
        state["auto_sign_in"] = auto
    return state


def live_tap(ctx, x_frac, y_frac):
    """Tap the screenshot at fractions (0..1) of the picture.
    v37.1: runs on the one browser thread. Body: _live_tap_impl."""
    return _on_browser_thread(
        lambda: _live_tap_impl(ctx, x_frac, y_frac))


def _live_tap_impl(ctx, x_frac, y_frac):
    """live_tap()'s body — only ever runs on the browser thread.
    Mapped onto the live page by viewport size, then clicked
    with the real mouse. A tap is the user's own click."""
    try:
        x = float(x_frac)
        y = float(y_frac)
    except (TypeError, ValueError):
        return {"ok": False, "error": "Tap needs a point on the page."}
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        return {"ok": False, "error": "That tap is outside the page."}
    page, err = _page_or_error(ctx)
    if err:
        return err
    vp = page_viewport(page)
    px = int(x * vp["width"])
    py = int(y * vp["height"])
    try:
        page.mouse.click(px, py)
        page.wait_for_timeout(1000)
    except Exception as e:
        return {"ok": False, "error": f"Could not tap there: {e}"}
    auto = _try_auto(page, ctx)
    state = _state_after(page, ctx, f"You tapped the page ({px}, {py})")
    if auto:
        state["auto_sign_in"] = auto
    return state


def live_type(ctx, text):
    """Type into whatever field is focused on the live page.
    v37.1: runs on the one browser thread. Body: _live_type_impl."""
    return _on_browser_thread(lambda: _live_type_impl(ctx, text))


def _live_type_impl(ctx, text):
    """live_type()'s body — only ever runs on the browser thread.
    Refuses a password field outright — passwords only ever come
    from the saved-login vault. The typed text is never logged."""
    text = (text or "")
    if not text.strip():
        return {"ok": False, "error": "Type something first."}
    if len(text) > _TYPE_MAX:
        text = text[:_TYPE_MAX]
    page, err = _page_or_error(ctx)
    if err:
        return err
    try:
        focused = page.evaluate(
            "() => { const el = document.activeElement; if (!el) "
            "return {}; return {tag: (el.tagName || ''), "
            "type: (el.type || ''), name: (el.name || ''), "
            "id: (el.id || '')}; }")
    except Exception:
        focused = {}
    if str((focused or {}).get("type", "")).lower() == "password":
        return {"ok": False,
                "error": ("That is a password field — Pappu never "
                          "types passwords. Save the login in "
                          "Settings → Saved Logins and the browser "
                          "signs in by itself.")}
    try:
        page.keyboard.type(text)
        page.wait_for_timeout(500)
    except Exception as e:
        return {"ok": False, "error": f"Could not type there: {e}"}
    return _state_after(page, ctx, "You typed into the page")


def live_back(ctx):
    """Go back one page in the live browser. v37.1: runs on the
    one browser thread. Body: _live_back_impl."""
    return _on_browser_thread(lambda: _live_back_impl(ctx))


def _live_back_impl(ctx):
    """live_back()'s body — only ever runs on the browser thread.
    No history to go back to is not an error — the current page
    is just shown."""
    page, err = _page_or_error(ctx)
    if err:
        return err
    try:
        page.go_back(wait_until="domcontentloaded", timeout=15000)
        page.wait_for_timeout(800)
    except Exception:
        pass
    return _state_after(page, ctx, "You went back")


def live_stop(ctx):
    """Close the live browser (only when it is this user's
    browser) and clear their Browser view. v37.1: runs on the
    one browser thread. Body: _live_stop_impl."""
    return _on_browser_thread(lambda: _live_stop_impl(ctx))


def _live_stop_impl(ctx):
    """live_stop()'s body — only ever runs on the browser thread."""
    user_id = ctx.user_id if ctx is not None else None
    if _STATE.get("user_id") == user_id:
        _close_browser()
    try:
        from browser_tools import _VIEWS
        _VIEWS.pop(user_id, None)
    except Exception:
        pass
    return {"ok": True, "closed": True}
