"""LinkedIn job applying for Pappu (multi-user) — v36.

The user asked: not only Easy Apply — the app must also go into
companies' career portals and apply (see portals_apply.py).
This module is the LinkedIn half.

HONEST LIMITS — read before relying on it:
- There is NO official LinkedIn API for applying to jobs. This
  works through the app's real browser (Playwright, system libs
  via nixpacks.toml since v34), signed in with the LinkedIn login
  the user saved in their own Saved Logins vault (v33) — see
  browser_tools.vault_login. The generic `fill` tool still never
  types passwords; the vault login is the one narrow exception.
- LinkedIn detects bots. The flow starts SLOW: a daily cap
  (default 5/day, changeable in Settings → Jobs) and human-like
  pauses (3–8s) between actions. A bot check / login wall stops
  the flow plainly — it is never worked around.
- Every step is gated by the same rules as Muse's applying:
  48-hour posting (verified on the job page), non-voice roles
  only, nearly suitable after honest tailoring (the fit score no
  longer gates at 100; never invent skills), salary GBP 34,000
  (or the advertised maximum when lower), sponsorship is not a
  filter, UK only, no casino employers, no duplicate resubmits,
  cover letters only to real HR contacts. Nothing is
  ever claimed "submitted" without confirmation proof, and every
  attempt (submitted / blocked / needs_human / unconfirmed) is
  logged in the user's own auto-submit log for morning review.
- With auto-submit OFF the flow fills the form and stops before
  the submit click — the user reviews and clicks submit
  themselves in the browser.

All browser calls go through `driver` (browser_tools.browser in
production). Tests pass a fake driver serving canned pages — no
live LinkedIn traffic ever happens in tests.
"""

import json
import re

