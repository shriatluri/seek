"""Job sources. Each adapter returns postings as plain dicts in one shared shape:

    uid            'source:external-id', unique across runs
    source         adapter name
    company_name   display name
    company        optional hints: website, domain, yc_slug, yc_batch, team_size, one_liner, linkedin_url, tags
    title, url, apply_url, location, remote, employment_type, level_hint, salary, equity
    description    plain text, may be empty until hydrated
    posted_at      ISO-8601 UTC or None
    contacts       people named on the posting: full_name, title, role, email, email_status, linkedin_url, twitter_url, source
    extra          adapter-specific leftovers
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional


def make_job(uid: str, source: str, company_name: str, title: str, **fields: Any) -> Dict[str, Any]:
    job: Dict[str, Any] = {
        "uid": uid,
        "source": source,
        "company_name": (company_name or "").strip(),
        "company": {},
        "title": " ".join((title or "").split()),
        "url": None,
        "apply_url": None,
        "location": None,
        "remote": None,
        "employment_type": None,
        "level_hint": None,
        "salary": None,
        "equity": None,
        "description": "",
        "posted_at": None,
        "contacts": [],
        "extra": {},
    }
    job.update(fields)
    return job


def contact(full_name: str, role: str = "team", source: str = "", **fields: Any) -> Dict[str, Any]:
    person: Dict[str, Any] = {"full_name": full_name, "role": role, "source": source}
    person.update({k: v for k, v in fields.items() if v})
    return person


def looks_remote(*values: Optional[str]) -> bool:
    return any("remote" in (v or "").lower() for v in values)


SourceResult = List[Dict[str, Any]]
