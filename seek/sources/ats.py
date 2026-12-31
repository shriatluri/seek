"""Public job-board APIs of the four applicant tracking systems most startups use.

All four publish postings as JSON without a key: Greenhouse, Lever, Ashby and Workable.
A board is addressed by (ats, token), where token is the company's slug on that system.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from urllib.parse import quote

from .. import http
from ..util import parse_date, strip_html
from . import looks_remote, make_job

ATS_NAMES = ("greenhouse", "lever", "ashby", "workable")
LIST_TTL = 3 * 3600


class BoardNotFound(Exception):
    pass


def _q(part: Any) -> str:
    """A board token or job id as one URL path segment (some Ashby boards have spaces in their names)."""
    return quote(str(part), safe="")


def _get_json(url: str, ttl: float = LIST_TTL, params: Optional[Dict[str, Any]] = None) -> Any:
    resp = http.fetch(url, params=params, cache_ttl=ttl, timeout=40)
    if resp.status == 404:
        raise BoardNotFound(url)
    if not resp.ok:
        raise http.NetError(f"{url} returned HTTP {resp.status}")
    return resp.json()


# --- Greenhouse --------------------------------------------------------------

def greenhouse_list(token: str, company_name: Optional[str] = None) -> List[Dict[str, Any]]:
    data = _get_json(f"https://boards-api.greenhouse.io/v1/boards/{_q(token)}/jobs")
    return [_greenhouse_job(token, row, company_name) for row in data.get("jobs", [])]


def greenhouse_get(token: str, job_id: str, company_name: Optional[str] = None) -> Dict[str, Any]:
    row = _get_json(f"https://boards-api.greenhouse.io/v1/boards/{_q(token)}/jobs/{_q(job_id)}", ttl=24 * 3600)
    return _greenhouse_job(token, row, company_name)


def _greenhouse_job(token: str, row: Dict[str, Any], company_name: Optional[str]) -> Dict[str, Any]:
    location = (row.get("location") or {}).get("name")
    return make_job(
        f"greenhouse:{token}:{row['id']}", "greenhouse",
        company_name or row.get("company_name") or token, row.get("title") or "",
        url=row.get("absolute_url"), apply_url=row.get("absolute_url"),
        location=location, remote=looks_remote(location),
        description=strip_html(row.get("content")),
        posted_at=parse_date(row.get("first_published") or row.get("updated_at")),
        extra={"ats": "greenhouse", "token": token, "id": str(row["id"]),
               "departments": [d.get("name") for d in row.get("departments") or []]},
    )


# --- Lever -------------------------------------------------------------------

def lever_list(token: str, company_name: Optional[str] = None) -> List[Dict[str, Any]]:
    data = _get_json(f"https://api.lever.co/v0/postings/{_q(token)}", params={"mode": "json"})
    if not isinstance(data, list):
        raise BoardNotFound(token)
    return [_lever_job(token, row, company_name) for row in data]


def lever_get(token: str, job_id: str, company_name: Optional[str] = None) -> Dict[str, Any]:
    row = _get_json(f"https://api.lever.co/v0/postings/{_q(token)}/{_q(job_id)}", ttl=24 * 3600)
    return _lever_job(token, row, company_name)


def _lever_job(token: str, row: Dict[str, Any], company_name: Optional[str]) -> Dict[str, Any]:
    cats = row.get("categories") or {}
    parts = [row.get("descriptionPlain") or strip_html(row.get("description"))]
    for block in row.get("lists") or []:
        parts.append((block.get("text") or "") + "\n" + strip_html(block.get("content")))
    parts.append(row.get("additionalPlain") or "")
    salary = row.get("salaryRange") or {}
    salary_text = None
    if salary.get("min") and salary.get("max"):
        salary_text = f"{salary.get('currency', '')} {salary['min']:,} to {salary['max']:,}".strip()
    workplace = row.get("workplaceType")
    return make_job(
        f"lever:{token}:{row['id']}", "lever", company_name or token, row.get("text") or "",
        url=row.get("hostedUrl"), apply_url=row.get("applyUrl"),
        location=cats.get("location"), remote=(workplace == "remote") or looks_remote(cats.get("location")),
        employment_type=cats.get("commitment"), salary=salary_text,
        description="\n\n".join(p.strip() for p in parts if p and p.strip()),
        posted_at=parse_date(row.get("createdAt")),
        extra={"ats": "lever", "token": token, "id": row["id"], "team": cats.get("team")},
    )


# --- Ashby -------------------------------------------------------------------

def ashby_list(token: str, company_name: Optional[str] = None) -> List[Dict[str, Any]]:
    data = _get_json(f"https://api.ashbyhq.com/posting-api/job-board/{_q(token)}", params={"includeCompensation": "true"})
    return [_ashby_job(token, row, company_name) for row in data.get("jobs", []) if row.get("isListed", True)]


def ashby_get(token: str, job_id: str, company_name: Optional[str] = None) -> Dict[str, Any]:
    for job in ashby_list(token, company_name):
        if job["extra"]["id"] == job_id:
            return job
    raise BoardNotFound(f"ashby {token}/{job_id}")


def _ashby_job(token: str, row: Dict[str, Any], company_name: Optional[str]) -> Dict[str, Any]:
    comp = row.get("compensation") or {}
    return make_job(
        f"ashby:{token}:{row['id']}", "ashby", company_name or token, row.get("title") or "",
        url=row.get("jobUrl"), apply_url=row.get("applyUrl"),
        location=row.get("location"), remote=bool(row.get("isRemote")) or looks_remote(row.get("location")),
        employment_type=row.get("employmentType"),
        salary=comp.get("scrapeableCompensationSalarySummary") or comp.get("compensationTierSummary"),
        description=row.get("descriptionPlain") or strip_html(row.get("descriptionHtml")),
        posted_at=parse_date(row.get("publishedAt")),
        extra={"ats": "ashby", "token": token, "id": row["id"], "team": row.get("team"),
               "department": row.get("department")},
    )


# --- Workable ----------------------------------------------------------------

def workable_list(token: str, company_name: Optional[str] = None) -> List[Dict[str, Any]]:
    data = _get_json(f"https://apply.workable.com/api/v1/widget/accounts/{_q(token)}", params={"details": "true"})
    name = company_name or data.get("name") or token
    return [_workable_job(token, row, name) for row in data.get("jobs", [])]


def workable_get(token: str, job_id: str, company_name: Optional[str] = None) -> Dict[str, Any]:
    for job in workable_list(token, company_name):
        if job["extra"]["id"].lower() == job_id.lower():
            return job
    raise BoardNotFound(f"workable {token}/{job_id}")


def _workable_job(token: str, row: Dict[str, Any], company_name: str) -> Dict[str, Any]:
    location = ", ".join(p for p in (row.get("city"), row.get("state"), row.get("country")) if p)
    return make_job(
        f"workable:{token}:{row['shortcode']}", "workable", company_name, row.get("title") or "",
        url=row.get("url"), apply_url=row.get("application_url"),
        location=location or None, remote=bool(row.get("telecommuting")),
        employment_type=row.get("employment_type"),
        description=strip_html(row.get("description")),
        posted_at=parse_date(row.get("published_on") or row.get("created_at")),
        extra={"ats": "workable", "token": token, "id": row["shortcode"], "department": row.get("department")},
    )


# --- dispatch ----------------------------------------------------------------

_LIST = {"greenhouse": greenhouse_list, "lever": lever_list, "ashby": ashby_list, "workable": workable_list}
_GET = {"greenhouse": greenhouse_get, "lever": lever_get, "ashby": ashby_get, "workable": workable_get}


def list_jobs(ats: str, token: str, company_name: Optional[str] = None) -> List[Dict[str, Any]]:
    if ats not in _LIST:
        raise ValueError(f"unknown ATS '{ats}', expected one of {', '.join(ATS_NAMES)}")
    return _LIST[ats](token, company_name)


def get_job(ats: str, token: str, job_id: str, company_name: Optional[str] = None) -> Dict[str, Any]:
    if ats not in _GET:
        raise ValueError(f"unknown ATS '{ats}'")
    return _GET[ats](token, job_id, company_name)


def hydrate(job: Dict[str, Any]) -> Dict[str, Any]:
    """Fill in the description when the list call did not carry one (Greenhouse)."""
    extra = job.get("extra") or {}
    if job.get("description") or extra.get("ats") != "greenhouse":
        return job
    try:
        full = greenhouse_get(extra["token"], extra["id"], job.get("company_name"))
    except (BoardNotFound, http.NetError):
        return job
    job["description"] = full["description"]
    return job


def detect(name_or_token: str) -> List[Dict[str, Any]]:
    """Probe each ATS for a board whose token matches a company name. Returns the boards that exist."""
    base = "".join(ch for ch in name_or_token.lower() if ch.isalnum() or ch == "-")
    candidates = []
    for token in (base, base.replace("-", ""), base + "hq", base + "-ai", base + "ai", base + "labs"):
        if token and token not in candidates:
            candidates.append(token)
    found: List[Dict[str, Any]] = []
    for ats in ATS_NAMES:
        for token in candidates:
            try:
                jobs = list_jobs(ats, token)
            except (BoardNotFound, http.NetError, ValueError, KeyError):
                continue
            if jobs:
                found.append({"ats": ats, "token": token, "jobs": len(jobs), "company_name": jobs[0]["company_name"]})
                break
    return found