from apply_common import (
    detect_ats,
    fill_application_form,
    find_confirmation,
    get_daily_cap,
    is_linkedin_job_url,
    linkedin_job_id,
    linkedin_search_url,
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

# Job titles the user hunts for (fraud / financial crime / KYC).
LINKEDIN_TITLES = (
    "Fraud Analyst",
    "Fraud Investigator",
    "Transaction Monitoring Analyst",
    "Financial Crime Analyst",
    "KYC Analyst",
    "AML Analyst",
    "Onboarding Analyst",
)


def _driver(driver, ctx):
    """The real browser driver, or the fake one tests pass in."""
    if driver is not None:
        return driver
    from browser_tools import browser
    return browser


def _call(driver, action, ctx=None, **kw):
    """One driver call, parsed to a dict ({} on garbage)."""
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


# ------------------------------------------------------------ status
def linkedin_status(ctx):
    """What the Settings → Jobs section shows: LinkedIn login
    saved? auto-apply on? daily cap? today's counts? Never any
    password value — only whether a login is saved."""
    from auto_submit import auto_submit_enabled, count_today_submissions
    from logins import list_logins
    from tools import load_profile
    profile = load_profile(ctx)
    saved = False
    username = ""
    try:
        for entry in list_logins(ctx.user_id):
            if "linkedin" in (entry.get("site") or "").lower():
                saved = True
                username = entry.get("username") or ""
                break
    except Exception:
        saved = False
    submitted, _blocked = today_counts(ctx)
    return {
        "linkedin_login_saved": saved,
        "linkedin_username": username,
        "auto_apply_on": auto_submit_enabled(profile),
        "daily_cap": get_daily_cap(profile),
        "today_submitted": submitted,
        "today_total": count_today_submissions(ctx),
    }


# ------------------------------------------------------------ search
def find_linkedin_jobs(keywords: str = "Fraud Analyst", ctx=None,
                       driver=None, limit: int = 10):
    """Search LinkedIn (signed-in browser session) for recent
    fraud/AML/KYC roles in the UK. Returns [{title, company,
    url, posted}] — posted is the raw "x hours ago" text when
    the page shows it. Only the search page is read; each job is
    verified on its own page by apply_linkedin_job before any
    application. Returns {"error": ...} when LinkedIn blocks the
    browser or no session is signed in."""
    from browser_tools import vault_login
    drv = _driver(driver, ctx)
    url = linkedin_search_url(keywords)
    opened = _call(drv, "open", url=url, ctx=ctx)
    if not opened.get("ok"):
        return {"error": opened.get("error", "Could not open LinkedIn.")}
    text = (opened.get("text_preview") or "")
    title = (opened.get("title") or "")
    if looks_like_bot_check(text, title):
        return {"error": "LinkedIn showed a bot check — stopped. "
                         "Try again later; never work around it."}
    if looks_like_login_wall(text, title):
        login = vault_login("linkedin", ctx=ctx)
        try:
            login = json.loads(login) if isinstance(login, str) else login
        except (TypeError, ValueError):
            login = {"ok": False, "error": "Login failed."}
        if not login.get("ok"):
            return {"error": login.get("error") or
                    "LinkedIn needs a sign-in — save your LinkedIn "
                    "login in Settings → Saved Logins first."}
        opened = _call(drv, "open", url=url, ctx=ctx)
        if not opened.get("ok"):
            return {"error": opened.get("error", "Could not open LinkedIn.")}
        text = (opened.get("text_preview") or "")
    links = _call(drv, "links", selector="a[href*='/jobs/view/']", ctx=ctx)
    jobs, seen = [], set()
    for item in (links.get("links") or []):
        href = (item.get("href") or "").split("?")[0]
        if not is_linkedin_job_url(href) or href in seen:
            continue
        seen.add(href)
        title_text = (item.get("text") or "").strip()
        jobs.append({"title": title_text, "company": "",
                     "url": href, "posted": ""})
        if len(jobs) >= limit:
            break
    if not jobs:
        return {"error": "No jobs found on that LinkedIn search — "
                         "the page may have loaded empty. Try again."}
    return {"jobs": jobs}


# ------------------------------------------------------------ apply
def _read_page(drv, ctx):
    """Current page title + text via the driver."""
    got = _call(drv, "text", ctx=ctx)
    return (got.get("title", ""), got.get("text", ""))


def _parse_job_page(text: str, title: str):
    """Best-effort title / company / salary / JD from a LinkedIn
    job page's visible text. Missing pieces stay blank — the
    caller decides what is still usable."""
    company = ""
    for line in (text or "").splitlines():
        line = line.strip()
        if line and len(line) < 80 and "·" in line:
            company = line.split("·")[0].strip()
            break
    job_title = (title or "").replace(" | LinkedIn", "").strip()
    if " hiring " in job_title:
        job_title = job_title.split(" hiring ", 1)[1].strip()
    return {"title": job_title, "company": company,
            "salary_text": text or "", "job_text": text or ""}


def _gate_job(job, profile, ctx):
    """Run the auto-submit gate for one job dict. Returns
    (allowed, reasons). require_auto_submit=False: every safety
    rule still applies (48h, non-voice, nearly suitable, salary,
    UK, no invented skills,
    no casino, no duplicates) — only the toggle itself is not
    required, because with auto-submit OFF this flow fills the
    form and stops before the submit click for the user to review.
    The submit click is still refused unless the toggle is ON."""
    from auto_submit import check_auto_submit
    return check_auto_submit(job, profile, ctx, require_auto_submit=False)


def apply_linkedin_job(job_url: str, profile=None, ctx=None,
                       driver=None, title: str = "", company: str = "",
                       pace_fn=None):
    """Apply to one LinkedIn job through the browser (Easy Apply).

    Returns a result dict — always one of:
    {"ok": True, "status": "submitted", "confirmation": ...}
    {"ok": False, "status": "blocked"|"needs_human"|"unconfirmed",
     "reason": ...}
    Every outcome is also written to the user's auto-submit log
    (log_auto_submission) so the morning review sees it. Nothing
    is ever claimed submitted without confirmation proof.
    pace_fn: tests pass a recorder instead of real sleeping.
    """
    from auto_submit import (
        already_applied,
        approve_submission,
        auto_submit_enabled,
        check_auto_submit,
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

    if not is_linkedin_job_url(url):
        return _fail("blocked", "That is not a LinkedIn job URL.")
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
    # --- open the job page (log in first when LinkedIn asks) ---
    opened = _call(drv, "open", url=url, ctx=ctx)
    if not opened.get("ok"):
        return _fail("blocked",
                     f"Could not open the job page: "
                     f"{opened.get('error', '')[:150]}")
    page_title, text = _read_page(drv, ctx)
    if looks_like_bot_check(text, page_title):
        return _fail("needs_human", "LinkedIn showed a bot check — "
                                    "stopped. Try again later.")
    if looks_like_login_wall(text, page_title):
        login = vault_login("linkedin", ctx=ctx)
        try:
            login = json.loads(login) if isinstance(login, str) else login
        except (TypeError, ValueError):
            login = {"ok": False, "error": "Login failed."}
        if login.get("needs_2fa"):
            return _fail("needs_human", login.get("error") or
                         "LinkedIn asked for a verification code.")
        if not login.get("ok"):
            return _fail("needs_human", login.get("error") or
                         "LinkedIn needs a sign-in first.")
        pace(3, 6, sleep_fn=pace_fn)
        opened = _call(drv, "open", url=url, ctx=ctx)
        if not opened.get("ok"):
            return _fail("blocked", "Could not reopen the job page "
                                    "after sign-in.")
        page_title, text = _read_page(drv, ctx)
    # --- verify the role on its own page + score it ---
    parsed = _parse_job_page(text, page_title)
    job_title = title or parsed["title"] or "LinkedIn role"
    job_company = company or parsed["company"] or ""
    result["job_title"] = job_title
    result["company"] = job_company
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
    allowed, reasons = _gate_job(job, profile, ctx)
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
    # --- Easy Apply (or point at the company portal) ---
    clicked = _call(drv, "click", text="Easy Apply", ctx=ctx)
    if not clicked.get("ok"):
        links = _call(drv, "links", ctx=ctx)
        portal_url = ""
        for item in (links.get("links") or []):
            href = item.get("href") or ""
            txt = (item.get("text") or "").lower()
            if ("apply" in txt and href
                    and "linkedin.com" not in href):
                portal_url = href
                break
        note = ("This role does not use Easy Apply — it applies on "
                "the company site.")
        if portal_url:
            note += f" Company portal: {portal_url} — ask me to " \
                    "apply there with portal_apply."
        return _fail("needs_human", note)
    pace(3, 6, sleep_fn=pace_fn)
    # --- walk the Easy Apply steps ---
    for _step in range(8):
        page_title, text = _read_page(drv, ctx)
        if looks_like_bot_check(text, page_title):
            return _fail("needs_human", "LinkedIn showed a bot check "
                                        "mid-application — stopped.")
        low = text.lower()
        if "submit application" in low or "review your application" in low:
            break
        filled = fill_application_form(drv, answers, cv_path, ctx)
        pace(2, 5, sleep_fn=pace_fn)
        nxt = _call(drv, "click", text="Next", ctx=ctx)
        if not nxt.get("ok"):
            nxt = _call(drv, "click", text="Continue", ctx=ctx)
        if not nxt.get("ok"):
            nxt = _call(drv, "click", text="Review", ctx=ctx)
        if not nxt.get("ok"):
            break
        pace(3, 6, sleep_fn=pace_fn)
    else:
        return _fail("needs_human", "The Easy Apply flow went past "
                                    "8 steps without reaching Review — "
                                    "stopped so nothing is half-submitted.")
    page_title, text = _read_page(drv, ctx)
    if "submit application" not in text.lower():
        return _fail("needs_human", "Could not reach the Review step — "
                                    "the form may need a question the "
                                    "agent cannot answer. Check it in "
                                    "the browser.")
    if not auto_submit_enabled(profile):
        result["reason"] = ("Form is filled and ready in the browser — "
                            "auto-submit is OFF, so review it and click "
                            "Submit yourself.")
        return _log("needs_human", note=result["reason"])
    # --- the submit click itself (gate approval already registered) ---
    submitted_click = _call(drv, "click", text="Submit application",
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
                    note="LinkedIn Easy Apply")
    result["reason"] = ("Submit was clicked but no confirmation "
                        "appeared on the page — treating this as "
                        "unconfirmed, not submitted.")
    return _log("unconfirmed", note=result["reason"])
