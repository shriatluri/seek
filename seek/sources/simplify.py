"""Community-maintained new-grad and internship lists (SimplifyJobs on GitHub).

Both repositories publish their full listing data as JSON. Broad coverage of
early-career roles, including many startups, updated daily.
"""
from __future__ import annotations

from typing import Any, Dict, List

from .. import config, http
from ..util import days_since, parse_date
from . import looks_remote, make_job

NEW_GRAD_URL = "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json"
INTERN_URL = "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json"

_TECH_CATEGORIES = ("software", "ai", "ml", "data", "quant", "hardware")


def _listings(url: str) -> List[Dict[str, Any]]:
    resp = http.fetch(url, cache_ttl=6 * 3600, timeout=90)
    if not resp.ok:
        raise http.NetError(f"Simplify list returned HTTP {resp.status}")
    return resp.json()


def scan(kind: str = "new_grad", max_age_days: int = 45) -> List[Dict[str, Any]]:
    """Active, visible listings from the last max_age_days. kind is 'new_grad' or 'intern'."""
    if kind == "intern":
        url = config.get("SEEK_SIMPLIFY_INTERN_URL", INTERN_URL)
    else:
        url = config.get("SEEK_SIMPLIFY_NEW_GRAD_URL", NEW_GRAD_URL)
    jobs = []
    for row in _listings(url):
        if not row.get("active") or not row.get("is_visible", True):
            continue
        posted = parse_date(row.get("date_posted"))
        age = days_since(posted)
        if age is not None and age > max_age_days:
            continue
        category = (row.get("category") or "").lower()
        if category and not any(word in category for word in _TECH_CATEGORIES):
            continue
        locations = row.get("locations") or []
        location = "; ".join(locations[:3]) + (f" (+{len(locations) - 3} more)" if len(locations) > 3 else "")
        jobs.append(make_job(
            f"simplify:{row['id']}", "simplify", row.get("company_name") or "", row.get("title") or "",
            url=row.get("url"), apply_url=row.get("url"),
            location=location or None, remote=looks_remote(location),
            employment_type="Internship" if kind == "intern" else "Full-time",
            level_hint="internship" if kind == "intern" else "new grad",
            posted_at=posted,
            extra={"list": kind, "category": row.get("category"), "sponsorship": row.get("sponsorship"),
                   "terms": row.get("terms")},
        ))
    return jobs
