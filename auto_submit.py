"""Auto-submit gate + log for job applications (multi-user, v30).

Auto-submit is OFF BY DEFAULT for every user. Each user enables it
themselves from their own Settings toggle, which writes
permissions.auto_submit (bool) into THEIR OWN profile.json only.
The flag is NEVER inherited from the owner, NEVER copied between
users, and NEVER read from a server env var. A missing key means OFF.

The gate (check_auto_submit) allows a submission ONLY when every
condition holds; anything else blocks with a plain reason. Casino /
gambling employers ALWAYS block — those need the user's own decision
per role. Every submission attempt (submitted / blocked /
unconfirmed / needs_human) is logged as one JSON line in the CALLING
user's own data dir (auto_submit_log.jsonl) — logs never leak
between users.

Salary (decided 8 Dec 2026): the expectation is GBP 34,000 —
salary_source "fixed_34000" is allowed ONLY when the stated
figure is £34,000. When a role's advertised maximum is below
£34,000 the stated figure is that maximum instead, with
salary_source "advertised". A stated figure above the advertised
maximum is never allowed (Allica Bank / Moneybox lesson).

Fit + voice (standing rules, 9 Dec 2026): the old honest-fit-100
gate is gone — the fit score no longer gates at 100. A role counts
as NEARLY SUITABLE at an honest estimate of 50+ after tailoring;
below that it is not nearly suitable and the gate blocks. Roles
whose main work is voice (telephone / call-centre duties) ALWAYS
block. Sponsorship is NOT a filter and is never checked here —
the user applies sponsor or not, answering visa questions honestly.

Approvals (v36): when the gate allows a job, approve_submission()
registers (user_id, job URL) for this process only. A submit click
is honoured only when is_approved() finds that approval for the
same site as the page being clicked — one user's approval never
authorises another user's click, and an approval for one site
never authorises a click on a different site.

Use:
  check_auto_submit(job, profile, ctx) -> (allowed, reasons)
  log_auto_submission(job, salary, status, confirmation, note, ctx)
  record_submission_result(job_url, status, confirmation, ctx)
"""

import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from tools import app_dir

# The user's salary expectation (decided 8 Dec 2026).
TARGET_SALARY_GBP = 34000

# Nearly-suitable floor (9 Dec 2026): the fit estimate no longer
# gates at 100. At or above this, a role is nearly suitable after
# honest tailoring; below it, the gate blocks with a plain reason.
MIN_NEARLY_SUITABLE_FIT = 50

# Employers / sectors that ALWAYS block auto-submit: gambling.
# The keyword list lives in apply_common.CASINO_KEYWORDS (one
# source of truth); _is_casino below uses it.

# Location strings that count as UK.
_UK_MARKERS = (
    "uk", "united kingdom", "london", "england", "scotland",
    "wales", "northern ireland", "remote (uk)",
)

# Where the log lives for CLI-only use (no ctx). With ctx it lives in
# the calling user's own data dir instead — never here.
_LOG_NAME = "auto_submit_log.jsonl"


def auto_submit_enabled(profile: dict) -> bool:
    """True ONLY when THIS user's own profile has
    permissions.auto_submit == True. Missing key or False means OFF."""
    perms = (profile or {}).get("permissions") or {}
    return bool(perms.get("auto_submit"))


def _is_casino(job: dict) -> bool:
    # One source of truth: apply_common.is_casino (same list the
    # portal flow uses on the URL before opening anything).
    from apply_common import is_casino
    haystack = " ".join(str(job.get(k) or "") for k in
                        ("title", "company", "job_text", "description",
                         "url")).lower()
    return is_casino(haystack)


def _is_uk(location: str) -> bool:
    loc = (location or "").lower()
    return any(m in loc for m in _UK_MARKERS)


