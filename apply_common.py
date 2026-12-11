"""Shared helpers for LinkedIn + career-portal job applying (v36).

Pure, testable logic lives here so the browser flows in
linkedin_apply.py and portals_apply.py stay thin:
- salary parsing + the GBP 34,000 rule (state GBP 34,000, or the
  advertised maximum when it is lower — never above the role's
  budget; the Allica Bank / Moneybox lesson),
- employer / ATS detection from a job URL,
- posted-date parsing + the 48-hour rule,
- human-like pacing between browser actions,
- a tailored CV file the browser can attach,
- a generic, label-driven application-form filler,
- confirmation detection after a submit click,
- the daily apply cap + today's counts (read from the
  auto-submit log — one log for every application, whatever the
  channel).

Nothing here touches the network or a real browser: every
browser call goes through the `driver` callable the flows are
given (browser_tools.browser in production, a fake in tests).
"""

import json
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path

# The user's salary expectation: GBP 34,000 (decided 8 Dec 2026,
# replacing the 6 Dec GBP 35,000 figure — the lower figure is the
# price of the entry route; never state above a role's budget).
TARGET_SALARY_GBP = 34000

# Daily cap for browser applying (LinkedIn restriction risk:
# LinkedIn detects bots — start slow). Default 5/day, the user
# can change it in Settings (Jobs section). 1..20.
DEFAULT_DAILY_CAP = 5
MIN_DAILY_CAP = 1
MAX_DAILY_CAP = 20

# --- salary -------------------------------------------------------
_AMOUNT_RE = re.compile(r"£\s*([\d,]+(?:\.\d+)?)\s*(k)?", re.IGNORECASE)


def parse_salary_gbp(text: str):
    """All GBP amounts in `text` as (min, max) ints, or (None, None).

    Understands "£34,000", "£30,000 - £38,000", "£32k" and
    "£32k–£38k". Anything that is not a £ figure is ignored —
    a $ or € salary is not a UK advertised figure for this rule.
    """
    amounts = []
    for m in _AMOUNT_RE.finditer(text or ""):
        try:
            value = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        if m.group(2):
            value *= 1000
        amounts.append(int(value))
    if not amounts:
        return (None, None)
    return (min(amounts), max(amounts))


def salary_to_state(advertised_text: str):
    """The salary figure to state for a role, and its source.

    Returns (stated, source):
    - no advertised £ figure -> ("£34,000", "fixed_34000")
    - advertised max below £34,000 -> ("£<max>", "advertised")
    - advertised max at/above £34,000 -> ("£34,000", "fixed_34000")
    The stated figure is NEVER above the role's advertised
    maximum — stating above budget is what got the Allica Bank
    and Moneybox applications rejected.
    """
    _lo, hi = parse_salary_gbp(advertised_text)
    if hi is None:
        return ("£34,000", "fixed_34000")
    if hi < TARGET_SALARY_GBP:
        return (f"£{hi:,}", "advertised")
    return ("£34,000", "fixed_34000")


def salary_amount(stated: str):
    """First £ amount in a stated salary string as an int, or None."""
    _lo, hi = parse_salary_gbp(stated)
    return hi


# --- employers / ATS ----------------------------------------------
# Employers / sectors that ALWAYS block auto-submit: gambling.
# Matched case-insensitively against a URL, company, title or job
# text. (auto_submit._is_casino uses this same list.)
CASINO_KEYWORDS = (
    "torrero", "betty", "grosvenor", "casino", "gambling",
    "bingo", "slots", "sportsbook", "poker", "casumo",
)


def is_casino(url_or_text: str) -> bool:
    """True when a URL or text mentions a casino / gambling
    employer — those roles always need the user's own decision
    per role and are never auto-submitted."""
    hay = (url_or_text or "").lower()
    return any(kw in hay for kw in CASINO_KEYWORDS)


# --- non-voice rule -------------------------------------------------
# Standing rule (9 Dec 2026): NON-VOICE roles only. A role whose
# MAIN work is telephone / call-centre / phone-based duties is out,
# however good the fit otherwise. Occasional calls as a minor part
# of an office role do not make it a voice role — the markers below
# name voice as the core duty, not an incidental mention.
_VOICE_MARKERS = (
    "call centre", "call center", "contact centre", "contact center",
    "telephone-based", "phone-based", "telephony",
    "inbound calls", "outbound calls", "handling calls",
    "answer calls", "answering calls", "taking calls",
    "calls per day", "high volume of calls", "volume of inbound",
    "telephone interviews", "phone interviews",
    "telesales", "cold calling", "cold calls",
    "customer calls", "merchant calls",
)


