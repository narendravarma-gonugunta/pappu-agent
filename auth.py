"""Multi-user auth for Pappu: accounts, sessions, per-user data dirs.

Design
------
- One SQLite database: data/users.db
    users    (id, email UNIQUE lowercase, password_hash, created_at)
    sessions (token_hash PRIMARY KEY, user_id, expires_at)
    user_keys lives in keys.py but shares this same database file.
- Passwords: PBKDF2-HMAC-SHA256, 250,000 iterations, per-user 16-byte
  salt. Stored as "pbkdf2_sha256$<iterations>$<salt hex>$<hash hex>".
  Stdlib only — bcrypt/cryptography are not relied on for passwords.
- Sessions: a random 32-byte token (secrets). Only its SHA-256 is
  stored; the raw token is what goes in the cookie, so a stolen DB
  alone cannot forge a session. Sessions live 30 days.
- Cookie: `pappu_session`, HttpOnly, SameSite=Lax, Path=/.
  Secure flag is set when the app runs behind HTTPS — decided by the
  PAPPU_HTTPS=1 env var, or by the X-Forwarded-Proto: https header
  (Render / any reverse proxy sets that). See auth.py `secure_cookie()`.
- Brute-force slowing: a small in-memory counter per email. After 5
  failed sign-ins the same email is delayed (growing sleep, capped)
  before the next attempt is even checked. This is per-process, so it
  slows a single server instance — it is not a substitute for a
  rate limiter in front of the app, but it stops casual guessing.
- Passwords, API keys and session tokens are NEVER logged.

User data lives in data/users/<user_id>/:
    profile.json   (copied from the blank template at signup)
    memory.json, memory.jsonl, learnings.json
    uploads/, browser_profile/
    ideas.json, goals.json, connections.json, logins.json,
    activity.jsonl, paused.json
Nothing is ever read from another user's folder: every helper takes
a UserContext and only touches ctx.data_dir.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tools import app_dir

DATA_ROOT = Path(app_dir()) / "data"
USERS_DB = DATA_ROOT / "users.db"
USERS_ROOT = DATA_ROOT / "users"
PROFILE_TEMPLATE = Path(app_dir()) / "profile.json"

SESSION_DAYS = 30
COOKIE_NAME = "pappu_session"

# PBKDF2 settings (stdlib only).
_PBKDF2_ALGO = "pbkdf2_sha256"
_PBKDF2_ITERATIONS = 250_000
_SALT_BYTES = 16

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Brute-force slowing: failed sign-ins per (lowercased) email.
# {email: (fail_count, last_fail_epoch)}. In-memory only, per process.
_FAILED = {}
_FAIL_DELAY_BASE_S = 2.0
_FAIL_DELAY_CAP_S = 30.0
_FAILS_BEFORE_DELAY = 5


def _connect():
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(USERS_DB))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    """Create the users/sessions tables if they do not exist yet."""
    with _connect() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS users (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   email TEXT NOT NULL UNIQUE,
                   password_hash TEXT NOT NULL,
                   created_at TEXT NOT NULL
               )""")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS sessions (
                   token_hash TEXT PRIMARY KEY,
                   user_id INTEGER NOT NULL REFERENCES users(id),
                   expires_at TEXT NOT NULL
               )""")
        conn.execute(
            """CREATE INDEX IF NOT EXISTS idx_sessions_user
               ON sessions(user_id)""")


# ---------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(_SALT_BYTES)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                             salt, _PBKDF2_ITERATIONS)
    return (f"{_PBKDF2_ALGO}${_PBKDF2_ITERATIONS}$"
            f"{salt.hex()}${dk.hex()}")


def check_password(password: str, stored: str) -> bool:
    """Constant-time comparison against a stored hash string."""
    try:
        algo, iters, salt_hex, hash_hex = stored.split("$")
        if algo != _PBKDF2_ALGO:
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                 bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False


# ------------------------------------------------------------------- users
def valid_email(email: str) -> bool:
    return bool(email) and bool(_EMAIL_RE.match(email.strip()))


def valid_password(password: str) -> bool:
    return isinstance(password, str) and len(password) >= 8


class AuthError(Exception):
    """Raised for signup/signin problems; message is safe to show."""


def create_user(email: str, password: str, name: str = "") -> dict:
    """Create an account + its data dir. Returns {"id", "email", "name"}.

    Raises AuthError on bad input or a duplicate email.
    """
    email = (email or "").strip().lower()
    if not valid_email(email):
        raise AuthError("That does not look like an email address.")
    if not valid_password(password):
        raise AuthError("Password must be at least 8 characters.")
    init_db()
    with _connect() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO users (email, password_hash, created_at)"
                " VALUES (?, ?, ?)",
                (email, hash_password(password),
                 datetime.now(timezone.utc).isoformat()))
        except sqlite3.IntegrityError:
            raise AuthError("An account with that email already exists.")
        user_id = cur.lastrowid
    user_dir = create_user_dir(user_id)
    # Stamp the chosen name into the new user's own blank profile.
    # The template itself is never edited.
    if name and name.strip():
        try:
            ppath = user_dir / "profile.json"
            profile = json.loads(ppath.read_text(encoding="utf-8"))
            profile["name"] = name.strip()
            profile["call_name"] = name.strip()
            ppath.write_text(json.dumps(profile, ensure_ascii=False,
                                        indent=2), encoding="utf-8")
        except Exception:
            pass
    return {"id": user_id, "email": email, "name": (name or "").strip()}


def create_user_dir(user_id: int) -> Path:
    """Create data/users/<user_id>/ with the blank template profile and
    empty per-user files. Safe to call again for an existing user —
    it never overwrites existing files."""
    user_dir = USERS_ROOT / str(user_id)
    (user_dir / "uploads").mkdir(parents=True, exist_ok=True)
    (user_dir / "browser_profile").mkdir(parents=True, exist_ok=True)
    if not (user_dir / "profile.json").exists():
        if PROFILE_TEMPLATE.exists():
            shutil.copyfile(PROFILE_TEMPLATE, user_dir / "profile.json")
        else:
            (user_dir / "profile.json").write_text("{}\n", encoding="utf-8")
    for name, default in (("memory.json", '{"facts": [], "preferences": [], "todos": []}\n'),
                          ("memory.jsonl", ""),
                          ("learnings.json", "[]\n")):
        if not (user_dir / name).exists():
            (user_dir / name).write_text(default, encoding="utf-8")
    return user_dir


def get_user_by_id(user_id: int):
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT id, email, created_at FROM users"
                           " WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def list_users():
    """All accounts (id, email, created_at) — for the owner admin
    view only. Callers must gate it behind is_owner() (admin.py);
    this function itself returns no keys or private data."""
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT id, email, created_at FROM users"
                            " ORDER BY id").fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- sessions
def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(user_id: int) -> str:
    """Create a session and return the raw token (goes in the cookie).
    Only the hash is stored."""
    token = secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc)
               + timedelta(days=SESSION_DAYS)).isoformat()
    init_db()
    with _connect() as conn:
        conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at)"
                     " VALUES (?, ?, ?)",
                     (_token_hash(token), user_id, expires))
    return token


def get_user_by_token(token: str):
    """Return {"id", "email", "created_at"} for a valid, unexpired
    session token, else None. Expired sessions are deleted on sight."""
    if not token:
        return None
    init_db()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        row = conn.execute(
            "SELECT s.user_id, s.expires_at, u.email, u.created_at"
            " FROM sessions s JOIN users u ON u.id = s.user_id"
            " WHERE s.token_hash = ?", (_token_hash(token),)).fetchone()
        if row is None:
            return None
        if row["expires_at"] < now:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?",
                         (_token_hash(token),))
            return None
        return {"id": row["user_id"], "email": row["email"],
                "created_at": row["created_at"]}


def delete_session(token: str) -> None:
    if not token:
        return
    init_db()
    with _connect() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?",
                     (_token_hash(token),))


def verify_user(email: str, password: str):
    """Check credentials. Returns the user dict on success, None on
    failure. Failed attempts for the same email are slowed after a
    few failures (in-memory counter, per process)."""
    email = (email or "").strip().lower()
    fails = _FAILED.get(email, (0, 0.0))[0]
    if fails >= _FAILS_BEFORE_DELAY:
        delay = min(_FAIL_DELAY_CAP_S,
                    _FAIL_DELAY_BASE_S * (fails - _FAILS_BEFORE_DELAY + 1))
        time.sleep(delay)
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT id, email, password_hash, created_at"
                           " FROM users WHERE email = ?",
                           (email,)).fetchone()
    if row is None or not check_password(password or "", row["password_hash"]):
        _FAILED[email] = (fails + 1, time.time())
        return None
    _FAILED.pop(email, None)
    return {"id": row["id"], "email": row["email"],
            "created_at": row["created_at"]}


def reset_password(email: str, new_password: str) -> bool:
    """Set a new password for an existing account (v30.3 recovery).

    Returns True when the account exists and the password was changed,
    False otherwise (unknown email or a password shorter than 8
    characters). All existing sessions for the user are deleted, so
    every device must sign in again with the new password. The caller
    (web.py) only reaches this with the server's PAPPU_SECRET_KEY —
    there is no email sending on this server, so the secret is the
    recovery credential.
    """
    email = (email or "").strip().lower()
    if not valid_email(email) or not valid_password(new_password):
        return False
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT id FROM users WHERE email = ?",
                           (email,)).fetchone()
        if row is None:
            return False
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                     (hash_password(new_password), row["id"]))
        conn.execute("DELETE FROM sessions WHERE user_id = ?",
                     (row["id"],))
        conn.commit()
    _FAILED.pop(email, None)
    return True


# ------------------------------------------------------------------ cookies
def secure_cookie(headers) -> bool:
    """True when the session cookie must carry the Secure flag.

    Set PAPPU_HTTPS=1 on the server when it runs behind HTTPS, or let
    the reverse proxy pass X-Forwarded-Proto: https (Render does).
    When in doubt the cookie is still HttpOnly + SameSite=Lax; Secure
    only changes whether plain-http browsers will send it.
    """
    if os.environ.get("PAPPU_HTTPS", "").strip() == "1":
        return True
    try:
        proto = (headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
    except Exception:
        proto = ""
    return proto == "https"


def session_cookie_header(token: str, headers, max_age: int = SESSION_DAYS * 86400) -> str:
    cookie = (f"{COOKIE_NAME}={token}; HttpOnly; SameSite=Lax; Path=/"
              f"; Max-Age={max_age}")
    if secure_cookie(headers):
        cookie += "; Secure"
    return cookie


def clear_session_cookie_header(headers) -> str:
    cookie = f"{COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"
    if secure_cookie(headers):
        cookie += "; Secure"
    return cookie


# ------------------------------------------------------------- user context
@dataclass
class UserContext:
    """Everything one request needs about the signed-in user.

    Built once per request by build_context(). All per-user helpers
    take this instead of reading globals or env vars, so data can
    never leak between users.
    """
    user_id: int
    email: str
    data_dir: Path
    profile: dict = field(default_factory=dict)
    gemini_key: str = ""
    groq_key: str = ""
    openrouter_key: str = ""
    nvidia_key: str = ""
    mistral_key: str = ""
    sambanova_key: str = ""
    hf_key: str = ""
    cloudflare_token: str = ""
    cloudflare_account_id: str = ""

    @property
    def display_name(self) -> str:
        """Name to call the user; 'friend' when the profile is blank."""
        name = (self.profile.get("call_name")
                or self.profile.get("name") or "").strip()
        return name or "friend"

    def profile_path(self, name: str) -> Path:
        return self.data_dir / name


def build_context(user: dict) -> UserContext:
    """Load a user's profile + API keys into a UserContext.

    Keys come ONLY from that user's own encrypted store (keys.py).
    Server env keys are NEVER used here — they belong to the operator,
    not to the user.
    """
    from keys import get_user_keys  # local import: keys imports auth

    user_id = int(user["id"])
    data_dir = create_user_dir(user_id)
    profile = {}
    try:
        profile = json.loads((data_dir / "profile.json").read_text(
            encoding="utf-8"))
        if not isinstance(profile, dict):
            profile = {}
    except Exception:
        profile = {}
    keys = get_user_keys(user_id)
    return UserContext(user_id=user_id, email=user["email"],
                       data_dir=data_dir, profile=profile,
                       gemini_key=keys.get("gemini", ""),
                       groq_key=keys.get("groq", ""),
                       openrouter_key=keys.get("openrouter", ""),
                       nvidia_key=keys.get("nvidia", ""),
                       mistral_key=keys.get("mistral", ""),
                       sambanova_key=keys.get("sambanova", ""),
                       hf_key=keys.get("huggingface", ""),
                       cloudflare_token=keys.get("cloudflare_token", ""),
                       cloudflare_account_id=keys.get(
                          "cloudflare_account_id", ""))
