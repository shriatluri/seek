"""Link one Gmail account and send one message from it.

This is the only code in seek that can send mail, and only the local page calls it, once per
press of a Send button by the operator. No command line command reaches it.

The link is Google's OAuth flow for installed apps: the page sends the operator to Google,
Google sends them back to this machine (http://127.0.0.1:<port>) with a code, and the code is
exchanged for tokens kept in data/gmail.json, readable only by the operator's user. The
permission asked for is gmail.send plus the account's address: seek can send as the operator
and cannot read, search or delete their mail.

The operator supplies their own OAuth client (SEEK_GOOGLE_CLIENT_ID and
SEEK_GOOGLE_CLIENT_SECRET in .env, type "Desktop app"); the README walks through creating it.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.parse
from email.message import EmailMessage
from email.utils import formataddr
from typing import Any, Dict, Tuple

from . import config, http

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
SCOPES = ("openid", "email", "https://www.googleapis.com/auth/gmail.send")
SEND_SCOPE = SCOPES[2]
PENDING_SECONDS = 600

_pending: Dict[str, Tuple[str, str, float]] = {}   # state -> (code verifier, redirect uri, expires at)
_lock = threading.Lock()


class MailError(Exception):
    """Something the operator can act on. The message is written to be shown to them."""


def client() -> Tuple[str, str]:
    return config.get("SEEK_GOOGLE_CLIENT_ID"), config.get("SEEK_GOOGLE_CLIENT_SECRET")


def token_path():
    return config.data_dir() / "gmail.json"


def _load() -> Dict[str, Any]:
    try:
        data = json.loads(token_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: Dict[str, Any]) -> None:
    path = token_path()
    handle = os.open(str(path) + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump(data, out)
    os.replace(str(path) + ".tmp", str(path))


def status() -> Dict[str, Any]:
    """What the page shows about the link. Never includes a token."""
    stored = _load()
    return {"configured": bool(client()[0]), "linked": bool(stored.get("refresh_token")),
            "address": stored.get("address") or None}


def begin(redirect_uri: str) -> str:
    """Start linking. Returns the Google URL to send the operator to."""
    client_id, _ = client()
    if not client_id:
        raise MailError("Gmail is not set up yet. Add SEEK_GOOGLE_CLIENT_ID and SEEK_GOOGLE_CLIENT_SECRET to .env "
                        "(the README has the steps), then restart seek ui.")
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    now = time.time()
    with _lock:
        for key in [k for k, v in _pending.items() if v[2] < now]:
            del _pending[key]
        _pending[state] = (verifier, redirect_uri, now + PENDING_SECONDS)
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": " ".join(SCOPES),
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        "access_type": "offline", "prompt": "consent",
    })


def _claims(id_token: str) -> Dict[str, Any]:
    """The payload of an ID token that came straight from Google's token endpoint over TLS."""
    try:
        part = id_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError, TypeError):
        return {}


def _token_request(fields: Dict[str, str]) -> Dict[str, Any]:
    client_id, client_secret = client()
    form = dict(fields, client_id=client_id)
    if client_secret:
        form["client_secret"] = client_secret
    try:
        resp = http.fetch(TOKEN_URL, method="POST", form=form, retries=0)
    except http.NetError as err:
        raise MailError(f"Could not reach Google ({err}).") from err
    data = resp.json_or({}) or {}
    if not resp.ok or "access_token" not in data:
        reason = data.get("error_description") or data.get("error") or f"HTTP {resp.status}"
        raise MailError(f"Google refused: {reason}")
    return data


def finish(state: str, code: str) -> str:
    """Complete linking with the code Google sent back. Returns the linked address."""
    with _lock:
        entry = _pending.pop(state or "", None)
    if entry is None or entry[2] < time.time():
        raise MailError("That sign-in was not started from this page, or it took too long. Press Connect Gmail again.")
    verifier, redirect_uri, _ = entry
    data = _token_request({"grant_type": "authorization_code", "code": code, "code_verifier": verifier,
                           "redirect_uri": redirect_uri})
    if SEND_SCOPE not in (data.get("scope") or "").split():
        raise MailError("Google did not grant permission to send. On the consent screen, tick the box that lets "
                        "seek send email on your behalf, then connect again.")
    if not data.get("refresh_token"):
        raise MailError("Google did not return a lasting link. Remove seek under myaccount.google.com/permissions, "
                        "then connect again.")
    address = (_claims(data.get("id_token") or "").get("email") or "").strip()
    _save({"refresh_token": data["refresh_token"], "access_token": data["access_token"],
           "expires_at": time.time() + float(data.get("expires_in") or 0), "address": address})
    return address


def _access_token() -> str:
    stored = _load()
    if not stored.get("refresh_token"):
        raise MailError("Gmail is not connected. Press Connect Gmail first.")
    if stored.get("access_token") and float(stored.get("expires_at") or 0) > time.time() + 60:
        return stored["access_token"]
    try:
        data = _token_request({"grant_type": "refresh_token", "refresh_token": stored["refresh_token"]})
    except MailError as err:
        raise MailError(f"The Gmail link no longer works ({err}). Press Connect Gmail again.") from err
    stored.update(access_token=data["access_token"], expires_at=time.time() + float(data.get("expires_in") or 0))
    _save(stored)
    return stored["access_token"]


def build_message(to: str, subject: str, body: str, from_name: str = "", from_address: str = "") -> EmailMessage:
    """A plain-text message. A line break in an address or subject raises ValueError."""
    message = EmailMessage()
    if from_address:
        message["From"] = formataddr((from_name, from_address))
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    return message


def send(to: str, subject: str, body: str, from_name: str = "") -> str:
    """Send one message from the linked account. Returns Gmail's id for it.

    Not retried: a retry after a timeout could deliver the same message twice.
    """
    token = _access_token()
    message = build_message(to, subject, body, from_name, _load().get("address") or "")
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
    try:
        resp = http.fetch(SEND_URL, method="POST", json_body={"raw": raw}, retries=0, timeout=40,
                          headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    except http.NetError as err:
        raise MailError(f"Could not reach Gmail ({err}). Check your Sent folder before trying again: "
                        "the message may have gone out.") from err
    data = resp.json_or({}) or {}
    if not resp.ok or not data.get("id"):
        detail = ((data.get("error") or {}).get("message") if isinstance(data.get("error"), dict) else None)
        raise MailError(f"Gmail did not send it: {detail or 'HTTP ' + str(resp.status)}")
    return str(data["id"])


def unlink() -> None:
    """Forget the link here and ask Google to revoke it."""
    stored = _load()
    try:
        token_path().unlink()
    except OSError:
        pass
    if stored.get("refresh_token"):
        try:
            http.fetch(REVOKE_URL, method="POST", form={"token": stored["refresh_token"]}, retries=0)
        except http.NetError:
            pass
