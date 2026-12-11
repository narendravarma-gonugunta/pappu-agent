"""Unlimited memory for Pappu: every chat is kept forever.

- Storage is append-only and never deleted: `memory.jsonl` grows
  without a limit (one line per message, with a timestamp).
- Recall is smart, not unlimited: the model can only read so much at
  once, so each reply pulls the most relevant past exchanges
  (keyword overlap + recency) into its context.
- The log lives on the user's own device/folder only — private,
  nothing leaves it, and in the multi-user server each user has
  their OWN log under data/users/<user_id>/memory.jsonl.
- Recall is smart, not unlimited: the model can only read so much at
  once, so each reply pulls the most relevant past exchanges
  (keyword overlap + recency) into its context. The recall window is
  the last 500 exchanges, read from the TAIL of the file — the cost
  stays flat no matter how big the log grows, and the whole file is
  NEVER loaded into RAM on any route.
- RAM is the laptop's hardware and no software can make it unlimited.
  What this module does is stay lean inside it: tail reads in small
  blocks, streaming counts, no unbounded in-memory caches.

Multi-user: every function takes an optional UserContext (ctx).
With ctx, paths resolve inside ctx.data_dir; without ctx (local CLI
use only) the legacy files next to this module are used. The web
server ALWAYS passes ctx.
"""

import json
import os
import re
from datetime import datetime

from tools import app_dir

# Legacy single-user paths (CLI use only — web.py always passes ctx).
MEMORY_LOG = os.path.join(app_dir(), "memory.jsonl")
LEARNINGS_FILE = os.path.join(app_dir(), "learnings.json")

# Recall window: the last 500 exchanges are considered for every
# reply (raised from 150 in v29 — more context, same flat cost,
# because recall only ever reads the tail of the file).
RECALL_WINDOW = 500


def _memory_log(ctx=None) -> str:
    if ctx is not None:
        return str(ctx.data_dir / "memory.jsonl")
    return MEMORY_LOG


def _learnings_file(ctx=None) -> str:
    if ctx is not None:
        return str(ctx.data_dir / "learnings.json")
    return LEARNINGS_FILE

_WORD_RE = re.compile(r"[a-z0-9]{3,}")

# Common words carry no relevance signal — without removing them,
# "what is the..." matches every exchange ever stored.
_STOPWORDS = frozenset(
    "the and for you your yours with this that what when where which "
    "who whom how why are was were been being have has had will "
    "would can could should shall may might must not but all any "
    "some more most other into from about over under again once "
    "here there then than too very just also bro please tell give "
    "show want need like know get got one two".split())


def _content_words(text: str) -> set:
    return {w for w in _WORD_RE.findall((text or "").lower())
            if w not in _STOPWORDS}


def save_exchange(user_text: str, reply_text: str, ctx=None) -> None:
    """Append one user message + one agent reply to the forever log."""
    try:
        ts = datetime.now().isoformat(timespec="seconds")
        with open(_memory_log(ctx), "a", encoding="utf-8") as f:
            if user_text:
                f.write(json.dumps({"ts": ts, "role": "user",
                                    "text": user_text}, ensure_ascii=False) + "\n")
            if reply_text:
                f.write(json.dumps({"ts": ts, "role": "pappu",
                                    "text": reply_text}, ensure_ascii=False) + "\n")
    except OSError:
        pass  # memory must never break a chat


