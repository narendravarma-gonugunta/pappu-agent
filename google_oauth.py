"""Google account connection for Pappu (multi-user) — v35.

One "Connect Google" button in Settings links the user's Google
account with READ-ONLY scopes for Gmail + Calendar + Drive, using
the standard OAuth 2.0 web flow (stdlib + requests only — no
google-api-python-client, no google-auth-oauthlib).

Fixed contract:
- Redirect URI (registered in the Google Cloud OAuth client):
  https://pappu-agent-production.up.railway.app/api/gmail/callback
- Client ID / secret come ONLY from env vars
  PAPPU_GOOGLE_CLIENT_ID / PAPPU_GOOGLE_CLIENT_SECRET. They are
  never in code, never in files, never logged. A separate setup
  step creates the Google Cloud OAuth client and puts these two
  values into the server's env vars.
- Scopes (all read-only; sending mail / editing files is NOT
  included — that is a follow-up):
    https://www.googleapis.com/auth/gmail.readonly
    https://www.googleapis.com/auth/calendar.readonly
    https://www.googleapis.com/auth/drive.readonly

Tokens are stored per user, encrypted at rest with the same Fernet
scheme as keys.py (PAPPU_SECRET_KEY env var, SHA-256-derived when
it is a hex secret, or data/secret.key), in data/users.db table
user_google_tokens. The table lives in users.db, so on Railway it
survives redeploys on the mounted volume, like API keys do.
Access tokens refresh automatically when expired. Tokens are
never logged, never returned by any endpoint, never shared
between users. Disconnect revokes the refresh token at Google
(best effort) and deletes the stored row.

Google Cloud setup notes (for the README / operator):
- The Google Cloud project needs the Gmail API, Google Calendar
  API and Google Drive API enabled.
- While the OAuth consent screen is in Testing, only Google
  accounts added as test users can connect.
"""

import base64
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import requests

from auth import _connect, init_db
from keys import KeyStoreError, _decrypt, _encrypt, _get_fernet

# Fixed contract — do not change. This exact URI must be registered
# in the Google Cloud OAuth client (Authorized redirect URIs).
REDIRECT_URI = ("https://pappu-agent-production.up.railway.app"
                "/api/gmail/callback")

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"

GMAIL_API = "https://gmail.googleapis.com/gmail/v1"
CALENDAR_API = "https://www.googleapis.com/calendar/v3"
DRIVE_API = "https://www.googleapis.com/drive/v3"

SCOPE_GMAIL = "https://www.googleapis.com/auth/gmail.readonly"
SCOPE_CALENDAR = "https://www.googleapis.com/auth/calendar.readonly"
SCOPE_DRIVE = "https://www.googleapis.com/auth/drive.readonly"
SCOPES = [SCOPE_GMAIL, SCOPE_CALENDAR, SCOPE_DRIVE]

# Scope -> short name used in the status response.
SCOPE_NAMES = {
    SCOPE_GMAIL: "gmail",
    SCOPE_CALENDAR: "calendar",
    SCOPE_DRIVE: "drive",
}

STATE_TTL_S = 600  # OAuth state tokens live 10 minutes, single use.
TOKEN_REFRESH_LEEWAY_S = 60  # refresh a minute before expiry.
HTTP_TIMEOUT_S = 20

# What the agent says when a Google tool is called but the user has
# not connected Google yet — plain, no how-to guide.
NOT_CONNECTED_MSG = (
    "Google is not connected yet — tap Connect Google in Settings, "
    "then ask me again.")
NOT_CONFIGURED_MSG = (
    "Gmail setup is not finished on the server yet — the Google "
    "client details still need to be added. Tell the app owner.")

# Pending OAuth states: state -> (user_id, expires_epoch). In-memory,
# per process; Railway runs one replica, and states live 10 minutes.
_PENDING_STATES = {}


class GoogleError(Exception):
    """A Google call failed (short, user-safe message)."""


class GoogleNotConnected(GoogleError):
    """This user has no Google tokens stored — not connected."""


class GoogleNotConfigured(GoogleError):
    """The server has no Google OAuth client configured (env vars)."""


def google_configured() -> bool:
    """True when the OAuth client ID + secret env vars are set."""
    return bool((os.environ.get("PAPPU_GOOGLE_CLIENT_ID") or "").strip()
                and (os.environ.get("PAPPU_GOOGLE_CLIENT_SECRET") or "")
                .strip())