def check_auto_submit(job: dict, profile: dict, ctx=None,
                      require_auto_submit: bool = True):
    """Gate a job for auto-submit.

    job fields: title, company, url, location, posted_within_48h
    (bool — caller-verified on the employer's own page), ats_score
    (int, honest estimate — nearly suitable is 50+, the score no
    longer gates at 100), voice_role (bool — True when the main
    work is telephone/call-centre duties; also detected from
    title + job_text), salary_stated (str), salary_source
    ("advertised" when the stated figure IS the advertised maximum,
    or "fixed_34000" when it is the GBP 34,000 expectation),
    invented_skills (bool),
    hr_contact_verified (bool — True when a cover letter is sent only
    to a real HR contact; False is fine when NO cover letter is sent),
    duplicate_risk (bool), needs_human_step (bool).
    Also reads: job_text/description (casino + voice checks) and
    cover_letter_included (bool, default False — when False the HR
    check is skipped because no cover letter is sent).
    Sponsorship is deliberately NOT a field and never checked:
    it is not a filter (standing rule, 11 Dec 2026).

    require_auto_submit: True (default) means the gate also requires
    this user's auto-submit toggle to be ON — that is the gate for
    the agent's own submit decisions. The LinkedIn / portal flows
    pass False: they still enforce every safety rule (48h, nearly
    suitable, non-voice, salary, UK, no invented skills, no casino,
    no duplicates) but with auto-submit OFF they fill the form and
    stop before the submit click, so the user reviews and clicks
    submit themselves. The submit click itself is still refused
    unless auto-submit is ON (see browser_tools.browser).

    Returns (allowed: bool, reasons: list[str]). Every block has a
    plain reason; allowed has an empty reasons list.
    """
    job = job or {}
    reasons = []

    # The flag is read ONLY from the calling user's own profile.
    if require_auto_submit and not auto_submit_enabled(profile):
        reasons.append(
            "Auto-submit is OFF for you — turn it on in Settings "
            "first (your own toggle; it is off by default).")
    if _is_casino(job):
        reasons.append(
            "Casino / gambling employer — auto-submit never applies "
            "to these; you decide per role.")
    # Non-voice rule (9 Dec 2026): voice-led roles always block.
    # The caller may flag voice_role directly; the title + job text
    # are also scanned so a missed flag cannot slip a call-centre
    # role through.
    voice = bool(job.get("voice_role"))
    if not voice:
        try:
            from apply_common import looks_like_voice_role
            voice = looks_like_voice_role(
                " ".join(str(job.get(k) or "") for k in
                         ("title", "job_text", "description")))
        except Exception:
            voice = False
    if voice:
        reasons.append(
            "Voice role — the main work is telephone / call-centre "
            "duties. Non-voice roles only; you decide per role if "
            "you want an exception.")
    if not job.get("posted_within_48h"):
        reasons.append(
            "Role was not verified as posted within the last 48 hours "
            "on the employer's own page.")
    try:
        ats = int(job.get("ats_score") or 0)
    except (TypeError, ValueError):
        ats = 0
    if ats < MIN_NEARLY_SUITABLE_FIT:
        reasons.append(
            f"Honest fit estimate is {ats} — below "
            f"{MIN_NEARLY_SUITABLE_FIT} it is not nearly suitable, "
            "even after honest tailoring. The score does not need "
            "to be 100; it needs to be a real near-match.")
    salary = (job.get("salary_stated") or "").strip()
    source = job.get("salary_source")
    salary_ok = False
    if source == "advertised" and salary:
        # The stated figure is the advertised maximum (the cap case
        # when it is below the GBP 34,000 expectation).
        salary_ok = True
    elif source == "fixed_34000":
        # The GBP 34,000 expectation — allowed ONLY when the stated
        # figure really is £34,000.
        try:
            from apply_common import salary_amount
            salary_ok = salary_amount(salary) == TARGET_SALARY_GBP
        except Exception:
            salary_ok = False
    if not salary_ok:
        reasons.append(
            "Salary must be stated as GBP 34,000 (the user's "
            "expectation), or as the role's advertised maximum when "
            "it is below GBP 34,000 — never above the role's budget.")
    if not _is_uk(job.get("location") or ""):
        reasons.append(
            "Location is not UK — auto-submit is UK roles only.")
    if job.get("invented_skills"):
        reasons.append(
            "Invented skills detected — never apply with skills the "
            "user does not have.")
    if job.get("cover_letter_included") and not job.get("hr_contact_verified"):
        reasons.append(
            "Cover letter included but no verified real HR contact — "
            "cover letters go only to real HR contacts.")
    if job.get("duplicate_risk"):
        reasons.append(
            "Duplicate risk — this role may already have been applied "
            "to; never resubmit.")
    if job.get("needs_human_step"):
        reasons.append(
            "Needs a human step (CAPTCHA, verification link, email "
            "tap, or a login the agent cannot do) — you do that part.")
    return (not reasons), reasons


def _log_path(ctx=None) -> Path:
    if ctx is not None:
        return Path(ctx.data_dir) / _LOG_NAME
    return app_dir() / _LOG_NAME


