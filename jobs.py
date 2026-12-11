"""Job-apply helper: find roles, score them, tailor CV text, prepare the
application.

HONEST LIMIT — read this before using:
- This agent FINDS roles, SCORES them honestly, and PREPARES everything
  (tailored CV text, cover-letter draft, screening answers).
- It can also SUBMIT an application by itself — but ONLY through the
  auto-submit gate (auto_submit.py, v30): the user must have turned
  auto-submit ON in their own Settings, and the job must pass every
  gate condition (posted within 48h, non-voice role, nearly
  suitable after honest tailoring — the fit score no longer gates
  at 100 — salary GBP 34,000 (or the advertised maximum when
  lower), UK-only, no invented skills, no duplicate risk, no human
  step needed). Sponsorship is not a filter. Casino roles always
  need the user's own decision.
- Real application forms may still need his login, an OTP, or a
  browser session with his sign-in — the agent has no passwords and
  never asks for OTPs. Where a form needs one of those, the agent says
  so; everywhere else it tells him plainly: "you need to click submit
  yourself — here is everything ready to paste."
- It never claims a submission happened without confirmation evidence.
- Salary (decided 8 Dec 2026): the expectation is GBP 34,000 —
  state GBP 34,000 on applications. Guard: when a role's
  advertised maximum is below GBP 34,000, state the advertised
  maximum instead, never above the role's budget (the Allica Bank /
  Moneybox lesson — a fixed figure above budget cost roles).
"""

from tools import job_search, load_profile, score_job

def _cv_summary(profile: dict) -> str:
    """CV summary built from the user's own profile experience.
    Blank-safe: with no experience recorded, only the target role
    and skills are used. (The old hardcoded summary for the previous
    single user has been removed — it does not belong in shared code.)
    """
    hunt = (profile or {}).get("job_hunt") or {}
    bits = []
    role = (hunt.get("target_role") or "").strip()
    if role:
        bits.append(role)
    for exp in (hunt.get("experience") or []):
        if isinstance(exp, dict):
            title = exp.get("title") or exp.get("role") or ""
            org = exp.get("company") or exp.get("org") or ""
            dates = exp.get("dates") or exp.get("period") or ""
            line = " ".join(p for p in (title, f"at {org}" if org else "",
                                        f"({dates})" if dates else "") if p)
            if line:
                bits.append(line)
        elif isinstance(exp, str) and exp.strip():
            bits.append(exp.strip())
    skills = hunt.get("skills") or []
    if skills:
        bits.append("Skills: " + ", ".join(str(s) for s in skills))
    edu = (hunt.get("education") or [])
    for e in edu:
        if isinstance(e, dict):
            line = " ".join(p for p in (e.get("degree") or "",
                                        e.get("institution") or "",
                                        e.get("dates") or "") if p)
            if line:
                bits.append(line)
        elif isinstance(e, str) and e.strip():
            bits.append(e.strip())
    return ". ".join(bits) if bits else "No CV details recorded yet."


def _screening_answers(profile: dict, salary_stated: str = "") -> dict:
    """Screening answers from the user's own profile only.
    Blank fields stay blank — never filled with another person's data.
    salary_stated: the salary to state — GBP 34,000 (the user's
    expectation), or the role's advertised maximum when it is
    below GBP 34,000. Never a figure above the role's budget."""
    hunt = (profile or {}).get("job_hunt") or {}
    salary = (salary_stated or "").strip()
    if not salary:
        salary = "As advertised for the role"
    return {
        "name": (profile or {}).get("name") or "",
        "location": (profile or {}).get("location") or "",
        "address": (profile or {}).get("address") or "",
        "phone": (profile or {}).get("phone") or "",
        "email": (profile or {}).get("email_cv") or "",
        "right_to_work": (hunt.get("visa") or ""),
        "available": "Immediately",
        "salary_expectation": salary,
        "notice": "Available immediately; no pre-booked holidays.",
        "disability": "",
    }