def looks_like_voice_role(text: str) -> bool:
    """True when a job title/description reads as voice-led work.

    Conservative by design: it fires on call-centre / telephony /
    inbound-outbound-call language, not on a passing mention of
    "occasional calls". The gate (auto_submit) blocks these; the
    user can still override a specific role by applying manually.
    """
    hay = (text or "").lower()
    return any(m in hay for m in _VOICE_MARKERS)


def detect_ats(url: str, page_text: str = ""):
    """Which application system a job URL belongs to, from the URL
    (and, when given, the page text). "other" means a company
    careers page the generic filler will try; "unknown" means the
    URL does not look like a job page at all."""
    u = (url or "").lower()
    t = (page_text or "").lower()
    if "linkedin.com" in u:
        return "linkedin"
    if "myworkdayjobs.com" in u or "workday" in u or "workday" in t:
        return "workday"
    if "greenhouse.io" in u or "greenhouse" in t:
        return "greenhouse"
    if "lever.co" in u or "jobs.lever.co" in u:
        return "lever"
    if "ashbyhq.com" in u or "ashby" in t:
        return "ashby"
    if "workable.com" in u:
        return "workable"
    if "smartrecruiters.com" in u:
        return "smartrecruiters"
    if "/job" in u or "/career" in u or "/vacanc" in u or "/apply" in u:
        return "other"
    return "unknown"


def is_linkedin_job_url(url: str) -> bool:
    u = (url or "").lower()
    return "linkedin.com/jobs/view/" in u or "linkedin.com/jobs/search" in u


def linkedin_job_id(url: str):
    m = re.search(r"/jobs/view/(\d+)", url or "")
    return m.group(1) if m else None


def linkedin_search_url(keywords: str, location: str = "United Kingdom"):
    """LinkedIn job search, most recent first, past 24 hours only
    (f_TPR=r86400) — past 24h is safely inside the 48-hour rule,
    and LinkedIn offers no 48-hour filter of its own."""
    import urllib.parse
    q = urllib.parse.urlencode({
        "keywords": keywords,
        "location": location,
        "f_TPR": "r86400",
        "sortBy": "DD",
    })
    return "https://www.linkedin.com/jobs/search/?" + q


# --- posted date / 48 hours ---------------------------------------
_DATE_RE = re.compile(
    r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r"[a-z]*\s+(\d{4})\b|\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r"[a-z]*\s+(\d{1,2}),?\s+(\d{4})\b",
    re.IGNORECASE)
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun",
     "jul", "aug", "sep", "oct", "nov", "dec"])}


def parse_posted_age_hours(text: str, now=None):
    """How old a posting looks, in hours, from page text — or None
    when the text gives no usable date.

    Understands "x minutes ago", "x hours ago", "x days ago" and
    explicit dates ("6 Dec 2026", "Dec 6, 2026"). "N days ago" is
    read as N*24 + 12 hours (the middle of that day's bucket) —
    deliberately conservative, so "2 days ago" (60h) fails the
    48-hour rule instead of sneaking through.
    """
    text = text or ""
    now = now or datetime.now(timezone.utc)
    low = text.lower()
    if "just now" in low or "moment ago" in low or "moments ago" in low:
        # A role posted seconds ago is 0 hours old — it is inside
        # the 48-hour window. (Without this, "just now" returned
        # None and the gate blocked a brand-new role.)
        return 0.0
    m = re.search(r"(\d+)\s*min(?:ute)?s?\s+ago", low)
    if m:
        return int(m.group(1)) / 60.0
    m = re.search(r"(\d+)\s*h(?:ou)?r?s?\s+ago", low)
    if m:
        return float(m.group(1))
    m = re.search(r"(\d+)\s*days?\s+ago", low)
    if m:
        return int(m.group(1)) * 24.0 + 12.0
    m = _DATE_RE.search(text)
    if m:
        try:
            if m.group(1):
                day, mon, year = (int(m.group(1)),
                                  _MONTHS[m.group(2).lower()[:3]],
                                  int(m.group(3)))
            else:
                mon, day, year = (_MONTHS[m.group(4).lower()[:3]],
                                  int(m.group(5)), int(m.group(6)))
            posted = datetime(year, mon, day, tzinfo=timezone.utc)
            return max(0.0, (now - posted).total_seconds() / 3600.0)
        except (ValueError, KeyError):
            return None
    return None


def within_48h(age_hours):
    """True only when the age is known and within 48 hours."""
    return age_hours is not None and age_hours <= 48.0


