"""OPTIONAL Gmail access (read + draft only). Not needed for the agent to run.

Multi-user: every function takes an optional UserContext (ctx).
With ctx, token.json is read from that user's own folder
(data/users/<user_id>/token.json) — one Gmail account per user, never
shared. Without ctx (local CLI use only), the legacy token.json next
to this file is used.

Setup (free, no card) — per user, still manual:
  1. Go to https://console.cloud.google.com — create a free project.
  2. Enable the Gmail API, create OAuth Desktop credentials, download the
     JSON as credentials.json into the user's folder.
  3. Run the OAuth flow once for that user (see gmail_setup.py — it
     still writes the single-user token.json; see the GAP note in the
     multi-user report: there is NO web OAuth flow yet, so a per-user
     token has to be placed in the user's folder by the operator).
  4. Then the OTP tool works for that user.

No password is ever stored. token.json holds an OAuth token you can revoke
any time at https://myaccount.google.com/permissions.
If this file's imports fail, Gmail is simply unavailable — everything else
still works.
"""


def _user_base(ctx=None):
    """Folder holding this user's token.json / credentials.json."""
    from pathlib import Path
    if ctx is not None:
        return Path(ctx.data_dir)
    from tools import app_dir
    return app_dir()


def _service(ctx=None):
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError:
        raise RuntimeError(
            "Gmail extras not installed. Run:\n"
            "  pip install google-api-python-client google-auth-oauthlib\n"
            "Then run python gmail_setup.py (needs credentials.json from "
            "Google Cloud Console — free, no card).")
    import os
    from pathlib import Path
    base = _user_base(ctx)
    creds = None
    token = base / "token.json"
    if token.exists():
        creds = Credentials.from_authorized_user_file(
            str(token), ["https://www.googleapis.com/auth/gmail.readonly",
                         "https://www.googleapis.com/auth/gmail.compose"])
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            token.write_text(creds.to_json())
        else:
            # No web OAuth flow exists for multi-user sign-in yet, and
            # the server must never open an interactive browser login
            # on the user's behalf. Say so plainly instead.
            raise RuntimeError(
                "Gmail is not connected for this user yet. "
                "Place a token.json for this user (from the one-time "
                "Gmail OAuth setup) in their data folder, or ask the "
                "operator to connect Gmail for this account.")
    return build("gmail", "v1", credentials=creds)


def list_recent(n=5, ctx=None):
    """Latest n inbox subjects/senders. Read-only."""
    svc = _service(ctx)
    res = svc.users().messages().list(userId="me", maxResults=n).execute()
    out = []
    for m in res.get("messages", []):
        msg = svc.users().messages().get(
            userId="me", id=m["id"], format="metadata",
            metadataHeaders=["Subject", "From", "Date"]).execute()
        headers = {h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])}
        out.append({"id": m["id"], "from": headers.get("From", "?"),
                    "subject": headers.get("Subject", "(no subject)"),
                    "date": headers.get("Date", "")})
    return out


def search_gmail(query, n=5, ctx=None):
    """Search Gmail. Returns [{id, from, subject, date}]."""
    svc = _service(ctx)
    res = svc.users().messages().list(userId="me", q=query, maxResults=n).execute()
    out = []
    for m in res.get("messages", []):
        msg = svc.users().messages().get(
            userId="me", id=m["id"], format="metadata",
            metadataHeaders=["Subject", "From", "Date"]).execute()
        headers = {h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])}
        out.append({"id": m["id"], "from": headers.get("From", "?"),
                    "subject": headers.get("Subject", "(no subject)"),
                    "date": headers.get("Date", "")})
    return out


def create_draft(to, subject, body, ctx=None):
    """Create (NOT send) a Gmail draft. Sending always needs the user's say-so."""
    import base64
    from email.message import EmailMessage
    svc = _service(ctx)
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    draft = svc.users().drafts().create(
        userId="me", body={"message": {"raw": raw}}).execute()
    return {"draft_id": draft["id"], "note": "Draft created, NOT sent."}


def _body_text(payload):
    """Plain text out of a Gmail message payload (parts, base64url)."""
    import base64
    text = ""
    if payload.get("mimeType", "").startswith("text/"):
        data = payload.get("body", {}).get("data", "")
        if data:
            text += base64.urlsafe_b64decode(data + "==").decode(
                errors="replace")
    for part in payload.get("parts", []) or []:
        text += _body_text(part)
    return text


def find_otp(minutes=15, ctx=None):
    """Latest one-time passcode from the user's Gmail (last `minutes`
    minutes).

    Only works after Gmail OAuth is set up for THIS user (a token.json
    in their own data folder). Reads the user's OWN inbox for
    verification-code emails and returns the newest code as
    {"code", "from", "subject", "date"}. Returns None when Gmail is
    not connected or no recent code was found; raises RuntimeError
    with a plain message when Gmail is not connected for this user.

    Permission: only to finish a job-site login the user asked for.
    Passwords are never read or handled.
    """
    import re
    from datetime import datetime, timezone
    from email.utils import parsedate_to_datetime

    svc = _service(ctx)
    res = svc.users().messages().list(
        userId="me",
        q="OTP OR verification code OR one-time passcode OR sign-in code",
        maxResults=5).execute()
    for m in res.get("messages", []):
        msg = svc.users().messages().get(
            userId="me", id=m["id"], format="full").execute()
        headers = {h["name"]: h["value"]
                   for h in msg.get("payload", {}).get("headers", [])}
        # Only codes from the last `minutes` minutes count.
        try:
            sent = parsedate_to_datetime(headers.get("Date", ""))
            if sent and (datetime.now(timezone.utc) - sent).total_seconds() > minutes * 60:
                continue
        except Exception:
            pass
        body = _body_text(msg.get("payload", {}))
        code = (re.search(r"\b(\d{6})\b", body)
                or re.search(r"\b(\d{8})\b", body)
                or re.search(r"\b(\d{4})\b", body))
        if code:
            return {"code": code.group(1), "from": headers.get("From", "?"),
                    "subject": headers.get("Subject", "(no subject)"),
                    "date": headers.get("Date", "")}
    return None