def google_available() -> bool:
    """True when the token store can encrypt/decrypt (cryptography
    installed and a Fernet key obtainable)."""
    try:
        _get_fernet()
        return True
    except KeyStoreError:
        return False


def _prune_states():
    now = time.time()
    for state in [s for s, (_, exp) in _PENDING_STATES.items()
                  if exp <= now]:
        _PENDING_STATES.pop(state, None)


def build_auth_url(user_id: int) -> str:
    """Google sign-in URL for this user. Raises GoogleNotConfigured
    when the server has no OAuth client yet (the Connect button
    must show the setup message instead of crashing)."""
    if not google_configured():
        raise GoogleNotConfigured(NOT_CONFIGURED_MSG)
    _prune_states()
    state = secrets.token_urlsafe(32)
    _PENDING_STATES[state] = (int(user_id), time.time() + STATE_TTL_S)
    params = {
        "client_id": os.environ["PAPPU_GOOGLE_CLIENT_ID"].strip(),
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        # offline + consent: Google returns a refresh token, so
        # Pappu can keep reading mail after the first hour without
        # asking the user to sign in again.
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    return GOOGLE_AUTH_URL + "?" + urlencode(params)


def consume_state(state: str, user_id: int) -> bool:
    """Check an OAuth state token on callback: it must exist, be
    unexpired, belong to this signed-in user, and is single-use
    (consumed whether it passes or not)."""
    if not state:
        return False
    _prune_states()
    found = _PENDING_STATES.pop(state, None)
    if found is None:
        return False
    owner_id, _expires = found
    return owner_id == int(user_id)


def _token_request(data: dict) -> dict:
    """POST to Google's token endpoint. Returns the JSON body, or
    raises GoogleError with a short message (never the secret)."""
    try:
        resp = requests.post(GOOGLE_TOKEN_URL, data=data,
                             timeout=HTTP_TIMEOUT_S)
    except requests.RequestException as e:
        raise GoogleError(f"Could not reach Google: {e}")
    try:
        body = resp.json()
    except ValueError:
        raise GoogleError("Google gave an unreadable reply.")
    if resp.status_code != 200:
        err = (body.get("error_description")
               or body.get("error")
               or f"HTTP {resp.status_code}")
        raise GoogleError(f"Google sign-in failed: {err}")
    return body


def exchange_code_for_tokens(code: str) -> dict:
    """Swap an authorisation code for tokens. Returns the token
    body (access_token, refresh_token, expires_in, scope)."""
    if not google_configured():
        raise GoogleNotConfigured(NOT_CONFIGURED_MSG)
    return _token_request({
        "code": code,
        "client_id": os.environ["PAPPU_GOOGLE_CLIENT_ID"].strip(),
        "client_secret": os.environ["PAPPU_GOOGLE_CLIENT_SECRET"].strip(),
        "redirect_uri": REDIRECT_URI,
        "grant_type": "authorization_code",
    })


def refresh_access_token(refresh_token: str) -> dict:
    """Swap a refresh token for a fresh access token. Returns the
    token body (access_token, expires_in, scope)."""
    if not google_configured():
        raise GoogleNotConfigured(NOT_CONFIGURED_MSG)
    return _token_request({
        "refresh_token": refresh_token,
        "client_id": os.environ["PAPPU_GOOGLE_CLIENT_ID"].strip(),
        "client_secret": os.environ["PAPPU_GOOGLE_CLIENT_SECRET"].strip(),
        "grant_type": "refresh_token",
    })


# ------------------------------------------------------------------ storage

def _init_google_table():
    init_db()
    with _connect() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS user_google_tokens (
                   user_id INTEGER PRIMARY KEY REFERENCES users(id),
                   access_enc BLOB,
                   refresh_enc BLOB,
                   expiry TEXT,
                   email TEXT,
                   scope TEXT,
                   updated_at TEXT NOT NULL
               )""")


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def save_google_tokens(user_id: int, tokens: dict, email: str) -> None:
    """Store (encrypt) a user's Google tokens. `tokens` is the body
    from exchange_code_for_tokens / refresh_access_token. Passing a
    body without a refresh_token keeps the stored one (refresh
    responses usually do not include a new refresh token).
    Raises KeyStoreError when encryption is unavailable (fail
    closed — tokens are never stored plaintext)."""
    fernet = _get_fernet()
    _init_google_table()
    access = (tokens.get("access_token") or "").strip()
    refresh = (tokens.get("refresh_token") or "").strip()
    expires_in = tokens.get("expires_in") or 3600
    try:
        expires_in = int(expires_in)
    except (TypeError, ValueError):
        expires_in = 3600
    expiry = (datetime.now(timezone.utc)
              + timedelta(seconds=expires_in)).isoformat()
    scope = (tokens.get("scope") or " ".join(SCOPES)).strip()
    now = _now_iso()
    with _connect() as conn:
        row = conn.execute(
            "SELECT refresh_enc FROM user_google_tokens WHERE user_id = ?",
            (user_id,)).fetchone()
        old_refresh = row["refresh_enc"] if row else None
        conn.execute(
            "INSERT INTO user_google_tokens (user_id, access_enc, "
            "refresh_enc, expiry, email, scope, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "access_enc=excluded.access_enc, "
            "refresh_enc=excluded.refresh_enc, "
            "expiry=excluded.expiry, email=excluded.email, "
            "scope=excluded.scope, updated_at=excluded.updated_at",
            (user_id,
             _encrypt(fernet, access) if access else None,
             _encrypt(fernet, refresh) if refresh else old_refresh,
             expiry, (email or "").strip()[:200], scope, now))


def get_google_status(user_id: int) -> dict:
    """What GET /api/google/status returns: {"connected", "email",
    "gmail", "calendar", "drive"} — which of the three services
    this user's granted scopes cover. Raises KeyStoreError when
    decryption is unavailable."""
    fernet = _get_fernet()
    _init_google_table()
    with _connect() as conn:
        row = conn.execute(
            "SELECT refresh_enc, email, scope FROM user_google_tokens "
            "WHERE user_id = ?",
            (user_id,)).fetchone()
    if row is None or not _decrypt(fernet, row["refresh_enc"]):
        return {"connected": False, "email": "",
                "gmail": False, "calendar": False, "drive": False}
    granted = set((row["scope"] or "").split())
    return {
        "connected": True,
        "email": row["email"] or "",
        "gmail": SCOPE_GMAIL in granted,
        "calendar": SCOPE_CALENDAR in granted,
        "drive": SCOPE_DRIVE in granted,
    }


def disconnect_google(user_id: int) -> bool:
    """Disconnect Google for this user: revoke the refresh token at
    Google (best effort — a failed revoke still deletes the row)
    and delete the stored tokens. True when a row was removed."""
    fernet = _get_fernet()
    _init_google_table()
    refresh = ""
    with _connect() as conn:
        row = conn.execute(
            "SELECT refresh_enc FROM user_google_tokens WHERE user_id = ?",
            (user_id,)).fetchone()
        if row is not None:
            refresh = _decrypt(fernet, row["refresh_enc"])
    if refresh:
        try:
            requests.post(GOOGLE_REVOKE_URL, data={"token": refresh},
                          timeout=10)
        except requests.RequestException:
            pass
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM user_google_tokens WHERE user_id = ?",
            (user_id,))
        return cur.rowcount > 0


def get_valid_access_token(user_id: int) -> str:
    """A working access token for this user, refreshing it first
    when it is expired (and saving the fresh tokens). Raises
    GoogleNotConnected when Google is not connected for this user
    (or the stored grant was revoked at Google — the row is then
    deleted so the status honestly shows "not connected")."""
    fernet = _get_fernet()
    _init_google_table()
    with _connect() as conn:
        row = conn.execute(
            "SELECT access_enc, refresh_enc, expiry FROM "
            "user_google_tokens WHERE user_id = ?",
            (user_id,)).fetchone()
    if row is None:
        raise GoogleNotConnected(NOT_CONNECTED_MSG)
    refresh = _decrypt(fernet, row["refresh_enc"])
    if not refresh:
        raise GoogleNotConnected(NOT_CONNECTED_MSG)
    access = _decrypt(fernet, row["access_enc"])
    try:
        expiry = datetime.fromisoformat(row["expiry"] or "")
    except ValueError:
        expiry = None
    now = datetime.now(timezone.utc)
    if access and expiry and (expiry - now).total_seconds() > \
            TOKEN_REFRESH_LEEWAY_S:
        return access
    try:
        fresh = refresh_access_token(refresh)
    except GoogleError as e:
        msg = str(e).lower()
        if "invalid_grant" in msg or "deleted" in msg or "revoked" in msg:
            # The grant is gone at Google — stop pretending to be
            # connected; the user reconnects in Settings.
            disconnect_google(user_id)
            raise GoogleNotConnected(NOT_CONNECTED_MSG)
        raise
    save_google_tokens(user_id, fresh, _stored_email(user_id))
    return (fresh.get("access_token") or "").strip()


def _stored_email(user_id: int) -> str:
    with _connect() as conn:
        row = conn.execute(
            "SELECT email FROM user_google_tokens WHERE user_id = ?",
            (user_id,)).fetchone()
    return (row["email"] if row else "") or ""


# ------------------------------------------------------------ Google clients

def _api_get(access_token: str, url: str, params: dict = None) -> dict:
    """One authorised GET to a Google API. Raises GoogleError with
    a short message on failure (never the token)."""
    try:
        resp = requests.get(
            url, params=params or {},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=HTTP_TIMEOUT_S)
    except requests.RequestException as e:
        raise GoogleError(f"Could not reach Google: {e}")
    try:
        body = resp.json()
    except ValueError:
        raise GoogleError("Google gave an unreadable reply.")
    if resp.status_code == 401:
        raise GoogleError(
            "Google said the connection expired — reconnect Google "
            "in Settings.")
    if resp.status_code != 200:
        err = ""
        try:
            err = body["error"].get("message", "")
        except Exception:
            pass
        raise GoogleError(
            f"Google call failed ({resp.status_code})"
            + (f": {err}" if err else "."))
    return body


def get_profile_email(access_token: str) -> str:
    """The Gmail address this token belongs to (Gmail profile
    endpoint — covered by the gmail.readonly scope)."""
    body = _api_get(access_token, GMAIL_API + "/users/me/profile")
    return (body.get("emailAddress") or "").strip()


def _message_headers(msg: dict) -> dict:
    return {h["name"]: h["value"]
            for h in msg.get("payload", {}).get("headers", [])}


def _metadata(msg_id: str, access_token: str) -> dict:
    """One message's From/Subject/Date/snippet, without its body."""
    msg = _api_get(access_token,
                   f"{GMAIL_API}/users/me/messages/{msg_id}",
                   {"format": "metadata",
                    "metadataHeaders": ["Subject", "From", "Date"]})
    headers = _message_headers(msg)
    return {"id": msg_id,
            "from": headers.get("From", "?"),
            "subject": headers.get("Subject", "(no subject)"),
            "date": headers.get("Date", ""),
            "snippet": msg.get("snippet", "")}


def gmail_search(access_token: str, query: str, n: int = 5) -> list:
    """Search the user's Gmail. Returns [{id, from, subject, date,
    snippet}], newest first. Read-only."""
    n = max(1, min(int(n or 5), 20))
    body = _api_get(access_token, GMAIL_API + "/users/me/messages",
                    {"q": query or "", "maxResults": n})
    return [_metadata(m["id"], access_token)
            for m in body.get("messages", [])]


def gmail_list_unread(access_token: str, n: int = 5) -> list:
    """Latest unread inbox mail. Read-only."""
    return gmail_search(access_token, "in:inbox is:unread", n)


def _body_text(payload: dict) -> str:
    """Plain text out of a Gmail message payload (parts, base64url).
    Same recursion as the old gmail_tools helper."""
    text = ""
    if payload.get("mimeType", "").startswith("text/"):
        data = payload.get("body", {}).get("data", "")
        if data:
            try:
                text += base64.urlsafe_b64decode(
                    data + "=" * (-len(data) % 4)).decode(errors="replace")
            except Exception:
                pass
    for part in payload.get("parts", []) or []:
        text += _body_text(part)
    return text


def gmail_get_message(access_token: str, msg_id: str) -> dict:
    """One message in full: {id, from, subject, date, body}.
    Read-only."""
    msg = _api_get(access_token,
                   f"{GMAIL_API}/users/me/messages/{msg_id}",
                   {"format": "full"})
    headers = _message_headers(msg)
    return {"id": msg_id,
            "from": headers.get("From", "?"),
            "subject": headers.get("Subject", "(no subject)"),
            "date": headers.get("Date", ""),
            "body": _body_text(msg.get("payload", {}))}


def gmail_find_otp(access_token: str, minutes: int = 15):
    """Latest one-time passcode from Gmail (last `minutes` minutes).

    Same rule as the laptop agent's get_otp: reads the user's OWN
    inbox for verification-code mail and returns the newest code
    as {"code", "from", "subject", "date"}. Returns None when no
    recent code was found. Passwords are never read or handled.
    """
    res = _api_get(access_token, GMAIL_API + "/users/me/messages",
                   {"q": "OTP OR verification code OR one-time "
                         "passcode OR sign-in code",
                    "maxResults": 5})
    for m in res.get("messages", []):
        msg = gmail_get_message(access_token, m["id"])
        try:
            from email.utils import parsedate_to_datetime
            sent = parsedate_to_datetime(msg.get("date", ""))
            if sent and (datetime.now(timezone.utc) - sent).total_seconds() \
                    > minutes * 60:
                continue
        except Exception:
            pass
        code = (re.search(r"\b(\d{6})\b", msg.get("body", ""))
                or re.search(r"\b(\d{8})\b", msg.get("body", ""))
                or re.search(r"\b(\d{4})\b", msg.get("body", "")))
        if code:
            return {"code": code.group(1), "from": msg["from"],
                    "subject": msg["subject"], "date": msg["date"]}
    return None


def calendar_list(access_token: str, n: int = 10) -> list:
    """Upcoming Google Calendar events: [{title, start, end,
    attendees}], soonest first. Read-only."""
    n = max(1, min(int(n or 10), 25))
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    body = _api_get(
        access_token, CALENDAR_API + "/calendars/primary/events",
        {"timeMin": now, "maxResults": n, "singleEvents": "true",
         "orderBy": "startTime"})
    out = []
    for ev in body.get("items", []):
        start = ev.get("start", {}) or {}
        end = ev.get("end", {}) or {}
        out.append({
            "title": ev.get("summary", "(no title)"),
            "start": start.get("dateTime") or start.get("date", ""),
            "end": end.get("dateTime") or end.get("date", ""),
            "attendees": [a.get("email", "")
                          for a in ev.get("attendees", []) or []],
        })
    return out


def drive_search(access_token: str, query: str, n: int = 10) -> list:
    """Search Google Drive files by name: [{id, name, type,
    modified, link}]. Read-only."""
    n = max(1, min(int(n or 10), 20))
    q = (query or "").strip()
    if not q:
        raise GoogleError("Say what file to look for.")
    # Drive query language: single quotes are escaped by doubling.
    dq = q.replace("'", "\\'")
    body = _api_get(
        access_token, DRIVE_API + "/files",
        {"q": f"name contains '{dq}' and trashed = false",
         "fields": "files(id,name,mimeType,modifiedTime,webViewLink)",
         "pageSize": n, "orderBy": "modifiedTime desc"})
    out = []
    for f in body.get("files", []):
        out.append({
            "id": f.get("id", ""),
            "name": f.get("name", ""),
            "type": ("folder" if f.get("mimeType")
                     == "application/vnd.google-apps.folder" else "file"),
            "modified": f.get("modifiedTime", ""),
            "link": f.get("webViewLink", ""),
        })
    return out


# ------------------------------------------------- per-user tool entry points

def gmail_search_for_user(user_id: int, query: str, n: int = 5) -> list:
    """Gmail search for one user (agent tool entry point)."""
    return gmail_search(get_valid_access_token(user_id), query, n)


def gmail_unread_for_user(user_id: int, n: int = 5) -> list:
    """Unread inbox mail for one user."""
    return gmail_list_unread(get_valid_access_token(user_id), n)


def gmail_otp_for_user(user_id: int, minutes: int = 15):
    """Latest OTP for one user (agent tool entry point)."""
    return gmail_find_otp(get_valid_access_token(user_id), minutes)


def calendar_for_user(user_id: int, n: int = 10) -> list:
    """Upcoming calendar events for one user."""
    return calendar_list(get_valid_access_token(user_id), n)


def drive_search_for_user(user_id: int, query: str, n: int = 10) -> list:
    """Drive file search for one user."""
    return drive_search(get_valid_access_token(user_id), query, n)
