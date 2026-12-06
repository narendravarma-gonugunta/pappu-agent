"""Experience learning (multi-user, v30) — the agent's OWN
intelligence, built from outcomes, not just from teachings.

What already exists (kept): `nerchuko:` / `learn:` teachings
(learnings.json) and 500-chat memory recall.

NEW here: the agent records OUTCOMES of its own work in a
lightweight append-only log, per user, at
data/users/<user_id>/experience.jsonl — tail-read like memory (never
loaded whole into RAM), one JSON object per line:
  {time, kind, outcome, detail}
Kinds: "provider" (which provider/model answered fastest / failed for
which task type), "job_board" / "company" (replied vs never replied),
"tool" (which tools succeeded/failed and why), "application" (which
application packs got interview calls vs rejections).
Then it USES the log: preferred_order() deprioritises providers that
kept failing for a task type; experience_summary() warns about
companies/boards that never reply and remembers which application
styles got responses.

GUARDRAILS — these are enforced in code, not just promised:
- Outcomes and patterns ONLY. NEVER passwords, keys, OTPs, or
  private message contents. record_experience() scrubs anything that
  looks like a secret (API key, OTP, password, card number, long
  random token) to "[redacted]" before writing, and refuses details
  that are nothing but a secret.
- NOTHING in this log may change the user's job rules (48h, ATS 100,
  salary = advertised, no invented skills) or permissions. Learning
  from experience NEVER overrides the user's explicit instructions:
  it only reorders provider fallback and surfaces warnings.
- Per-user logs never leak between users: every function takes ctx
  and only touches that user's own file.

HONEST LIMIT: this is the agent learning from experience on top of
free frontier models (Gemini/Groq/etc.) — it is NOT training its own
model. Training/hosting a truly own model is not free and not
feasible on the user's laptop (Ollama was already rejected as too
slow; a self-hosted model would be slower and weaker than the free
frontier models). Its "own intelligence" = its memory + teachings +
experience, used to make better choices.
"""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from tools import app_dir

_LOG_NAME = "experience.jsonl"
_TAIL_LINES = 500  # memory-500 rule: never read more than this

KINDS = ("provider", "job_board", "company", "tool", "application",
         "other")
OUTCOMES = ("success", "fail", "no_reply", "interview", "rejected",
            "submitted", "slow", "fast")

# A secret is an actual credential, not the mere word "password".
# Same shape as agent.py's secret patterns, kept local so this module
# stays importable without the agent. Each label pattern consumes
# the VALUE after it too — scrubbing "password is" but leaving the
# password itself would be no scrub at all.
_SECRET_RE = re.compile(
    r"(password|passwd|pin|passcode)\s*(is|:|=)\s*\S+|"
    r"my password\b.{0,20}|"
    r"api[-_ ]?key\s*(is|:|=)\s*\S+|"
    r"\bapikey\b\s*(is|:|=)?\s*\S+|"
    r"secret\s+key\s*(is|:|=)\s*\S+|"
    r"(auth|access)\s+token\s*(is|:|=)\s*\S+|"
    r"\bcvv\b\s*(is|:|=)?\s*\d+|"
    r"card\s+number\s*(is|:|=)?\s*\d[\d\s\-]{11,18}|"
    r"bank\s+account\s+(number|no\.?)\s*(is|:|=)?\s*\S+|"
    r"my pin\b.{0,12}|"
    r"private\s+key\b.{0,40}|"
    r"\botp\b.{0,12}\d|"
    r"\b(sk|gsk|AIza|xox|ghp_)[A-Za-z0-9_\-]{8,}",
    re.I)
_TOKEN_RE = re.compile(
    r"\b(?=[A-Za-z0-9_\-]{20,})(?=.*[a-z])(?=.*[A-Z])(?=.*\d)"
    r"[A-Za-z0-9_\-]{20,}\b")
_OTP_RE = re.compile(r"\b\d{6}\b")
_LONG_HEX_RE = re.compile(r"\b[A-Fa-f0-9]{32,}\b")


def _scrub(text: str) -> str:
    """Redact anything that looks like a secret value. Returns the
    text with secret values replaced by [redacted]."""
    if not text:
        return ""
    out = _SECRET_RE.sub("[redacted]", text)
    out = _TOKEN_RE.sub("[redacted]", out)
    out = _OTP_RE.sub("[redacted]", out)
    out = _LONG_HEX_RE.sub("[redacted]", out)
    return out