def log_auto_submission(job, salary_stated, status, confirmation,
                        note="", ctx=None):
    """Append one JSON line to the CALLING user's own log.

    status: "submitted" | "blocked" | "unconfirmed" | "needs_human".
    confirmation: what proof exists (e.g. the confirmation text or
    reference shown after submit), or "" when there is none.
    Returns the entry dict that was written.
    """
    job = job or {}
    entry = {
        "time": datetime.now(timezone.utc).isoformat(),
        "job_title": job.get("title", ""),
        "company": job.get("company", ""),
        "job_url": job.get("url", ""),
        "salary_stated": salary_stated or "",
        "status": status,
        "confirmation": confirmation or "",
        "note": note or "",
    }
    path = _log_path(ctx)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    # Activity log: only a real submission counts (counts only — no
    # job details are recorded here either).
    if status == "submitted" and ctx is not None:
        try:
            from activity import record_event
            record_event(ctx.user_id, "auto_submit", ok=True)
        except Exception:
            pass
    # Experience log: which application packs got submitted, by
    # company (outcomes only — no job details, no private data).
    if status == "submitted" and ctx is not None:
        try:
            from experience import record_experience
            record_experience("application", "submitted",
                              {"company": job.get("company", "")}, ctx)
        except Exception:
            pass
    return entry


def record_submission_result(job_url, status, confirmation, ctx=None):
    """Update the matching log entry (by job_url) with the final
    status + confirmation proof. Returns True when an entry was
    updated, False when no matching entry exists in THIS user's log.
    """
    path = _log_path(ctx)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    updated = False
    out = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            out.append(line)
            continue
        if not updated and entry.get("job_url") == job_url:
            entry["status"] = status
            entry["confirmation"] = confirmation or ""
            entry["time"] = datetime.now(timezone.utc).isoformat()
            updated = True
        out.append(json.dumps(entry, ensure_ascii=False))
    if not updated:
        return False
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return True


# ------------------------------------------------- approvals (v36)
# Gate approvals live only in this process: (user_id, job URL).
# A submit click is honoured only when an approval exists for the
# same site as the page being clicked. One user's approval never
# authorises another user's click; an approval for one site never
# authorises a click on a different site.
_APPROVED = set()


def approve_submission(user_id, url: str):
    """Register a gate approval for (user_id, job URL). Call only
    after check_auto_submit() allowed that exact job."""
    url = (url or "").strip()
    if url:
        _APPROVED.add((user_id, url))


def _same_site(url_a: str, url_b: str) -> bool:
    try:
        return bool(url_a and url_b) and (
            urlparse(url_a).netloc.lower()
            == urlparse(url_b).netloc.lower())
    except Exception:
        return False


def is_approved(user_id, page_url: str, job_url: str = None) -> bool:
    """True when this user has a gate approval for the page being
    clicked. With job_url given, the approval must match that job
    URL AND the browser must actually be on the job's site; without
    it, any approval of this user on the same site as page_url
    counts (the submit click usually happens on the application
    form, not the job page itself)."""
    if not page_url:
        return False
    for (uid, approved_url) in _APPROVED:
        if uid != user_id:
            continue
        if job_url:
            # The approval must match the named job URL AND the
            # browser must actually be on that job's site — an
            # approval for one site never authorises a click on a
            # different site, even when the model names the job URL.
            if (approved_url == job_url
                    or _same_site(approved_url, job_url)) \
                    and _same_site(page_url, job_url):
                return True
        elif _same_site(approved_url, page_url):
            return True
    return False


# ------------------------------------------------- log reading (v36)
def read_log_entries(ctx=None) -> list:
    """This user's auto-submit log entries (oldest first), parsed
    safely — a corrupt line is skipped, never fatal. Each entry is
    the dict log_auto_submission() wrote (title, company, url,
    salary, status, confirmation, note, time)."""
    path = _log_path(ctx)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    entries = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def already_applied(job_url: str, ctx=None) -> bool:
    """True when this user's log already has this job URL with a
    submitted or unconfirmed status — resubmitting would be a
    duplicate. Blocked / needs_human entries do NOT count: the
    user may still want to try that role themselves."""
    url = (job_url or "").strip()
    if not url:
        return False
    for entry in read_log_entries(ctx):
        if (entry.get("job_url") or "").strip() == url and \
                entry.get("status") in ("submitted", "unconfirmed"):
            return True
    return False


def count_today_submissions(ctx=None) -> int:
    """How many applications this user submitted today (UTC)."""
    today = datetime.now(timezone.utc).date().isoformat()
    return sum(1 for e in read_log_entries(ctx)
               if str(e.get("time", "")).startswith(today)
               and e.get("status") == "submitted")
