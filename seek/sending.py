"""The rules a message must pass before it leaves, and the one place that calls gmail.send.

Sending cannot be undone, so every send goes through `send_draft`, which refuses unless all of
these hold:
  - the person has a stored work address, and it is not marked invalid;
  - the address is the one the operator was shown when they pressed Send;
  - the text is a one-line subject and a message with no `[placeholder]` left in it;
  - a Gmail account is linked;
  - nothing has already gone out to this person about this posting;
  - fewer than the daily limit have been sent in the last 24 hours.
One send runs at a time. Only the local page calls this, once per press of Send; see rule 1 in
CLAUDE.md before adding another caller.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from datetime import timedelta
from typing import Any, Dict, Tuple

from . import config, db, gmail, outreach, track
from .util import now

DAILY_CAP = 20          # SEEK_SEND_DAILY_CAP overrides it
_PLACEHOLDER = re.compile(r"\[[^\]\n]{8,}\]")   # "[One sentence on what you did ...]" left in a draft
_lock = threading.Lock()


class Refused(ValueError):
    """The message was not sent. The text says why, in words fit to show the operator."""


def cap() -> int:
    return max(0, config.get_int("SEEK_SEND_DAILY_CAP", DAILY_CAP))


def sent_today(conn: sqlite3.Connection) -> int:
    """Messages sent from here in the last 24 hours."""
    since = (now() - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    row = db.one(conn, "SELECT COUNT(*) AS n FROM outreach WHERE sent_via = 'gmail' AND sent_at >= ?", (since,))
    return int(row["n"]) if row else 0


def status(conn: sqlite3.Connection) -> Dict[str, Any]:
    """What the page shows about sending: the link, and how much of today's limit is used."""
    return dict(gmail.status(), sent_today=sent_today(conn), daily_cap=cap())


def clean_text(subject: Any, body: Any) -> Tuple[str, str]:
    """A draft's subject and message, tidied, or Refused if they could not be a message."""
    if not isinstance(subject, str) or not isinstance(body, str):
        raise Refused("a draft needs a subject and a message")
    subject = subject.strip()
    body = body.replace("\r\n", "\n").strip()
    if not subject or "\n" in subject or "\r" in subject or len(subject) > 200:
        raise Refused("the subject must be one line of at most 200 characters")
    if not 20 <= len(body) <= 20000:
        raise Refused("the message must be between 20 and 20,000 characters")
    return subject, body


def send_draft(conn: sqlite3.Connection, job: Dict[str, Any], person: Dict[str, Any], subject: Any, body: Any,
               confirmed_to: Any, sender_name: str = "") -> str:
    """Send one message to one person about one posting, then record it. Returns what happened.

    confirmed_to is the address the operator saw in the confirmation; a different stored address
    means the page was out of date, and nothing is sent.
    """
    subject, body = clean_text(subject, body)
    address = (person.get("email") or "").strip()
    if not address:
        raise Refused(f"there is no address for {person['full_name']}")
    if person.get("email_status") == "invalid":
        raise Refused(f"{address} is marked invalid (a message to it bounced, or a check failed)")
    if confirmed_to != address:
        raise Refused("the address changed since this page was drawn. Reload and check it before sending.")
    found = _PLACEHOLDER.search(subject) or _PLACEHOLDER.search(body)
    if found:
        raise Refused(f"the draft still has a placeholder to fill in: {found.group(0)[:60]}")
    if not gmail.status()["linked"]:
        raise Refused("Gmail is not connected. Press Connect Gmail first.")
    with _lock:
        row = db.one(conn, "SELECT status FROM outreach WHERE job_id = ? AND person_id = ? AND channel = 'email'",
                     (job["id"], person["id"]))
        if row is not None and row["status"] != "drafted":
            raise Refused(f"a message to {person['full_name']} about this posting was already recorded as "
                          f"'{row['status']}'. Nothing was sent.")
        limit = cap()
        if sent_today(conn) >= limit:
            raise Refused(f"the limit of {limit} messages in 24 hours has been reached (SEEK_SEND_DAILY_CAP). "
                          "Nothing was sent.")
        outreach.save_draft(conn, job["id"], person["id"], subject, body)
        conn.commit()
        try:
            message_id = gmail.send(address, subject, body, from_name=sender_name)
        except gmail.MailError as err:
            raise Refused(str(err)) from err
        try:
            follow_up = track.record_outreach(conn, job, person, "sent", channel="email", sent_via="gmail",
                                              message_id=message_id)
        except sqlite3.Error as err:
            raise Refused(f"The message to {address} WAS sent, but recording it failed ({err}). "
                          "Mark it sent by hand; do not send it again.") from err
    return f"Sent to {address}. Follow-up due {follow_up}."