def tail_jsonl_lines(path: str, max_lines: int) -> list:
    """Last `max_lines` lines of any .jsonl file, without reading the
    whole file. Same backwards block-read as _read_tail_lines, but
    for an arbitrary path (the Monitor screen uses it for
    activity.jsonl, which also grows forever)."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return []
    if size == 0:
        return []
    with open(path, "rb") as f:
        block = 65536
        pos = size
        buf = b""
        while pos > 0 and buf.count(b"\n") <= max_lines:
            step = min(block, pos)
            pos -= step
            f.seek(pos)
            buf = f.read(step) + buf
    lines = buf.split(b"\n")
    if pos > 0 and lines:
        lines = lines[1:]  # first piece is a partial line, drop it
    if lines and lines[-1] == b"":
        lines = lines[:-1]  # trailing empty piece after final newline
    return [ln.decode("utf-8", errors="replace")
            for ln in lines[-max_lines:]]


def _read_tail_lines(max_lines: int, ctx=None) -> list:
    """Last `max_lines` lines of the memory log, without reading the
    whole file. The log grows forever (one line per message), so a full
    read + JSON-parse on every reply gets slower over time; recall only
    ever needs the recent tail, so read backwards in 64 KB blocks
    until enough lines are collected."""
    return tail_jsonl_lines(_memory_log(ctx), max_lines)


def _load_exchanges(max_pairs=RECALL_WINDOW, ctx=None):
    """Return the log as a list of (user, reply) pairs, oldest first.

    Only the most recent `max_pairs` are loaded, via a tail read —
    recall never needs the whole forever log, and this keeps every
    reply fast no matter how big the log grows. There is deliberately
    NO whole-file path any more: the log is unlimited storage, so no
    route may load it all into RAM.
    """
    lines = _read_tail_lines(max_pairs * 2 + 1, ctx)
    pairs = []
    current_user = None
    for line in lines:
        try:
            row = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if row.get("role") == "user":
            current_user = row.get("text", "")
        elif row.get("role") == "pappu" and current_user is not None:
            pairs.append((current_user, row.get("text", "")))
            current_user = None
    return pairs


def recall(query: str, limit: int = 6, ctx=None) -> str:
    """Most relevant past exchanges for this query, oldest first.

    v38 relevance ranking (no paid embeddings — keyword scoring done
    properly): stopwords removed, BOTH sides of each exchange scored
    (the reply often holds the fact the user asks about), rare words
    weigh more than common ones (inverse document frequency inside
    the recall window), an exact-phrase bonus, and a gentle recency
    decay so a relevant old exchange still beats a recent irrelevant
    one. Returns "" when there is nothing to remember yet.

    Only the most recent 500 exchanges are considered (tail read) —
    the log itself still keeps everything forever, but scoring the
    whole file on every reply gets slower as it grows. 500 is far
    more than the 6 recalled, so recent context is never lost.
    """
    import math
    pairs = _load_exchanges(max_pairs=RECALL_WINDOW, ctx=ctx)
    if not pairs or not query:
        return ""
    qwords = _content_words(query)
    if not qwords:
        # No keywords: just the most recent exchanges.
        chosen = pairs[-limit:]
    else:
        docs = [_content_words(u) | _content_words(r) for u, r in pairs]
        # Document frequency inside the window -> rarity weight.
        df = {}
        for words in docs:
            for w in words & qwords:
                df[w] = df.get(w, 0) + 1
        n = len(pairs)
        idf = {w: math.log(1 + n / (1 + c)) for w, c in df.items()}
        qlow = query.lower()
        # Two-word phrases from the query, in order — "fraud analyst"
        # matching as a phrase beats the two words matching apart.
        qseq = [w for w in _WORD_RE.findall(qlow)
                if w not in _STOPWORDS]
        bigrams = {f"{a} {b}" for a, b in zip(qseq, qseq[1:])}
        scored = []
        for i, (user, reply) in enumerate(pairs):
            words = docs[i]
            score = sum(idf.get(w, 0.0) for w in qwords & words)
            hay = (user + " " + reply).lower()
            score += 1.5 * sum(1 for bg in bigrams if bg in hay)
            if len(qlow) >= 8 and qlow in hay:
                score += 3.0
            # Recency: newer exchanges score a little higher, but
            # relevance dominates — decay is capped well below one
            # rare-word match.
            score += (i / max(1, n)) * 0.5
            scored.append((score, i))
        scored.sort(reverse=True)
        picked = sorted(i for _, i in scored[:limit])
        chosen = [pairs[i] for i in picked]
    out = []
    for user, reply in chosen:
        out.append(f"User: {user[:300]}")
        out.append(f"Pappu: {reply[:300]}")
    return "\n".join(out)


def count_exchanges(ctx=None) -> int:
    """How many past exchanges are stored (for a quick 'how much do
    you remember' check). Counts reply lines in the raw bytes — no
    JSON parsing, so it stays fast as the log grows. Chunked with a
    small overlap so a marker split across a chunk boundary is still
    counted exactly once."""
    marker = b'"role": "pappu"'
    count = 0
    try:
        with open(_memory_log(ctx), "rb") as f:
            prev = b""
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                buf = prev + chunk
                count += buf.count(marker)
                prev = buf[-(len(marker) - 1):] if len(buf) >= len(marker) - 1 else buf
    except OSError:
        return 0
    return count


# ---------------------------------------------------------------------------
# Teach Pappu: things the user teaches the agent in chat.
#
# This is SEPARATE from ordinary chat memory (memory.jsonl). Chat memory
# is everything ever said; learnings are the explicit facts, preferences
# and how-tos he teaches with "nerchuko:" / "learn:" / "remember this:".
# Stored in learnings.json as a list of {"text": ..., "added_on": date}.
# Safety rules (enforced in agent.py before anything is saved here):
# no passwords, API keys, OTPs or other secrets; nothing that conflicts
# with the job-hunt honesty rules; no offensive/illegal hacking.
# ---------------------------------------------------------------------------

MAX_LEARNING_CHARS = 500
MAX_LEARNINGS_IN_PROMPT = 20


def load_learnings(ctx=None) -> list:
    """All taught items, oldest first. Returns [] when there are none.

    Used only by the teach/forget writes (save/delete must rewrite
    the file) — every READ path (prompt injection, counts, screens)
    uses the tail readers below, so no reply ever loads this file
    whole. Learnings are also small by construction (500 chars max
    per item, one per teaching).
    """
    try:
        with open(_learnings_file(ctx), encoding="utf-8") as f:
            items = json.load(f)
        if isinstance(items, list):
            return [it for it in items
                    if isinstance(it, dict) and it.get("text")]
    except (OSError, ValueError):
        pass
    return []


def save_learning(text: str, ctx=None) -> int:
    """Append one taught item. Returns its 0-based index."""
    items = load_learnings(ctx)
    items.append({"text": text[:MAX_LEARNING_CHARS].strip(),
                  "added_on": datetime.now().date().isoformat()})
    try:
        with open(_learnings_file(ctx), "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
    except OSError:
        pass
    return len(items) - 1


def delete_learning(index: int, ctx=None):
    """Remove one taught item by 0-based index. Returns the removed
    item dict, or None when the index is out of range."""
    items = load_learnings(ctx)
    if index < 0 or index >= len(items):
        return None
    removed = items.pop(index)
    try:
        with open(_learnings_file(ctx), "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
    except OSError:
        pass
    return removed


def learnings_text(limit: int = MAX_LEARNINGS_IN_PROMPT, ctx=None,
                   query: str = None) -> str:
    """Taught items as prompt text, oldest first. "" when none.

    v38 relevance ranking: with a query, the items most relevant to
    THIS message come first in selection (keyword overlap + recency),
    and the most recent few are always kept — a teaching from months
    ago that matches today's question now beats 20 recent items that
    do not. Without a query, the most recent `limit` (old behaviour).

    Tail-read: only a bounded tail window is parsed, so a huge
    learnings file costs the same as a small one on every reply.
    """
    if not query:
        items = load_learnings_tail(limit, ctx)
        if not items:
            return ""
        return "\n".join(f"- {it['text']}" for it in items)
    # Rank within a bounded tail window (teachings are capped at
    # 500 chars, so 200 items is a small, flat cost).
    window = _read_tail_learnings(_learnings_file(ctx), 200)
    if not window:
        return ""
    if len(window) <= limit:
        return "\n".join(f"- {it['text']}" for it in window)
    qwords = _content_words(query)
    scored = []
    for i, it in enumerate(window):
        words = _content_words(it.get("text", ""))
        overlap = len(qwords & words)
        score = overlap * 10 + (i / max(1, len(window))) * 2
        scored.append((score, i))
    scored.sort(reverse=True)
    # Top relevant + the most recent 5, deduped, oldest first.
    keep = {i for _, i in scored[:limit]}
    keep |= set(range(len(window) - 5, len(window)))
    picked = [window[i] for i in sorted(keep)][:limit + 5]
    return "\n".join(f"- {it['text']}" for it in picked)


def facts_text(query: str = None, limit: int = 5, ctx=None) -> str:
    """Saved facts/preferences (memory.json) most relevant to the
    query, as prompt text. "" when none.

    v38: facts saved with remember_fact were stored but never shown
    to the model — now the relevant ones are injected like recall.
    Reads the same per-user memory.json tools.py writes.
    """
    try:
        from tools import load_memory
        data = load_memory(ctx)
    except Exception:
        return ""
    items = []
    for key in ("facts", "preferences"):
        for it in data.get(key) or []:
            text = it.get("text") if isinstance(it, dict) else it
            if text and str(text).strip():
                items.append(str(text).strip())
    if not items:
        return ""
    if query:
        qwords = _content_words(query)
        scored = []
        for i, text in enumerate(items):
            overlap = len(qwords & _content_words(text))
            scored.append((overlap * 10 + i / max(1, len(items)), i))
        scored.sort(reverse=True)
        picked = [items[i] for _, i in scored[:limit]
                  if _ > 0] or items[-limit:]
    else:
        picked = items[-limit:]
    return "\n".join(f"- {t[:300]}" for t in picked)


# Tail size for the learnings file: the last `limit` items always fit
# (each item is capped at 500 chars), with room for 100+ items.
_TAIL_LEARNINGS_BYTES = 65536
_ITEM_START_RE = re.compile(r'\{\s*"text"\s*:')


def _read_tail_learnings(path: str, limit: int) -> list:
    """Last `limit` taught items from learnings.json, without loading
    the whole file. Small files are read whole (they are small);
    big files are parsed from the tail only. A teaching whose text
    contains `{"text":` could in theory confuse the item scan — the
    JSON parse validates each candidate and skips bad ones, so at
    most one exotic item is skipped, never a crash."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return []
    if size == 0:
        return []
    if size <= _TAIL_LEARNINGS_BYTES:
        try:
            with open(path, encoding="utf-8") as f:
                items = json.load(f)
        except (OSError, ValueError):
            return []
        if isinstance(items, list):
            return [it for it in items
                    if isinstance(it, dict) and it.get("text")][-limit:]
        return []
    with open(path, "rb") as f:
        f.seek(size - _TAIL_LEARNINGS_BYTES)
        text = f.read().decode("utf-8", errors="replace")
    decoder = json.JSONDecoder()
    items = []
    for m in _ITEM_START_RE.finditer(text):
        try:
            obj, _end = decoder.raw_decode(text, m.start())
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("text"):
            items.append(obj)
    return items[-limit:]


def count_learnings(ctx=None) -> int:
    """How many items are taught, counted by streaming the file in
    1 MB chunks — no JSON parsing, no whole-file load."""
    marker = b'"text":'
    count = 0
    try:
        with open(_learnings_file(ctx), "rb") as f:
            prev = b""
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                buf = prev + chunk
                count += buf.count(marker)
                prev = buf[-(len(marker) - 1):] if len(buf) >= len(marker) - 1 else buf
    except OSError:
        return 0
    return count


def load_learnings_tail(limit: int, ctx=None) -> list:
    """Most recent `limit` taught items, oldest first, each with its
    TRUE 0-based `index` in the full file (so the Learnings screen's
    Delete button still deletes the right item when only the tail is
    shown)."""
    items = _read_tail_learnings(_learnings_file(ctx), limit)
    total = count_learnings(ctx)
    start = total - len(items)
    out = []
    for i, it in enumerate(items):
        out.append({"text": it.get("text", ""),
                    "added_on": it.get("added_on", ""),
                    "index": start + i})
    return out