def find_roles(keywords="Fraud Analyst", location="UK", n=8):
    """Find live-looking roles. Check the posting date on the employer's
    own page before applying — only roles posted in the last 48 hours."""
    return job_search(keywords, location, n)


def tailor_cv(job_description: str, profile: dict | None = None,
              llm_tailor=None) -> dict:
    """Tailor the CV summary/bullets to a job description, using ONLY his
    real experience. Never invents skills. llm_tailor, if given, is a
    callable(job_description, base_cv, profile) -> str for a better rewrite.
    """
    profile = profile or load_profile()
    score = score_job(job_description, profile)
    base_cv = _cv_summary(profile)

    if llm_tailor is not None:
        try:
            text = llm_tailor(job_description, base_cv, profile)
            if text and text.strip():
                return {"tailored_cv": text.strip(), "score": score,
                        "source": "llm"}
        except Exception:
            pass

    # Offline fallback: reorder + emphasise matched skills honestly.
    matched = score["matched_skills"]
    emphasis = ""
    if matched:
        emphasis = ("Key strengths for this role: " + ", ".join(matched) + ". ")
    return {"tailored_cv": emphasis + base_cv, "score": score,
            "source": "offline"}


def prepare_application(job_title: str, company: str, job_description: str,
                        job_url: str = "", hr_contact: str | None = None,
                        profile: dict | None = None,
                        llm_tailor=None,
                        salary_stated: str = "",
                        ctx=None) -> dict:
    """Prepare everything for one application. Returns a ready-to-use pack.

    hr_contact: only pass a REAL HR contact found in the user's email
    or the application confirmation. Never guess an HR address.
    salary_stated: the salary to state — GBP 34,000 (the user's
    expectation), or the role's advertised maximum when it is below
    GBP 34,000. Defaults to "As advertised for the role" when not
    given. Never pass a figure above the role's budget.
    ctx: the calling user's context (optional) — only used to count
    this preparation in their activity log (counts only, no details).
    """
    profile = profile or load_profile()
    tailored = tailor_cv(job_description, profile, llm_tailor)
    score = tailored["score"]

    cover_letter = None
    if hr_contact:
        name = (profile.get("name") or "friend")
        loc = (profile.get("location") or "").strip()
        cover_letter = (
            f"Dear Hiring Team,\n\nI am applying for the {job_title} role "
            f"at {company}. {_cv_summary(profile)}\n\n"
            f"My CV is attached. Thank you for your consideration.\n\n"
            f"Best regards,\n{name}\n"
            f"{profile.get('phone', '')} | {profile.get('email_cv', '')}"
            + (f"\nBased in {loc}." if loc else "")
        )

    pack = {
        "job_title": job_title,
        "company": company,
        "job_url": job_url,
        "score": score,
        "tailored_cv": tailored["tailored_cv"],
        "salary_stated": (salary_stated or "").strip()
                         or "As advertised for the role",
        "cover_letter": cover_letter,
        "cover_letter_note": (
            "Cover letter included only because a real HR contact was given. "
            "Never send a cover letter to a guessed address."
            if hr_contact else
            "No cover letter — no real HR contact known for this company. "
            "Do not guess one."),
        "screening_answers": _screening_answers(profile, salary_stated),
        "submission": (
            "READY TO APPLY — with auto-submit ON in your Settings "
            "and this job passing the auto-submit gate, the agent can "
            "click submit on the employer's form for you (and logs it "
            "for your review). With auto-submit OFF, open the job link, "
            "paste the tailored CV text, use the screening answers "
            "above, and submit it yourself (you may need to sign in / "
            "enter an OTP). Tell the agent once it is submitted so it "
            "can record it."),
        "rules_applied": (profile.get("job_hunt") or {}).get("rules", []),
    }
    # Activity log (counts only — no job details are recorded).
    if ctx is not None:
        try:
            from activity import record_event
            record_event(ctx.user_id, "jobs", ok=True)
        except Exception:
            pass
    return pack
