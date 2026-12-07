"""Per-user API keys for Pappu (multi-user).

Each user pastes their OWN free keys once (Settings) — Gemini, Groq,
OpenRouter, NVIDIA, Mistral, SambaNova, Hugging Face, and Cloudflare
(token + account ID). Keys are stored in SQLite (data/users.db, table
user_keys) ENCRYPTED at rest with Fernet (AES-128-CBC + HMAC, from
the `cryptography` package). All 8 providers are free, no card
needed anywhere (see providers.py for the free limits).

Fernet key source, in order:
  1. PAPPU_SECRET_KEY env var (a Fernet key, base64 urlsafe 32 bytes).
     Set this on the server (Render: env var, sync: false).
  2. data/secret.key — generated once on first run and kept server-side.
     NEVER committed (see .gitignore). If this file is lost, stored keys
     cannot be decrypted — users just re-enter their keys.

FAIL CLOSED: if `cryptography` cannot be imported, or no Fernet key
can be obtained, every keys operation raises KeyStoreError and the
keys endpoints return a clear error. Keys are NEVER stored in
plaintext, NEVER returned in full by any endpoint (masked: last 4
chars only), NEVER logged, and NEVER shared between users.
"""

import base64
import os
from pathlib import Path

from auth import DATA_ROOT, USERS_DB, _connect, init_db

SECRET_KEY_FILE = DATA_ROOT / "secret.key"

MASKED_LEN = 4


class KeyStoreError(Exception):
    """Raised when the key store cannot work safely (fail closed)."""


def _get_fernet():
    """Return a Fernet instance, or raise KeyStoreError (fail closed)."""
    try:
        from cryptography.fernet import Fernet, InvalidToken  # noqa: F401
    except ImportError:
        raise KeyStoreError(
            "Key storage is unavailable: the 'cryptography' package is "
            "not installed. Run: pip install -r requirements.txt")
    raw = (os.environ.get("PAPPU_SECRET_KEY") or "").strip()
    if raw:
        # A Fernet key (urlsafe-base64, 32 bytes) is used as-is.
        # Anything else (e.g. a long random hex string from
        # secrets.token_hex(32)) is DERIVED into a Fernet key with
        # SHA-256 — still safe as long as the secret has real entropy.
        # Either way, changing this value makes previously stored
        # keys undecryptable (users just re-enter their keys).
        try:
            decoded = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
            if len(decoded) == 32:
                return Fernet(raw.encode("utf-8"))
        except Exception:
            pass
        if len(raw) < 16:
            raise KeyStoreError(
                "PAPPU_SECRET_KEY is too short — use a long random "
                "secret (32+ characters).")
        import hashlib
        derived = base64.urlsafe_b64encode(
            hashlib.sha256(raw.encode("utf-8")).digest())
        return Fernet(derived)
    # Persistent server-side key file (generated once, never committed).
    try:
        DATA_ROOT.mkdir(parents=True, exist_ok=True)
        if SECRET_KEY_FILE.exists():
            raw = SECRET_KEY_FILE.read_text(encoding="utf-8").strip()
        else:
            raw = Fernet.generate_key().decode()
            SECRET_KEY_FILE.write_text(raw + "\n", encoding="utf-8")
            try:
                os.chmod(SECRET_KEY_FILE, 0o600)
            except OSError:
                pass
        return Fernet(raw.encode("utf-8"))
    except KeyStoreError:
        raise
    except Exception as e:
        raise KeyStoreError(f"Could not load the server key file: {e}")


# Field name -> SQLite column. New providers were added in v29;
# _ensure_columns() migrates existing databases (ALTER TABLE) so
# users who signed up before keep their Gemini/Groq keys.
KEY_COLUMNS = {
    "gemini": "gemini_enc",
    "groq": "groq_enc",
    "openrouter": "openrouter_enc",
    "nvidia": "nvidia_enc",
    "mistral": "mistral_enc",
    "sambanova": "sambanova_enc",
    "huggingface": "hf_enc",
    "cloudflare_token": "cloudflare_token_enc",
    "cloudflare_account_id": "cloudflare_account_enc",
}
# POST /api/keys field name for each stored field.
KEY_POST_FIELDS = {
    "gemini": "gemini_key",
    "groq": "groq_key",
    "openrouter": "openrouter_key",
    "nvidia": "nvidia_key",
    "mistral": "mistral_key",
    "sambanova": "sambanova_key",
    "huggingface": "hf_key",
    "cloudflare_token": "cloudflare_token",
    "cloudflare_account_id": "cloudflare_account_id",
}


