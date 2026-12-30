"""Y Combinator companies and their job postings.

Two public sources, no key:
  * the yc-oss directory dump, which lists every company flagged as hiring;
  * each company's public page on ycombinator.com, which embeds the company record,
    its founders and its open postings as JSON in a data-page attribute.

One company page yields the postings and the people to contact in a single request.
"""
from __future__ import annotations

import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional

from .. import http
from ..util import parse_date, strip_html
from . import contact, looks_remote, make_job

HIRING_URL = "https://yc-oss.github.io/api/companies/hiring.json"
SITE = "https://www.ycombinator.com"
_DATA_PAGE = re.compile(r'data-page="([^"]+)"')
_BATCH_YEAR = re.compile(r"(\d{4})")
_US_REGION = re.compile(r"(?i)united states|america / canada|remote")


def _data_page(url: str, ttl: float) -> Optional[Dict[str, Any]]:
    resp = http.fetch(url, cache_ttl=ttl, timeout=30)
    if not resp.ok:
        return None
    match = _DATA_PAGE.search(resp.text)
    if not match:
        return None
    try:
        return json.loads(html.unescape(match.group(1)))
    except ValueError:
        return None


def hiring_companies() -> List[Dict[str, Any]]:
    resp = http.fetch(HIRING_URL, cache_ttl=12 * 3600, timeout=60)
    if not resp.ok:
        raise http.NetError(f"YC directory returned HTTP {resp.status}")
    return resp.json()


def rank_companies(companies: List[Dict[str, Any]], profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Order hiring companies by fit: interest keywords first, then newer batches and US presence."""
    targets = profile.get("targets", {})
    interests = [w.lower() for w in targets.get("interests", [])]
    cap = int(targets.get("max_team_size") or 10**9)
    ranked = []
    for row in companies:
        if row.get("status") not in (None, "Active", "Public"):
            continue
        size = row.get("team_size")
        if isinstance(size, int) and size > cap:
            continue
        blob = " ".join(
            [row.get("one_liner") or "", row.get("long_description") or "", " ".join(row.get("tags") or []),
             " ".join(row.get("industries") or [])]
        ).lower()
        hits = sum(1 for word in interests if word in blob)
        year = _BATCH_YEAR.search(row.get("batch") or "")
        recency = (int(year.group(1)) - 2015) / 3.0 if year else 0
        us = 2 if any(_US_REGION.search(r) for r in row.get("regions") or []) else 0
        ranked.append((3 * hits + recency + us, row))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [row for _, row in ranked]


def company_page(slug: str) -> Optional[Dict[str, Any]]:
    page = _data_page(f"{SITE}/companies/{slug}", ttl=20 * 3600)
    return page.get("props") if page else None


def jobs_from_company(props: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Turn one company page into normalized postings, each carrying the company's founders as contacts."""
    company = props.get("company") or {}
    name = company.get("name") or ""
    founders = []
    for founder in company.get("founders") or []:
        if not founder.get("full_name") or founder.get("is_active") is False:
            continue
        founders.append(contact(
            founder["full_name"], role="founder", source="yc_company",
            title=founder.get("title") or "Founder",
            linkedin_url=founder.get("linkedin_url"), twitter_url=founder.get("twitter_url"),
        ))
    hints = {
        "website": company.get("website"),
        "yc_slug": company.get("slug"),
        "yc_batch": company.get("batch_name") or company.get("batch"),
        "team_size": company.get("team_size") if isinstance(company.get("team_size"), int) else None,
        "one_liner": company.get("one_liner"),
        "linkedin_url": company.get("linkedin_url"),
        "tags": company.get("tags") or [],
    }
    jobs = []
    for posting in props.get("jobPostings") or []:
        jobs.append(_job(posting, name, hints, founders))
    return jobs


def _job(posting: Dict[str, Any], company_name: str, hints: Dict[str, Any], founders: List[Dict[str, Any]]) -> Dict[str, Any]:
    contacts = []
    manager = posting.get("hiringManager") or {}
    full = " ".join(p for p in (manager.get("first_name"), manager.get("last_name")) if p)
    if full:
        contacts.append(contact(full, role="hiring_manager", source="yc_job", title="Hiring manager on the posting"))
    contacts.extend(founders)
    location = posting.get("location")
    url = posting.get("url") or ""
    return make_job(
        f"yc:{posting['id']}", "yc", posting.get("companyName") or company_name, posting.get("title") or "",
        company=dict(hints),
        url=(SITE + url) if url.startswith("/") else url,
        apply_url=(SITE + url) if url.startswith("/") else url,
        location=location, remote=looks_remote(location),
        employment_type=posting.get("type"),
        level_hint=posting.get("minExperience"),
        salary=posting.get("salaryRange"), equity=posting.get("equityRange"),
        description=strip_html(posting.get("description")),
        posted_at=parse_date(posting.get("createdAt")),
        contacts=contacts,
        extra={"role": posting.get("role"), "role_type": posting.get("roleSpecificType"),
               "visa": posting.get("visa"), "skills": posting.get("skills") or [],
               "last_active": posting.get("lastActive")},
    )


def job_from_url(url: str) -> Optional[Dict[str, Any]]:
    """Read one posting from its ycombinator.com URL, with the full description."""
    page = _data_page(url, ttl=6 * 3600)
    if not page:
        return None
    props = page.get("props") or {}
    posting = props.get("job")
    if not posting:
        return None
    company = props.get("company") or {}
    wrapped = {"company": company, "jobPostings": [posting]}
    jobs = jobs_from_company(wrapped)
    if not jobs:
        return None
    job = jobs[0]
    if posting.get("interview_process"):
        job["description"] += "\n\nInterview process:\n" + str(posting["interview_process"])
    return job


def hydrate(job: Dict[str, Any]) -> Dict[str, Any]:
    """Company pages list postings without the description; the posting's own page has it."""
    if job.get("description") or not job.get("url"):
        return job
    full = job_from_url(job["url"])
    if full:
        job["description"] = full["description"]
        known = {c["full_name"] for c in job["contacts"]}
        job["contacts"].extend(c for c in full["contacts"] if c["full_name"] not in known)
    return job


def scan(profile: Dict[str, Any], limit: int = 250, progress: Optional[Callable[[int, int], None]] = None,
         workers: int = 4) -> List[Dict[str, Any]]:
    """Fetch the best-fitting hiring companies and return every posting they list."""
    companies = rank_companies(hiring_companies(), profile)
    if limit and limit > 0:
        companies = companies[:limit]
    jobs: List[Dict[str, Any]] = []
    done = 0

    def load(row: Dict[str, Any]) -> List[Dict[str, Any]]:
        try:
            props = company_page(row["slug"])
        except http.NetError:
            return []
        return jobs_from_company(props) if props else []

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for found in pool.map(load, companies):
            jobs.extend(found)
            done += 1
            if progress and done % 25 == 0:
                progress(done, len(companies))
    return jobs
