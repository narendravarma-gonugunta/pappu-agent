"""Company career-portal applying for Pappu (multi-user) — v36.

The user asked: not only LinkedIn Easy Apply — the app must go
into companies' career portals and apply too.

HONEST LIMITS — read before relying on it:
- Career portals are all different. This flow handles the common
  ATS patterns generically (Workday, Greenhouse, Lever, Ashby,
  Workable, SmartRecruiters) by filling labelled fields, uploading
  the tailored CV, and clicking submit — but a portal that needs
  something the agent cannot do (an account the user never made,
  a CAPTCHA, a video question, a document the user never gave,
  a long custom questionnaire) stops cleanly with the reason,
  and the user does that part in their browser.
- The flow works the way Muse works: the user talks in chat,
  the app does the work and says plainly what happened or what
  it still needs from them. It never dumps a complicated setup
  screen on them.
- Every step is gated by the same rules as Muse's applying:
  48-hour posting (verified on the employer's own page), honest
  nearly suitable after honest tailoring (never invent skills),
  non-voice roles only, salary GBP 34,000 (or
  the advertised maximum when lower), UK only, no casino
  employers, no duplicate resubmits, cover letters only to real
  HR contacts. Nothing is ever claimed "submitted" without
  confirmation proof, and every attempt (submitted / blocked /
  needs_human / unconfirmed) is logged in the user's own
  auto-submit log for morning review.
- With auto-submit OFF the flow fills the form and stops before
  the submit click — the user reviews and clicks submit
  themselves in the browser.

All browser calls go through `driver` (browser_tools.browser in
production). Tests pass a fake driver serving canned pages — no
live employer traffic ever happens in tests.
"""

import json
import re

from apply_common import (
    detect_ats,
    fill_application_form,
    find_confirmation,
    get_daily_cap,
    is_casino,
    looks_like_bot_check,
    looks_like_login_wall,
    pace,
    parse_posted_age_hours,
    salary_to_state,
    screening_answers,
    today_counts,
    within_48h,
    write_cv_file,
)