# --- pacing -------------------------------------------------------
def pace(min_s: float = 3.0, max_s: float = 8.0, sleep_fn=None):
    """Human-like pause between browser actions (LinkedIn detects
    bots — the flows never hammer a site). Returns the seconds
    waited. Tests pass their own sleep_fn to avoid real waiting."""
    wait = random.uniform(min_s, max_s)
    (sleep_fn or time.sleep)(wait)
    return wait


# --- daily cap ----------------------------------------------------
def get_daily_cap(profile: dict) -> int:
    """This user's LinkedIn/portal daily apply cap (default 5)."""
    hunt = (profile or {}).get("job_hunt") or {}
    try:
        cap = int(hunt.get("linkedin_daily_cap", DEFAULT_DAILY_CAP))
    except (TypeError, ValueError):
        cap = DEFAULT_DAILY_CAP
    return max(MIN_DAILY_CAP, min(MAX_DAILY_CAP, cap))


def set_daily_cap(profile: dict, cap) -> int:
    """Store the cap on the profile's job_hunt dict. Returns the
    clamped value actually stored."""
    try:
        cap = int(cap)
    except (TypeError, ValueError):
        cap = DEFAULT_DAILY_CAP
    cap = max(MIN_DAILY_CAP, min(MAX_DAILY_CAP, cap))
    hunt = profile.get("job_hunt")
    if not isinstance(hunt, dict):
        hunt = {}
        profile["job_hunt"] = hunt
    hunt["linkedin_daily_cap"] = cap
    return cap


def today_counts(ctx=None):
    """(submitted, blocked) application counts for today (UTC),
    read from THIS user's auto-submit log. Anything that is not
    a clean "submitted" does not spend the cap."""
    try:
        from auto_submit import read_log_entries
    except Exception:
        return (0, 0)
    today = datetime.now(timezone.utc).date().isoformat()
    submitted = blocked = 0
    for entry in read_log_entries(ctx):
        if not str(entry.get("time", "")).startswith(today):
            continue
        if entry.get("status") == "submitted":
            submitted += 1
        elif entry.get("status") in ("blocked", "needs_human"):
            blocked += 1
    return (submitted, blocked)


# --- CV file ------------------------------------------------------
def write_cv_file(profile: dict, tailored_text: str, ctx=None) -> str:
    """Write the tailored CV as a plain-text file the browser can
    attach to an application form (LinkedIn and most ATS boards
    accept .txt). Lives in THIS user's own uploads folder.
    Returns the file path."""
    from tools import app_dir
    if ctx is not None:
        folder = Path(ctx.data_dir) / "uploads"
    else:
        folder = app_dir() / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    name = (profile or {}).get("name") or "candidate"
    slug = re.sub(r"[^A-Za-z0-9]+", "-", name.strip().lower()).strip("-")
    path = folder / f"cv-{slug or 'candidate'}.txt"
    lines = []
    if name:
        lines.append(name)
    phone = (profile or {}).get("phone") or ""
    email = (profile or {}).get("email_cv") or ""
    contact = " | ".join(p for p in (phone, email) if p)
    if contact:
        lines.append(contact)
    loc = (profile or {}).get("location") or ""
    if loc:
        lines.append(loc)
    lines.append("")
    lines.append((tailored_text or "").strip())
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


# --- screening answers --------------------------------------------
def screening_answers(profile: dict, salary_stated: str = "") -> dict:
    """Answers for common application-form questions, from the
    user's own profile only. Blank fields stay blank — never
    filled with another person's data or a guess."""
    hunt = (profile or {}).get("job_hunt") or {}
    salary = (salary_stated or "").strip() or "£34,000"
    return {
        "full_name": (profile or {}).get("name") or "",
        "first_name": ((profile or {}).get("name") or "").split(" ")[0],
        "last_name": " ".join(
            ((profile or {}).get("name") or "").split(" ")[1:]),
        "email": (profile or {}).get("email_cv") or "",
        "phone": (profile or {}).get("phone") or "",
        "location": (profile or {}).get("location") or "",
        "address": (profile or {}).get("address") or "",
        "linkedin_url": (profile or {}).get("linkedin") or "",
        "right_to_work": (hunt.get("visa") or ""),
        "salary_expectation": salary,
        "notice_period": "Immediately",
        "sponsorship": "Yes — sponsorship needed after February 2028",
    }


