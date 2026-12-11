"""Free tools for Pappu (multi-user). Standard library only — no paid services.

- web_search: DuckDuckGo HTML (free, no key).
- job_search: searches public job boards / company career pages via web search.
- score_job: honest keyword-based fit estimate against the profile (NOT an
  employer's ATS score — say so wherever the number is shown).
- memory / todos: tiny local JSON store (memory.json). No passwords, ever.

Multi-user: every profile/memory function takes an optional UserContext
(ctx). When ctx is given, ALL reads/writes go to that user's own folder
(data/users/<user_id>/). When ctx is None (local CLI use only), the
legacy single-user files next to these .py files are used. The web
server ALWAYS passes ctx — never rely on the legacy path there.
"""

import html
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path


def app_dir() -> Path:
    """Folder holding the agent's files (profile.json, memory.json).

    Normal run: the folder with these .py files. Frozen .exe run
    (PyInstaller onefile): the folder with Pappu.exe — the .py files
    live in a temp folder then, so __file__ would point somewhere
    useless and unwritable.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE = app_dir()
MEMORY_FILE = BASE / "memory.json"
PROFILE_FILE = BASE / "profile.json"


# ---------------------------------------------------------------- profile
def _profile_file(ctx=None):
    if ctx is not None:
        return ctx.data_dir / "profile.json"
    return PROFILE_FILE


def _memory_file(ctx=None):
    if ctx is not None:
        return ctx.data_dir / "memory.json"
    return MEMORY_FILE


def load_profile(ctx=None):
    """Load a profile. With ctx: that user's own profile.json (blank
    template fields are fine — callers must tolerate empty values).
    Without ctx: the legacy file next to this module (CLI use only)."""
    path = _profile_file(ctx)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_profile(profile, ctx=None):
    with open(_profile_file(ctx), "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------- memory
def load_memory(ctx=None):
    path = _memory_file(ctx)
    if not path.exists():
        return {"facts": [], "preferences": [], "todos": []}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {
            "facts": [], "preferences": [], "todos": []}
    except (OSError, ValueError):
        return {"facts": [], "preferences": [], "todos": []}


def save_memory(data, ctx=None):
    with open(_memory_file(ctx), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def remember_fact(fact: str, ctx=None) -> str:
    data = load_memory(ctx)
    fact = fact.strip()
    if fact and fact not in data.setdefault("facts", []):
        data["facts"].append(fact)
        save_memory(data, ctx)
        return f"Remembered: {fact}"
    return "Already known."


def add_todo(text: str, ctx=None) -> str:
    data = load_memory(ctx)
    data.setdefault("todos", []).append({"text": text.strip(), "done": False})
    save_memory(data, ctx)
    return f"Added to-do: {text.strip()}"


def list_todos(ctx=None) -> str:
    data = load_memory(ctx)
    todos = data.get("todos", [])
    if not todos:
        return "No to-dos. You're all clear."
    lines = []
    for i, t in enumerate(todos, 1):
        mark = "x" if t.get("done") else " "
        lines.append(f"{i}. [{mark}] {t.get('text', '')}")
    return "\n".join(lines)


def done_todo(index: int, ctx=None) -> str:
    data = load_memory(ctx)
    todos = data.get("todos", [])
    if 1 <= index <= len(todos):
        todos[index - 1]["done"] = True
        save_memory(data, ctx)
        return f"Done: {todos[index - 1].get('text', '')}"
    return "No to-do with that number."


# ---------------------------------------------------------------- web search
def _fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", "ignore")


def _parse_ddg(page: str, n: int) -> list:
    results = []
    for m in re.finditer(
        r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?(?:class="result__snippet"[^>]*>(.*?)</a>)?',
        page, re.S,
    ):
        link, title, snippet = m.groups()
        title = re.sub(r"<[^>]+>", "", html.unescape(title or "")).strip()
        snippet = re.sub(r"<[^>]+>", "", html.unescape(snippet or "")).strip()
        if title and link:
            results.append({"title": title, "url": link, "snippet": snippet})
        if len(results) >= n:
            break
    return results


def _parse_bing(page: str, n: int) -> list:
    import base64
    results = []
    snippets = re.findall(r'b_caption[^>]*>(.*?)</p>', page, re.S)
    for i, m in enumerate(re.finditer(
            r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', page, re.S)):
        link, title = m.groups()
        title = re.sub(r"<[^>]+>", "", html.unescape(title or "")).strip()
        link = html.unescape(link)
        # Bing wraps real URLs in /ck/a?...&u=<base64>
        um = re.search(r"[?&]u=([A-Za-z0-9_-]+)", link)
        if um:
            try:
                val = um.group(1)
                if val.startswith("a1"):  # Bing's 2-char prefix
                    val = val[2:]
                padded = val + "=" * (-len(val) % 4)
                link = base64.urlsafe_b64decode(padded).decode("utf-8", "ignore")
            except Exception:
                pass
        snippet = ""
        if i < len(snippets):
            snippet = re.sub(r"<[^>]+>", "", html.unescape(snippets[i])).strip()
        if title and link.startswith("http"):
            results.append({"title": title, "url": link, "snippet": snippet})
        if len(results) >= n:
            break
    return results


def web_search(query: str, n: int = 5) -> list:
    """Free web search, no key. Tries DuckDuckGo HTML, falls back to Bing.
    Returns [{title, url, snippet}]."""
    try:
        results = _parse_ddg(_fetch(
            "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)), n)
        if results:
            return results
    except Exception:
        pass
    try:
        results = _parse_bing(_fetch(
            "https://www.bing.com/search?q=" + urllib.parse.quote(query)), n)
        if results:
            return results
    except Exception as e:
        return [{"title": "Search failed", "url": "",
                 "snippet": f"Could not search (network blocked?): {e}"}]
    return [{"title": "No results", "url": "",
             "snippet": f"No web results found for: {query}"}]


def search_text(query: str, n: int = 5) -> str:
    """Same as web_search but as readable text (for the LLM tool loop)."""
    lines = []
    for r in web_search(query, n):
        lines.append(f"- {r['title']}\n  {r['url']}\n  {r['snippet']}")
    return "\n".join(lines)


# ---------------------------------------------------------------- job search
JOB_BOARDS = ["reed.co.uk", "indeed.co.uk", "linkedin.com/jobs",
              "greenhouse.io", "workable.com", "totaljobs.com"]


def job_search(keywords: str, location: str = "UK", n: int = 8) -> list:
    """Search public job boards for roles. Returns [{title, url, snippet}].

    This only FINDS roles. Applying still needs the employer's own form —
    many need his login / OTP / a browser session, which this agent cannot
    do for him. See jobs.py prepare_application().
    """
    query = f"{keywords} jobs {location} fraud OR KYC OR AML OR compliance"
    seen, out = set(), []
    for r in web_search(query, n):
        if r["url"] and r["url"] not in seen:
            seen.add(r["url"])
            out.append(r)
    return out


def _contains_term(text: str, term: str) -> bool:
    """Word-aware match: short terms (e.g. 'R') need word boundaries,
    otherwise a single letter would match inside any word."""
    term = term.lower()
    if len(term) <= 3:
        return re.search(r"\b" + re.escape(term) + r"\b", text) is not None
    return term in text


def score_job(job_text: str, profile: dict | None = None) -> dict:
    """Honest keyword fit estimate (0-100) against the user's real CV profile.

    This is OUR estimate from the job text, not the employer's ATS score.
    A low score means: do not apply unless the user explicitly overrides.
    Blank profile fields are fine — an empty skills list just scores
    the base 40, and empty never_claim means no penalties.
    """
    profile = profile or load_profile()
    hunt = profile.get("job_hunt") or {}
    text = (job_text or "").lower()

    skill_hits, skill_miss = [], []
    for skill in hunt.get("skills") or []:
        (skill_hits if str(skill).lower() in text else skill_miss).append(skill)

    never_hits = [s for s in (hunt.get("never_claim") or [])
                  if _contains_term(text, str(s))]

    # Experience keywords from real jobs
    exp_words = ["fraud", "transaction monitoring", "investigat",
                 "kyc", "onboarding", "compliance", "risk", "escalat"]
    exp_hits = sum(1 for w in exp_words if w in text)

    base = 40
    score = base + len(skill_hits) * 6 + exp_hits * 3 - len(never_hits) * 8
    score = max(0, min(100, score))

    return {
        "score_estimate": score,
        "matched_skills": skill_hits,
        "missing_skills": skill_miss,
        "skills_in_job_he_does_not_have": never_hits,
        "note": ("Estimate only — not the employer's ATS score. "
                 "Standing rule (9 Dec 2026): apply when nearly "
                 "suitable after honest tailoring (50+); the score "
                 "does not gate at 100. Non-voice roles only, "
                 "posted within the last 48 hours, sponsorship is "
                 "not a filter."),
    }