def _init_keys_table():
    init_db()
    with _connect() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS user_keys (
                   user_id INTEGER PRIMARY KEY REFERENCES users(id),
                   gemini_enc BLOB,
                   groq_enc BLOB,
                   updated_at TEXT NOT NULL
               )""")
        _ensure_columns(conn)


def _ensure_columns(conn):
    """Add any missing provider columns (v29 migration for existing
    databases — CREATE TABLE only covers brand-new ones)."""
    have = {row[1] for row in conn.execute(
        "PRAGMA table_info(user_keys)").fetchall()}
    for column in KEY_COLUMNS.values():
        if column not in have:
            conn.execute(
                f"ALTER TABLE user_keys ADD COLUMN {column} BLOB")


def _clean_key_value(value: str) -> str:
    """Clean a pasted key before encrypting it (v36.3 — same rule as
    providers._clean_key: strip whitespace, surrounding quotes and
    a leading 'Bearer ' so the stored value is the bare key).
    providers.require_key cleans again at use time, which also
    covers keys saved before this fix."""
    value = (value or "").strip().strip("\"'").strip()
    while value.lower().startswith("bearer "):
        value = value[7:].strip().strip("\"'").strip()
    if value.lower() == "bearer":
        # Just the word "Bearer" on its own is not a key.
        value = ""
    return value


def _encrypt(fernet, value: str):
    if not value:
        return None
    return fernet.encrypt(value.encode("utf-8"))


def _decrypt(fernet, blob):
    if not blob:
        return ""
    try:
        from cryptography.fernet import InvalidToken
        return fernet.decrypt(bytes(blob)).decode("utf-8")
    except InvalidToken:
        # Key rotated / secret.key lost: the stored value is unreadable.
        # Treat as "no key" rather than crashing; the user re-enters it.
        return ""


def set_user_keys(user_id: int, gemini_key: str = None,
                  groq_key: str = None, openrouter_key: str = None,
                  nvidia_key: str = None, mistral_key: str = None,
                  sambanova_key: str = None, hf_key: str = None,
                  cloudflare_token: str = None,
                  cloudflare_account_id: str = None) -> None:
    """Save (encrypt) any keys for a user.

    Passing None leaves that key untouched; passing "" clears it.
    Raises KeyStoreError when encryption is unavailable (fail closed).
    """
    fernet = _get_fernet()
    _init_keys_table()
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    new_values = {
        "gemini": gemini_key, "groq": groq_key,
        "openrouter": openrouter_key, "nvidia": nvidia_key,
        "mistral": mistral_key, "sambanova": sambanova_key,
        "huggingface": hf_key, "cloudflare_token": cloudflare_token,
        "cloudflare_account_id": cloudflare_account_id,
    }
    with _connect() as conn:
        cols = ", ".join(KEY_COLUMNS.values())
        row = conn.execute(
            f"SELECT {cols} FROM user_keys WHERE user_id = ?",
            (user_id,)).fetchone()
        enc = {}
        for field, column in KEY_COLUMNS.items():
            enc[field] = row[column] if row else None
            value = new_values[field]
            if value is not None:
                enc[field] = _encrypt(fernet, _clean_key_value(value))
        set_clause = ", ".join(
            f"{column}=excluded.{column}" for column in KEY_COLUMNS.values())
        conn.execute(
            "INSERT INTO user_keys (user_id, " + cols + ", updated_at)"
            " VALUES (?, " + ", ".join("?" * len(KEY_COLUMNS)) + ", ?)"
            " ON CONFLICT(user_id) DO UPDATE SET "
            + set_clause + ", updated_at=excluded.updated_at",
            (user_id, *[enc[f] for f in KEY_COLUMNS], now))


def get_user_keys(user_id: int) -> dict:
    """Return all keys for one user, "" for any that are not set:
    {"gemini", "groq", "openrouter", "nvidia", "mistral",
    "sambanova", "huggingface", "cloudflare_token",
    "cloudflare_account_id"}.

    Raises KeyStoreError when decryption is unavailable (fail closed),
    so a caller never silently falls back to another key source.
    """
    fernet = _get_fernet()
    _init_keys_table()
    with _connect() as conn:
        cols = ", ".join(KEY_COLUMNS.values())
        row = conn.execute(
            f"SELECT {cols} FROM user_keys WHERE user_id = ?",
            (user_id,)).fetchone()
    if row is None:
        return {field: "" for field in KEY_COLUMNS}
    return {field: _decrypt(fernet, row[KEY_COLUMNS[field]])
            for field in KEY_COLUMNS}


def mask_key(key: str) -> str:
    """Masked form for display: only the last 4 chars, e.g. '••••abcd'."""
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= MASKED_LEN:
        return "•" * len(key)
    return "•" * 8 + key[-MASKED_LEN:]


def get_masked_keys(user_id: int) -> dict:
    """What GET /api/keys returns: {field: {set, masked}, ...} for
    every provider (plus the Cloudflare account ID)."""
    keys = get_user_keys(user_id)
    out = {}
    for name in KEY_COLUMNS:
        k = keys.get(name, "")
        out[name] = {"set": bool(k), "masked": mask_key(k) if k else ""}
    return out


def keys_available() -> bool:
    """True when the key store can encrypt/decrypt (cryptography
    installed and a Fernet key obtainable). Used for a clear error
    message instead of a crash."""
    try:
        _get_fernet()
        return True
    except KeyStoreError:
        return False