# Label hints for the generic form filler: (answer key, label
# words to try, kind). "kind" is text / textarea / select.
# Yes/no questions are only filled when the hint set names the
# exact question — ambiguous ones are left for the user.
FORM_FIELDS = (
    ("full_name", ("full name", "your name", "name"), "text"),
    ("email", ("email address", "email"), "text"),
    ("phone", ("phone number", "mobile number", "phone"), "text"),
    ("location", ("location", "city", "current location"), "text"),
    ("address", ("address",), "text"),
    ("linkedin_url", ("linkedin", "linkedin url",
                      "linkedin profile"), "text"),
    ("salary_expectation", ("expected salary", "salary expectation",
                            "salary requirements", "desired salary",
                            "compensation"), "text"),
    ("notice_period", ("notice period", "when can you start",
                       "availability", "start date"), "text"),
    ("right_to_work", ("right to work", "authorised to work",
                       "authorized to work", "eligible to work",
                       "work authorisation", "work authorization"),
     "select"),
    ("sponsorship", ("sponsorship", "require sponsorship",
                     "need sponsorship", "visa sponsorship"), "select"),
)


def fill_application_form(driver, answers: dict, cv_path: str = "",
                          ctx=None):
    """Fill a generic application form through the driver.

    Tries each field by its label words (the driver's fill/select
    with label=). Fields with no value in `answers` are skipped,
    never guessed. Returns {"filled": [...], "unfilled": [...],
    "cv_attached": bool, "notes": [...]}. A field that cannot be
    found is reported, not faked — the caller decides whether the
    form is still submittable.
    """
    filled, unfilled, notes = [], [], []
    for key, hints, kind in FORM_FIELDS:
        value = (answers.get(key) or "").strip()
        if not value:
            continue
        done = False
        for hint in hints:
            try:
                if kind == "select":
                    raw = driver("select", label=hint, text=value,
                                 ctx=ctx)
                else:
                    raw = driver("fill", label=hint, text=value, ctx=ctx)
                got = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(got, dict) and got.get("ok"):
                    filled.append(key)
                    done = True
                    break
            except Exception:
                continue
        if not done:
            unfilled.append(key)
    cv_attached = False
    if cv_path:
        try:
            raw = driver("upload", selector="input[type='file']",
                         path=cv_path, ctx=ctx)
            got = json.loads(raw) if isinstance(raw, str) else raw
            cv_attached = bool(isinstance(got, dict) and got.get("ok"))
            if not cv_attached:
                notes.append("CV upload did not work: " +
                             str((got or {}).get("error", ""))[:120])
        except Exception as e:
            notes.append(f"CV upload failed: {e}")
    return {"filled": filled, "unfilled": unfilled,
            "cv_attached": cv_attached, "notes": notes}


# --- confirmation -------------------------------------------------
_CONFIRM_MARKERS = (
    "application submitted",
    "application sent",
    "application received",
    "thank you for applying",
    "thanks for applying",
    "successfully applied",
    "application complete",
    "you've applied",
    "you have applied",
    "application was submitted",
)


def find_confirmation(page_text: str) -> str:
    """The confirmation proof on a page after a submit click, or
    "" when there is none. Returns the matching line (capped) —
    callers only ever claim 'submitted' when this is non-empty."""
    for line in (page_text or "").splitlines():
        low = line.strip().lower()
        if any(m in low for m in _CONFIRM_MARKERS):
            return line.strip()[:200]
    # A bare reference / application ID also counts as proof.
    m = re.search(
        r"(application\s*(id|reference|number)|reference\s*(no|number)?)"
        r"\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\-]{4,})",
        page_text or "", re.IGNORECASE)
    if m:
        return m.group(0).strip()[:200]
    return ""


def looks_like_bot_check(page_text: str, title: str = "") -> str:
    """The bot-check / login-wall marker on a page, or ''."""
    hay = ((title or "") + " " + (page_text or "")[:2000]).lower()
    for marker in ("captcha", "verify you are human",
                   "verify you are a human", "you are a human",
                   "verify you're human", "are you a robot",
                   "checking your browser", "access denied",
                   "unusual traffic", "verify your identity"):
        if marker in hay:
            return marker
    return ""


def looks_like_login_wall(page_text: str, title: str = "") -> bool:
    """True when the page is a sign-in wall, not the content."""
    hay = ((title or "") + " " + (page_text or "")[:1500]).lower()
    return ("sign in" in hay and
            ("log in to" in hay or "sign in to continue" in hay
             or "join now" in hay or "create an account" in hay
             or "to continue" in hay))


def extract_text_between(text: str, start: str, end: str = "") -> str:
    """Rough slice of page text between two markers (best effort)."""
    low = (text or "").lower()
    i = low.find(start.lower())
    if i < 0:
        return ""
    j = low.find(end.lower(), i + len(start)) if end else len(text)
    if j < 0:
        j = len(text)
    return text[i:j].strip()