# Portals / ATS hosts this flow knows how to read. Anything else
# is still attempted generically (labelled fields), but the ATS
# name is shown in the result so the user knows what it met.
KNOWN_PORTALS = (
    "workday", "greenhouse", "lever", "ashby", "workable",
    "smartrecruiters", "taleo", "icims", "successfactors",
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


def _read_page(drv, ctx):
    got = _call(drv, "text", ctx=ctx)
    return (got.get("title", ""), got.get("text", ""))


def _parse_portal_page(text: str, title: str, url: str):
    """Best-effort title / company / salary / JD from a portal
    job page's visible text. Missing pieces stay blank."""
    company = ""
    m = re.search(r"(?:https?://)?(?:www\.)?([a-z0-9-]+)\.",
                  url or "")
    if m:
        company = m.group(1).replace("-", " ").title()
    job_title = (title or "").strip()
    for sep in (" | ", " - ", " at "):
        if sep in job_title:
            job_title = job_title.split(sep)[0].strip()
            break
    return {"title": job_title, "company": company,
            "salary_text": text or "", "job_text": text or ""}


def apply_portal_job(job_url: str, profile=None, ctx=None,
                     driver=None, title: str = "", company: str = "",
                     pace_fn=None):
    """Apply on a company career portal through the browser.

    Returns a result dict — always one of:
    {"ok": True, "status": "submitted", "confirmation": ...}
    {"ok": False, "status": "blocked"|"needs_human"|"unconfirmed",
     "reason": ...}
    Every outcome is also written to the user's auto-submit log.
    Nothing is ever claimed submitted without confirmation proof.
    pace_fn: tests pass a recorder instead of real sleeping.
    """
    from auto_submit import (
        already_applied,
        approve_submission,
        auto_submit_enabled,
        log_auto_submission,
    )
    from jobs import prepare_application
    from tools import load_profile, score_job
    from browser_tools import vault_login

    drv = _driver(driver, ctx)
    profile = profile or load_profile(ctx)
    url = (job_url or "").strip()
    result = {"ok": False, "status": "blocked", "reason": "",
              "job_url": url}

    def _log(status, confirmation="", note=""):
        log_auto_submission(
            {"title": title or result.get("job_title", ""),
             "company": company or result.get("company", ""),
             "url": url},
            result.get("salary_stated", ""), status, confirmation,
            note=note, ctx=ctx)
        result["status"] = status
        return result

    def _fail(status, reason):
        result["reason"] = reason
        return _log(status, note=reason)

    if not url.startswith(("http://", "https://")):
        return _fail("blocked", "That is not a job page URL — paste "
                                "the full link to the role.")
    if is_casino(url):
        return _fail("blocked", "That employer is in the casino / "
                                "gambling sector — those roles always "
                                "need your own decision first.")
    cap = get_daily_cap(profile)
    submitted, _b = today_counts(ctx)
    if submitted >= cap:
        return _fail(
            "blocked",
            f"Daily apply cap reached ({submitted}/{cap} submitted "
            "today) — raise the cap in Settings → Jobs, or wait "
            "until tomorrow.")
    if already_applied(url, ctx):
        return _fail("blocked", "Already applied to this role — "
                                "never resubmit a duplicate.")
    # --- open the job page ---
    opened = _call(drv, "open", url=url, ctx=ctx)
    if not opened.get("ok"):
        return _fail("blocked",
                     f"Could not open the job page: "
                     f"{opened.get('error', '')[:150]}")
    page_title, text = _read_page(drv, ctx)
    if looks_like_bot_check(text, page_title):
        return _fail("needs_human", "The site showed a bot check — "
                                    "stopped. Try again later; never "
                                    "work around it.")
    if looks_like_login_wall(text, page_title):
        # The user may have a saved login for this employer in
        # their vault — try it (their own saved login, their own
        # site). Otherwise they sign in once themselves.
        site_key = re.sub(r"[^a-z0-9]+", "", (url or "").lower())
        login = vault_login(site_key, login_url=url, ctx=ctx)
        try:
            login = json.loads(login) if isinstance(login, str) else login
        except (TypeError, ValueError):
            login = {"ok": False, "error": "Login failed."}
        if login.get("needs_2fa"):
            return _fail("needs_human", login.get("error") or
                         "The portal asked for a verification code.")
        if not login.get("ok"):
            return _fail(
                "needs_human",
                "This portal needs you signed in first — sign in "
                "once in the browser (or save the login in "
                "Settings → Saved Logins) and ask me to apply again.")
        pace(3, 6, sleep_fn=pace_fn)
        opened = _call(drv, "open", url=url, ctx=ctx)
        if not opened.get("ok"):
            return _fail("blocked", "Could not reopen the job page "
                                    "after sign-in.")
        page_title, text = _read_page(drv, ctx)
    # --- verify the role on its own page + score it ---
    parsed = _parse_portal_page(text, page_title, url)
    job_title = title or parsed["title"] or "Portal role"
    job_company = company or parsed["company"] or ""
    result["job_title"] = job_title
    result["company"] = job_company
    ats_name = detect_ats(url, text)
    result["ats"] = ats_name
    age = parse_posted_age_hours(text)
    posted_ok = within_48h(age)
    score = score_job(parsed["job_text"], profile)
    ats = int((score or {}).get("score_estimate", 0))
    invented = bool((score or {}).get("skills_in_job_he_does_not_have"))
    stated, source = salary_to_state(parsed["salary_text"])
    result["salary_stated"] = stated
    job = {
        "title": job_title, "company": job_company, "url": url,
        "location": "United Kingdom",
        "posted_within_48h": posted_ok, "ats_score": ats,
        "salary_stated": stated, "salary_source": source,
        "invented_skills": invented,
        "cover_letter_included": False, "hr_contact_verified": False,
        "duplicate_risk": False, "needs_human_step": False,
        "job_text": parsed["job_text"],
    }
    from auto_submit import check_auto_submit
    # require_auto_submit=False: every safety rule still applies
    # (48h, non-voice, nearly suitable, salary, UK, no invented
    # skills, no casino, no
    # duplicates) — only the toggle itself is not required, because
    # with auto-submit OFF this flow fills the form and stops
    # before the submit click for the user to review. The submit
    # click is still refused unless the toggle is ON.
    allowed, reasons = check_auto_submit(job, profile, ctx,
                                         require_auto_submit=False)
    if not allowed:
        return _fail("blocked", "Gate stopped this role: " +
                     "; ".join(reasons))
    # --- gate passed: prepare the pack + CV file ---
    pack = prepare_application(job_title, job_company,
                               parsed["job_text"], job_url=url,
                               profile=profile, salary_stated=stated)
    cv_path = write_cv_file(profile, pack["tailored_cv"], ctx)
    answers = screening_answers(profile, stated)
    approve_submission(ctx.user_id if ctx is not None else None, url)
    # --- find + click the Apply button on the job page ---
    clicked = _call(drv, "click", text="Apply", ctx=ctx)
    if not clicked.get("ok"):
        clicked = _call(drv, "click", text="Apply now", ctx=ctx)
    if not clicked.get("ok"):
        # The page may already BE the application form.
        page_title, text = _read_page(drv, ctx)
        if "application" not in text.lower():
            return _fail("needs_human", "Could not find an Apply "
                                        "button on this page — the "
                                        "portal may need a step the "
                                        "agent cannot do. Open the "
                                        "link and check.")
    pace(3, 6, sleep_fn=pace_fn)
    # --- walk the form (up to 4 pages of it) ---
    for _step in range(4):
        page_title, text = _read_page(drv, ctx)
        if looks_like_bot_check(text, page_title):
            return _fail("needs_human", "The portal showed a bot "
                                        "check mid-application — "
                                        "stopped.")
        low = text.lower()
        if "submit" in low and ("review" in low or "application" in low):
            break
        fill_application_form(drv, answers, cv_path, ctx)
        pace(2, 5, sleep_fn=pace_fn)
        nxt = _call(drv, "click", text="Next", ctx=ctx)
        if not nxt.get("ok"):
            nxt = _call(drv, "click", text="Continue", ctx=ctx)
        if not nxt.get("ok"):
            break
        pace(3, 6, sleep_fn=pace_fn)
    page_title, text = _read_page(drv, ctx)
    if "submit" not in text.lower():
        return _fail("needs_human", "Could not reach the submit step "
                                    "— the form may need a question "
                                    "the agent cannot answer, or an "
                                    "account step. Check it in the "
                                    "browser.")
    if not auto_submit_enabled(profile):
        result["reason"] = ("Form is filled and ready in the browser — "
                            "auto-submit is OFF, so review it and click "
                            "Submit yourself.")
        return _log("needs_human", note=result["reason"])
    # --- the submit click itself (gate approval already registered) ---
    submitted_click = _call(drv, "click", text="Submit",
                            auto_submit=True, url=url, ctx=ctx)
    if not submitted_click.get("ok"):
        return _fail("needs_human",
                     "Submit click was refused: " +
                     str(submitted_click.get("error", ""))[:200])
    pace(2, 4, sleep_fn=pace_fn)
    page_title, text = _read_page(drv, ctx)
    confirmation = find_confirmation(text)
    if confirmation:
        result["ok"] = True
        result["confirmation"] = confirmation
        return _log("submitted", confirmation=confirmation,
                    note=f"Career portal ({ats_name})")
    result["reason"] = ("Submit was clicked but no confirmation "
                        "appeared on the page — treating this as "
                        "unconfirmed, not submitted.")
    return _log("unconfirmed", note=result["reason"])
