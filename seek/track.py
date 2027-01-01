"""The two writes that keep the pipeline current: a posting's status, and what happened to a message.

The command line and the local page both go through here, so they cannot disagree about what
"sent" or "bounced" does. Nothing in this module sends anything; it records what happened.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from . import db
from .util import now_iso

CHANNELS = ("email", "linkedin", "x", "other")
OUTCOMES = ("sent", "replied", "bounced", "no_reply")
FOLLOW_UP_DAYS = 5


def set_status(conn: sqlite3.Connection, job: Dict[str, Any], status: str, note: Optional[str] = None) -> None:
    """Set one posting's status. A note is appended to its notes with today's date."""
    if status not in db.JOB_STATUSES:
        raise ValueError(f"'{status}' is not a status. Use one of: {', '.join(db.JOB_STATUSES)}")
    note = " ".join((note or "").split())
    if note:
        merged = ((job.get("notes") or "") + f"\n{now_iso()[:10]}: {note}").strip()
        conn.execute("UPDATE jobs SET status = ?, notes = ?, status_at = ? WHERE id = ?", (status, merged, now_iso(), job["id"]))
    else:
        conn.execute("UPDATE jobs SET status = ?, status_at = ? WHERE id = ?", (status, now_iso(), job["id"]))
    conn.commit()


def list_outreach(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Every draft and message, newest first, with the person, their address and the posting."""
    return db.rows(
        conn, "SELECT o.id, o.job_id, o.person_id, o.channel, o.status, o.subject, o.body, o.follow_up_on, "
        "o.created_at, o.updated_at, o.sent_via, p.full_name, p.title AS person_title, p.role, p.email, p.email_status, "
        "p.linkedin_url, c.name AS company, j.title AS job_title, j.url AS job_url, j.status AS job_status "
        "FROM outreach o JOIN people p ON p.id = o.person_id JOIN companies c ON c.id = p.company_id "
        "LEFT JOIN jobs j ON j.id = o.job_id ORDER BY o.updated_at DESC, o.id DESC")


def record_outreach(conn: sqlite3.Connection, job: Dict[str, Any], person: Dict[str, Any], status: str,
                    channel: str = "email", follow_up_days: int = FOLLOW_UP_DAYS,
                    sent_via: Optional[str] = None, message_id: Optional[str] = None) -> Optional[str]:
    """Record that a message was sent, or what came of it. Returns the follow-up date for 'sent'.

    'sent' moves a new or shortlisted posting to 'reached'. 'bounced' marks the address invalid.
    sent_via and message_id are set only when the page itself sent the message.
    """
    if status not in OUTCOMES:
        raise ValueError(f"'{status}' is not an outcome. Use one of: {', '.join(OUTCOMES)}")
    if channel not in CHANNELS:
        raise ValueError(f"'{channel}' is not a channel. Use one of: {', '.join(CHANNELS)}")
    stamp = now_iso()
    follow_up = None
    if status == "sent":
        follow_up = (datetime.now() + timedelta(days=follow_up_days)).strftime("%Y-%m-%d")
    row = db.one(conn, "SELECT id FROM outreach WHERE job_id = ? AND person_id = ? AND channel = ?",
                 (job["id"], person["id"], channel))
    if row is None:
        conn.execute("INSERT INTO outreach (job_id, person_id, channel, status, follow_up_on, created_at, updated_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)", (job["id"], person["id"], channel, status, follow_up, stamp, stamp))
    else:
        conn.execute("UPDATE outreach SET status = ?, follow_up_on = ?, updated_at = ? WHERE id = ?",
                     (status, follow_up, stamp, row["id"]))
    if status == "sent":
        conn.execute("UPDATE outreach SET sent_at = COALESCE(sent_at, ?), sent_via = COALESCE(?, sent_via), "
                     "message_id = COALESCE(?, message_id) "
                     "WHERE job_id = ? AND person_id = ? AND channel = ?",
                     (stamp, sent_via, message_id, job["id"], person["id"], channel))
    if status == "sent" and job["status"] in ("new", "shortlisted"):
        conn.execute("UPDATE jobs SET status = 'reached', status_at = ? WHERE id = ?", (stamp, job["id"]))
    if status == "bounced" and channel == "email":
        conn.execute("UPDATE people SET email_status = 'invalid', updated_at = ? WHERE id = ?", (stamp, person["id"]))
    conn.commit()
    return follow_up