def _looks_like_only_secret(detail) -> bool:
    """True when the detail is (almost) nothing but a secret — such
    an entry is refused outright instead of being stored scrubbed."""
    if isinstance(detail, dict):
        text = json.dumps(detail, ensure_ascii=False)
    else:
        text = str(detail or "")
    stripped = _scrub(text)
    # After scrubbing, almost nothing meaningful is left.
    meaningful = re.sub(r"\[redacted\]|\W", "", stripped)
    return len(meaningful) < 4


def _log_path(ctx=None) -> Path:
    if ctx is not None:
        return Path(ctx.data_dir) / _LOG_NAME
    return app_dir() / _LOG_NAME


def record_experience(kind: str, outcome: str, detail, ctx=None):
    """Append one outcome to the CALLING user's own experience log.

    kind: provider | job_board | company | tool | application | other.
    outcome: success | fail | no_reply | interview | rejected |
             submitted | slow | fast.
    detail: a short pattern (str) or a small dict of facts — e.g.
      {"provider": "groq", "task": "chat", "model": "gpt-oss-20b"}
      {"company": "Monzo", "note": "no reply in 14 days"}
    NEVER pass message contents, CV details, keys, OTPs or passwords
    — they are scrubbed, and a detail that is only a secret is
    refused (returns {"ok": False, "error": ...}). Never raises.
    """
    kind = (kind or "other").lower().strip()
    if kind not in KINDS:
        kind = "other"
    outcome = (outcome or "").lower().strip()
    if outcome not in OUTCOMES:
        return {"ok": False, "error": f"Unknown outcome: {outcome}"}
    if isinstance(detail, dict):
        detail = {str(k)[:40]: _scrub(str(v))[:300]
                  for k, v in detail.items()}
    else:
        detail = _scrub(str(detail or ""))[:500]
    if _looks_like_only_secret(detail):
        return {"ok": False,
                "error": "Refused — that looks like a secret (key / "
                         "OTP / password). Experience stores outcomes "
                         "only, never secrets."}
    entry = {"time": datetime.now(timezone.utc).isoformat(),
             "kind": kind, "outcome": outcome, "detail": detail}
    try:
        path = _log_path(ctx)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        # Bounded growth: keep the newest 1000 lines once the file
        # passes ~512 KB (tail-read, never the whole file in RAM).
        try:
            if path.stat().st_size > 512 * 1024:
                kept = _tail_lines(path, 1000)
                path.write_text("\n".join(kept) + "\n", encoding="utf-8")
        except OSError:
            pass
    except Exception:
        return {"ok": False, "error": "Could not write experience log."}
    return {"ok": True, "logged": entry}


