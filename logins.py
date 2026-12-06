"""Saved website logins for Pappu (multi-user) — v33.

The user asked for a password vault in Pappu like Muse's Secure
Vault: save a website login once, see that it is saved, view it
again with an eye toggle. This is v31 scope item 2 (saved website
passwords) — the storage half. Auto-fill / auto-login inside the
app waits for the v31 in-app browser work; this version stores and
reveals logins, it does not fill them into websites.

Storage mirrors keys.py exactly (same encryption, same rules):
per-user rows in SQLite (data/users.db, table user_logins), site in
plaintext (it is only an identifier), username and password
ENCRYPTED at rest with Fernet (AES-128-CBC + HMAC) from the same
key source keys.py uses — PAPPU_SECRET_KEY env var (derived with
SHA-256 when it is a hex secret, as on Railway) or
data/secret.key. The table lives in users.db, so on Railway it
survives redeploys on the mounted volume, like API keys do.

Rules (same as keys):
- Passwords are NEVER stored in plaintext, NEVER returned in full
  by any endpoint except the owner-only reveal, NEVER logged, and
  NEVER shared between users.
- List responses carry the password MASKED ("••••••••" — no part
  of the real password, not even the last 4 chars).
- Reveal is owner-only: it takes the signed-in user's session and
  a login id, and only returns that user's own login.
- FAIL CLOSED: if `cryptography` cannot be imported, or no Fernet
  key can be obtained, every operation raises KeyStoreError and the
  endpoints return a clear error instead of storing plaintext.

The old Password Wallet screen (PIN-locked, logins.json) used to
store passwords in PLAINTEXT and show them in full. In v33 the
wallet reads and writes this same encrypted store, and any logins
saved the old way are moved into it once (then the plaintext
copies are wiped). One vault, one source of truth.
"""

from datetime import datetime, timezone

from auth import _connect, init_db
from keys import KeyStoreError, _decrypt, _encrypt, _get_fernet

SITE_MAX = 100
USERNAME_MAX = 150
PASSWORD_MAX = 300

MASKED_PASSWORD = "•" * 8


def _init_logins_table():
    init_db()
    with _connect() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS user_logins (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   user_id INTEGER NOT NULL REFERENCES users(id),
                   site TEXT NOT NULL,
                   username_enc BLOB NOT NULL,
                   password_enc BLOB NOT NULL,
                   created_at TEXT NOT NULL,
                   updated_at TEXT NOT NULL
               )""")
        conn.execute(
            """CREATE INDEX IF NOT EXISTS idx_user_logins_user
               ON user_logins(user_id)""")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _validate(site, username, password):
    """Clean + validate one login. Returns (site, username,
    password) stripped and capped, or raises ValueError."""
    if not all(isinstance(v, str) for v in (site, username, password)):
        raise ValueError("site, username and password must be text.")
    site = site.strip()
    username = username.strip()
    if not site:
        raise ValueError("Site is empty — say which site this login is for.")
    if not username:
        raise ValueError("Username is empty.")
    if not password:
        raise ValueError("Password is empty.")
    return (site[:SITE_MAX], username[:USERNAME_MAX],
            password[:PASSWORD_MAX])


def save_login(user_id: int, site: str, username: str,
               password: str) -> int:
    """Save one website login, encrypted.

    Same site + username saves over the old password instead of
    duplicating (the site + username identify the login; the
    password is the only thing that changes). Returns the login id.
    Raises ValueError on empty fields, KeyStoreError when
    encryption is unavailable (fail closed — never plaintext).
    """
    fernet = _get_fernet()
    site, username, password = _validate(site, username, password)
    _init_logins_table()
    now = _now()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, site, username_enc FROM user_logins "
            "WHERE user_id = ?",
            (user_id,)).fetchall()
        for row in rows:
            if (_decrypt(fernet, row["username_enc"]) == username
                    and row["site"] == site):
                conn.execute(
                    "UPDATE user_logins SET password_enc = ?, "
                    "updated_at = ? WHERE id = ?",
                    (_encrypt(fernet, password), now, row["id"]))
                return row["id"]
        cur = conn.execute(
            "INSERT INTO user_logins (user_id, site, username_enc, "
            "password_enc, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, site, _encrypt(fernet, username),
             _encrypt(fernet, password), now, now))
        return cur.lastrowid


def list_logins(user_id: int) -> list:
    """All of one user's logins, password MASKED:
    [{"id", "site", "username", "masked"}, ...], newest first.
    Raises KeyStoreError when decryption is unavailable."""
    fernet = _get_fernet()
    _init_logins_table()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, site, username_enc FROM user_logins "
            "WHERE user_id = ? ORDER BY site COLLATE NOCASE, id",
            (user_id,)).fetchall()
    return [{"id": row["id"], "site": row["site"],
             "username": _decrypt(fernet, row["username_enc"]),
             "masked": MASKED_PASSWORD}
            for row in rows]


def reveal_login(user_id: int, login_id: int) -> dict | None:
    """One login in full — site, username AND password — for the
    owning user only. Returns None when the id does not belong to
    this user. This is the eye-toggle endpoint; callers must only
    ever call it for the signed-in owner."""
    fernet = _get_fernet()
    _init_logins_table()
    with _connect() as conn:
        row = conn.execute(
            "SELECT site, username_enc, password_enc FROM user_logins "
            "WHERE id = ? AND user_id = ?",
            (login_id, user_id)).fetchone()
    if row is None:
        return None
    return {"id": login_id, "site": row["site"],
            "username": _decrypt(fernet, row["username_enc"]),
            "password": _decrypt(fernet, row["password_enc"])}


def delete_login(user_id: int, login_id: int) -> bool:
    """Delete one login. True when a row belonging to this user
    was removed, False when the id is not theirs."""
    _init_logins_table()
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM user_logins WHERE id = ? AND user_id = ?",
            (login_id, user_id))
        return cur.rowcount > 0


def migrate_from_logins_json(user_id: int, items: list) -> tuple:
    """Move old plaintext wallet logins (from a user's logins.json
    "items" list) into the encrypted store. Returns (moved, kept):
    how many were encrypted and saved, and the items that could
    NOT be moved (empty/invalid ones) so the caller can keep them
    in the old file instead of losing them. Raises KeyStoreError
    when encryption is unavailable — the caller must then leave
    the old file untouched."""
    fernet = _get_fernet()  # fail closed before touching anything
    _init_logins_table()
    moved = 0
    kept = []
    for item in items or []:
        if not isinstance(item, dict):
            kept.append(item)
            continue
        try:
            save_login(user_id, str(item.get("site", "")),
                       str(item.get("username", "")),
                       str(item.get("password", "")))
            moved += 1
        except ValueError:
            kept.append(item)
    return moved, kept


def logins_available() -> bool:
    """True when the login store can encrypt/decrypt
    (cryptography installed and a Fernet key obtainable)."""
    try:
        _get_fernet()
        return True
    except KeyStoreError:
        return False
