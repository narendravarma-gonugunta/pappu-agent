"""Per-user activity log (multi-user, v30) — counts and timestamps
ONLY, for the owner admin view.

PRIVACY LINE — read this before touching this file:
- This log NEVER includes message contents, chat text, CV details,
  job-application details, keys, or any other private data. It counts
  HOW MUCH each user used each feature (chat, jobs, replies,
  websites, videos, auto_submit) and WHEN (last use, signup time).
  The owner sees WHO used WHAT and HOW MUCH — never WHAT THEY SAID.
- Storage: one SQLite table in the shared users.db
  (user_activity), one row per (user, day, feature) — daily rollups,
  so it cannot grow without bound. No message bodies are ever read
  to count; events are recorded at the place they already happen.
- Features: "chat", "jobs", "replies", "websites", "videos",
  "auto_submit". `calls` counts uses, `errors` counts failures of
  that feature. A user with no rows simply shows zeros.
"""

from datetime import datetime, timezone

from auth import _connect, init_db

FEATURES = ("chat", "jobs", "replies", "websites", "videos",
            "auto_submit")


def _init_activity_table():
    init_db()
    with _connect() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS user_activity (
                   user_id INTEGER NOT NULL REFERENCES users(id),
                   day TEXT NOT NULL,
                   feature TEXT NOT NULL,
                   calls INTEGER NOT NULL DEFAULT 0,
                   errors INTEGER NOT NULL DEFAULT 0,
                   last_ts TEXT NOT NULL,
                   PRIMARY KEY (user_id, day, feature)
               )""")


def record_event(user_id, feature, ok=True):
    """Count one use of `feature` for `user_id` (today, UTC).

    user_id None (CLI use, no signed-in user) records nothing.
    Unknown features are ignored. Never raises — activity counting
    must never break the feature it counts.
    """
    if not user_id or feature not in FEATURES:
        return
    try:
        _init_activity_table()
        now = datetime.now(timezone.utc)
        day = now.strftime("%Y-%m-%d")
        ts = now.isoformat()
        col = "calls" if ok else "errors"
        with _connect() as conn:
            conn.execute(
                "INSERT INTO user_activity"
                " (user_id, day, feature, calls, errors, last_ts)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(user_id, day, feature) DO UPDATE SET "
                f"{col}={col}+1, last_ts=excluded.last_ts",
                (int(user_id), day, feature, 1 if ok else 0,
                 0 if ok else 1, ts))
    except Exception:
        pass


def get_user_activity(user_id):
    """Aggregated activity for one user (counts + timestamps only).

    Returns {"signup_at", "last_active_at", "total_chats",
    "features": {feature: {"calls", "errors"}}, "active_days"}.
    signup_at comes from the users table; last_active_at is the most
    recent event timestamp across all features (None when never used).
    """
    out = {"signup_at": None, "last_active_at": None,
           "total_chats": 0,
           "features": {f: {"calls": 0, "errors": 0} for f in FEATURES},
           "active_days": 0}
    if not user_id:
        return out
    try:
        init_db()
        with _connect() as conn:
            row = conn.execute(
                "SELECT created_at FROM users WHERE id = ?",
                (int(user_id),)).fetchone()
            if row is not None:
                out["signup_at"] = row["created_at"]
            rows = conn.execute(
                "SELECT feature, SUM(calls) AS c, SUM(errors) AS e,"
                " MAX(last_ts) AS last_ts, COUNT(DISTINCT day) AS days"
                " FROM user_activity WHERE user_id = ?"
                " GROUP BY feature",
                (int(user_id),)).fetchall()
    except Exception:
        return out
    for r in rows:
        f = r["feature"]
        if f not in out["features"]:
            continue
        out["features"][f] = {"calls": int(r["c"] or 0),
                              "errors": int(r["e"] or 0)}
        if r["last_ts"] and (out["last_active_at"] is None
                             or r["last_ts"] > out["last_active_at"]):
            out["last_active_at"] = r["last_ts"]
    out["total_chats"] = out["features"]["chat"]["calls"]
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT COUNT(DISTINCT day) AS d FROM user_activity"
                " WHERE user_id = ?", (int(user_id),)).fetchone()
            out["active_days"] = int(row["d"] or 0) if row else 0
    except Exception:
        pass
    return out