def _tail_lines(path: Path, n: int):
    """Last n lines of a file, read from the end (never the whole
    file into RAM — the memory-500 rule)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            block = 8192
            data = b""
            while len(data.splitlines()) <= n and size > 0:
                step = min(block, size)
                size -= step
                f.seek(size)
                data = f.read(step) + data
                if size == 0:
                    break
            lines = data.decode("utf-8", "ignore").splitlines()
    except OSError:
        return []
    return lines[-n:] if len(lines) > n else lines


def load_experience_tail(n=_TAIL_LINES, ctx=None):
    """Most recent n experience entries for this user (oldest first).
    Tail-read only — the file is never loaded whole."""
    out = []
    for line in _tail_lines(_log_path(ctx), n):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("kind"):
            out.append(entry)
    return out


def count_experience(ctx=None) -> int:
    try:
        with open(_log_path(ctx), encoding="utf-8") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0


def _detail_text(detail) -> str:
    if isinstance(detail, dict):
        return " ".join(f"{k}={v}" for k, v in detail.items())
    return str(detail or "")


def preferred_order(task: str, default_order, ctx=None):
    """Reorder a provider list from experience: providers that kept
    FAILING for this task type go last; providers that kept
    SUCCEEDING go first. Ties keep the default order (stable sort).
    `default_order` is a list of (provider_id, model) pairs (or plain
    provider ids); the same shape comes back. With no experience for
    the task, the default order is returned unchanged.

    This ONLY reorders fallback — it never changes job rules,
    permissions, or the user's instructions.
    """
    order = list(default_order or [])
    if not order or ctx is None:
        return order
    task = (task or "").lower().strip()
    scores = {}
    for e in load_experience_tail(200, ctx):
        if e.get("kind") != "provider":
            continue
        detail = e.get("detail") or {}
        if not isinstance(detail, dict):
            continue
        if (detail.get("task") or "").lower() != task:
            continue
        pid = detail.get("provider") or ""
        if not pid:
            continue
        scores.setdefault(pid, 0)
        if e.get("outcome") == "success":
            scores[pid] += 1
        elif e.get("outcome") in ("fail", "slow"):
            scores[pid] -= 1
    if not scores:
        return order

    def _pid(item):
        return item[0] if isinstance(item, (list, tuple)) else item

    def _key(item):
        return -scores.get(_pid(item), 0)

    return sorted(order, key=_key)


def experience_summary(ctx=None) -> str:
    """Short 'what I learned from experience' summary for this user
    — for the chat command `nee experience enti?`. Counts and
    patterns only; no message contents, no secrets, no private data."""
    entries = load_experience_tail(200, ctx)
    if not entries:
        return ("Inka experience log ledu bro — nenu pani chesthu "
                "outcomes record chestha, appudu ikkada summary "
                "kanapaduthundi. 'nerchuko: ...' tho direct ga "
                "nerpinchachu.")
    prov_ok, prov_fail = {}, {}
    boards_no_reply, companies_no_reply = {}, {}
    apps_interview, apps_rejected = {}, {}
    tools_fail = {}
    for e in entries:
        kind, outcome = e.get("kind"), e.get("outcome")
        d = e.get("detail") or {}
        name = ""
        if isinstance(d, dict):
            name = (d.get("provider") or d.get("company")
                    or d.get("board") or d.get("tool") or "")
        if kind == "provider" and name:
            (prov_ok if outcome == "success" else prov_fail).setdefault(
                name, 0)
            if outcome == "success":
                prov_ok[name] += 1
            elif outcome == "fail":
                prov_fail[name] += 1
        elif kind == "job_board" and outcome == "no_reply":
            boards_no_reply[name or _detail_text(d)] = \
                boards_no_reply.get(name or _detail_text(d), 0) + 1
        elif kind == "company" and outcome == "no_reply":
            companies_no_reply[name or _detail_text(d)] = \
                companies_no_reply.get(name or _detail_text(d), 0) + 1
        elif kind == "application" and outcome == "interview":
            apps_interview[name or _detail_text(d)] = \
                apps_interview.get(name or _detail_text(d), 0) + 1
        elif kind == "application" and outcome == "rejected":
            apps_rejected[name or _detail_text(d)] = \
                apps_rejected.get(name or _detail_text(d), 0) + 1
        elif kind == "tool" and outcome == "fail":
            tools_fail[name or _detail_text(d)] = \
                tools_fail.get(name or _detail_text(d), 0) + 1
    lines = [f"Experience nunchi nerchukunnadi ({len(entries)} outcomes):"]
    best = sorted(prov_ok.items(), key=lambda kv: -kv[1])
    if best:
        lines.append("Best providers: " + ", ".join(
            f"{p} ({n} ok)" for p, n in best[:3]))
    worst = sorted(prov_fail.items(), key=lambda kv: -kv[1])
    if worst:
        lines.append("Failing often (deprioritised): " + ", ".join(
            f"{p} ({n} fails)" for p, n in worst[:3]))
    if boards_no_reply:
        lines.append("Boards that never reply: " + ", ".join(
            f"{b} ({n}x)" for b, n in
            sorted(boards_no_reply.items(), key=lambda kv: -kv[1])[:3]))
    if companies_no_reply:
        lines.append("Companies that never reply: " + ", ".join(
            f"{c} ({n}x)" for c, n in
            sorted(companies_no_reply.items(), key=lambda kv: -kv[1])[:3]))
    if apps_interview:
        lines.append("Got interviews: " + ", ".join(
            f"{c} ({n}x)" for c, n in apps_interview.items()))
    if apps_rejected:
        lines.append("Rejections: " + ", ".join(
            f"{c} ({n}x)" for c, n in apps_rejected.items()))
    if tools_fail:
        lines.append("Tools that failed: " + ", ".join(
            f"{t} ({n}x)" for t, n in tools_fail.items()))
    return "\n".join(lines)
