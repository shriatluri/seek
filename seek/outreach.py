"""First-touch drafts. Nothing here sends mail: a draft is text for the operator to read, edit and send.

The template is deliberately plain. It gives an agent or a person a correct starting
point built from the posting and the profile; rewriting it in the posting's own words
is the step that makes it land.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .util import age_label, days_since


def pick_proof(profile: Dict[str, Any], job: Dict[str, Any]) -> str:
    """Choose the proof line whose tags overlap most with the posting."""
    proofs = (profile.get("pitch") or {}).get("proof") or []
    if not proofs:
        return ""
    text = " ".join([job.get("title") or "", job.get("description") or "", job.get("one_liner") or ""]).lower()
    best, best_hits = proofs[0], -1
    for proof in proofs:
        if isinstance(proof, str):
            proof = {"text": proof, "tags": []}
        hits = sum(1 for tag in proof.get("tags") or []
                   if re.search(r"(?<![a-z0-9])" + re.escape(tag.lower()) + r"(?![a-z0-9])", text))
        if hits > best_hits:
            best, best_hits = proof, hits
    return best["text"] if isinstance(best, dict) else str(best)


def _sentence(text: str) -> str:
    text = " ".join((text or "").split())
    if text and text[-1] not in ".!?":
        text += "."
    return text


def draft(profile: Dict[str, Any], job: Dict[str, Any], person: Dict[str, Any]) -> Dict[str, str]:
    """Build {'subject', 'body', 'warning'} for one person and one posting."""
    pitch = profile.get("pitch") or {}
    title = job.get("title") or "the open role"
    company = job.get("company") or ""
    first = (person.get("first_name") or "").strip()
    role = person.get("role") or "team"
    age_days = days_since(job.get("posted_at"))
    when = f" (posted {age_label(job.get('posted_at'))})" if age_days is not None and age_days <= 7 else ""

    if role == "generic" or not first:
        greeting = f"Hi {company} team,"
    else:
        greeting = f"Hi {first},"
    if role == "founder":
        opener = (f"I saw {company} is hiring for the {title} role{when}, and since you are building the team "
                  "I wanted to reach you directly.")
    else:
        opener = (f"I saw the {title} role at {company}{when} and wanted to reach you directly "
                  "rather than only apply through the queue.")

    lines: List[str] = [opener]
    if pitch.get("intro"):
        lines.append(_sentence(pitch["intro"]))
    proof = pick_proof(profile, job)
    lines.append(_sentence(proof) if proof else "[One sentence on what you did that matches this role's must-haves.]")
    paragraphs = [" ".join(lines)]
    if pitch.get("link"):
        paragraphs.append(f"Work and write-ups: {pitch['link']}")
    paragraphs.append(_sentence(pitch.get("ask") or "Is the role still open, and would a 15-minute call make sense?"))

    name = profile.get("name") or ""
    body = greeting + "\n\n" + "\n\n".join(paragraphs) + ("\n\n" + name if name else "")
    tagline = pitch.get("tagline") or ""
    subject = f"{title} at {company}" + (f": {tagline}" if tagline else "")

    warning = ""
    status = person.get("email_status")
    if not person.get("email"):
        warning = "No address found. Send through LinkedIn or the application form instead."
    elif status == "accept_all":
        warning = "This domain accepts all mail, so the address is a pattern match and only a send confirms it."
    elif status in ("guess", "unknown"):
        warning = "Unconfirmed address. Expect a possible bounce, or confirm it another way first."
    return {"subject": subject, "body": body, "warning": warning}


def save_draft(conn, job_id: int, person_id: int, subject: str, body: str) -> Optional[int]:
    """Store a draft unless a message to this person about this job has already gone out."""
    from . import db
    from .util import now_iso

    existing = db.one(conn, "SELECT id, status FROM outreach WHERE job_id = ? AND person_id = ? AND channel = 'email'",
                      (job_id, person_id))
    stamp = now_iso()
    if existing is None:
        cur = conn.execute(
            "INSERT INTO outreach (job_id, person_id, channel, status, subject, body, created_at, updated_at) "
            "VALUES (?, ?, 'email', 'drafted', ?, ?, ?, ?)", (job_id, person_id, subject, body, stamp, stamp))
        return int(cur.lastrowid)
    if existing["status"] != "drafted":
        return None
    conn.execute("UPDATE outreach SET subject = ?, body = ?, updated_at = ? WHERE id = ?",
                 (subject, body, stamp, existing["id"]))
    return int(existing["id"])
