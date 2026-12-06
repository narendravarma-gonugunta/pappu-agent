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

Use:
  check_auto_submit(job, profile, ctx) -> (allowed, reasons)
  log_auto_submission(job, salary, status, confirmation, note, ctx)
  record_submission_result(job_url, status, confirmation, ctx)
"""

import json
from datetime import datetime, timezone
from pathlib import Path

from tools import app_dir

# Employers / sectors that ALWAYS block auto-submit: gambling.
# Matched case-insensitively against company + title + job text.
CASINO_KEYWORDS = (
    "torrero", "betty", "grosvenor", "casino", "gambling",
    "bingo", "slots", "sportsbook", "poker",
)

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
    haystack = " ".join(str(job.get(k) or "") for k in
                        ("title", "company", "job_text", "description",
                         "url")).lower()
    return any(kw in haystack for kw in CASINO_KEYWORDS)


def _is_uk(location: str) -> bool:
    loc = (location or "").lower()
    return any(m in loc for m in _UK_MARKERS)


def check_auto_submit(job: dict, profile: dict, ctx=None):
    """Gate a job for auto-submit.

    job fields: title, company, url, location, posted_within_48h
    (bool — caller-verified on the employer's own page), ats_score
    (int, honest estimate), salary_stated (str), salary_source
    ("advertised" or "fixed"), invented_skills (bool),
    hr_contact_verified (bool — True when a cover letter is sent only
    to a real HR contact; False is fine when NO cover letter is sent),
    duplicate_risk (bool), needs_human_step (bool).
    Also reads: job_text/description (for the casino check) and
    cover_letter_included (bool, default False — when False the HR
    check is skipped because no cover letter is sent).

    Returns (allowed: bool, reasons: list[str]). Every block has a
    plain reason; allowed has an empty reasons list.
    """
    job = job or {}
    reasons = []

    # The flag is read ONLY from the calling user's own profile.
    if not auto_submit_enabled(profile):
        reasons.append(
            "Auto-submit is OFF for you — turn it on in Settings "
            "first (your own toggle; it is off by default).")
    if _is_casino(job):
        reasons.append(
            "Casino / gambling employer — auto-submit never applies "
            "to these; you decide per role.")
    if not job.get("posted_within_48h"):
        reasons.append(
            "Role was not verified as posted within the last 48 hours "
            "on the employer's own page.")
    try:
        ats = int(job.get("ats_score") or 0)
    except (TypeError, ValueError):
        ats = 0
    if ats < 100:
        reasons.append(
            f"Honest fit estimate is {ats}, not 100 — auto-submit "
            "needs a 100 estimate.")
    salary = (job.get("salary_stated") or "").strip()
    if job.get("salary_source") != "advertised" or not salary:
        reasons.append(
            "Salary must be the role's advertised salary (not a fixed "
            "figure) and must be stated.")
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
