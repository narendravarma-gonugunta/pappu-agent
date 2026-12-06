"""Owner admin view (multi-user, v30) — READ-ONLY status, never keys.

DECISION (user's words: "vala keys naku kanipinchali" — he wants his
friends' keys visible to him): NOT built. No user's API key value is
ever visible to the owner/admin or to anyone else. This is the same
protection he demanded for his own keys ("na keys evaru use
cheyakunda") — it applies to every user equally, including friends.
Keys stay encrypted per-user, masked to last 4 only, never logged,
never shown in any UI (including this admin view). If a friend wants
him to have their key, they send it to him directly themselves.

What the owner CAN see, per user:
- Which of the 8 providers they connected (a key saved), with the
  masked last-4 digits for identification only.
- Whether each key is working or failing — the last-known status
  recorded when that provider was actually used (providers.py,
  provider_status.json in the user's own data dir). "not used yet"
  when never used. The admin view NEVER tests a key itself and never
  spends quota.
- Rough usage/error counts per provider (calls + errors from the
  same status record).
- Activity (activity.py): signup time, last active time, total chat
  count, usage counts per feature (jobs, replies, websites, videos,
  auto_submit) + error counts. Counts and timestamps ONLY — NEVER
  message contents, chat text, CV details, job applications, or any
  other private data. The owner sees WHO used WHAT and HOW MUCH —
  never WHAT THEY SAID.

Owner identification: the owner is the operator who deploys the app,
identified by the PAPPU_OWNER_EMAIL env var (the email of the owner's
account). Only the signed-in user whose email matches it may open
the admin view — everyone else gets denied (403). If the env var is
unset, the admin view is DISABLED entirely (fail closed).

The owner can see status but CANNOT use friends' keys — all key
isolation stays exactly as is. This view is read-only: no key access,
no "use as" action, no writes of any kind.
"""

import os
from pathlib import Path

import providers
from activity import get_user_activity
from auth import USERS_ROOT, list_users
from keys import get_masked_keys

# The 8 providers, in Settings order. Keys are identified by these
# ids only — the admin view never sees a key value.
PROVIDER_IDS = ("gemini", "groq", "openrouter", "nvidia", "mistral",
                "sambanova", "huggingface", "cloudflare_token")


def admin_enabled() -> bool:
    """True only when the owner email is configured on the server."""
    return bool(os.environ.get("PAPPU_OWNER_EMAIL", "").strip())


def owner_email() -> str:
    return os.environ.get("PAPPU_OWNER_EMAIL", "").strip().lower()


def is_owner(ctx) -> bool:
    """True only for the signed-in user whose email matches
    PAPPU_OWNER_EMAIL. False when the env var is unset (fail closed)
    and False for every other user. Read at call time, so setting or
    unsetting the env var applies at once."""
    owner = owner_email()
    if not owner or ctx is None:
        return False
    return (ctx.email or "").strip().lower() == owner


def _provider_rows(user_id: int, data_dir: Path) -> dict:
    """Per-provider status for one user: connected, masked last-4,
    working/failing/not-used-yet, last used, calls, errors. No key
    value appears anywhere in this output — get_masked_keys returns
    masked values only."""
    try:
        masked = get_masked_keys(user_id)
    except Exception:
        masked = {}
    status = providers.load_provider_status(data_dir)
    rows = {}
    for pid in PROVIDER_IDS:
        info = masked.get(pid) or {}
        connected = bool(info.get("set"))
        rec = status.get(pid) or {}
        state = "not used yet"
        if rec.get("status") == "ok":
            state = "working"
        elif rec.get("status") == "failing":
            state = "failing"
        rows[pid] = {
            "connected": connected,
            "masked": info.get("masked", "") if connected else "",
            "status": state if connected else "not connected",
            "last_used": rec.get("last_used") or None,
            "calls": int(rec.get("calls") or 0),
            "errors": int(rec.get("errors") or 0),
        }
    return rows


def get_admin_overview() -> dict:
    """The whole admin view payload: one entry per user with provider
    status + activity counts. Contains NO key values, NO message
    contents, NO private data of any kind — only masked last-4s,
    counts and timestamps."""
    users = []
    for u in list_users():
        user_id = int(u["id"])
        data_dir = USERS_ROOT / str(user_id)
        users.append({
            "id": user_id,
            "email": u["email"],
            "providers": _provider_rows(user_id, data_dir),
            "activity": get_user_activity(user_id),
        })
    return {"enabled": True, "users": users}
