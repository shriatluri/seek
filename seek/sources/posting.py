"""Read one job posting from the URL someone pasted.

Known boards go through their JSON APIs. LinkedIn postings are read from the public
logged-out page for that single posting. Anything else falls back to the schema.org
JobPosting block most careers pages embed.
"""
from __future__ import annotations

import html
import json
import re
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlsplit

from .. import http
from ..util import domain_of, parse_date, strip_html
from . import ats, hn, looks_remote, make_job, yc


class UnreadablePosting(Exception):
    """The URL did not yield a posting. The message says what to try instead."""


def from_url(url: str) -> Dict[str, Any]:
    url = url.strip()
    if "//" not in url:
        url = "https://" + url
    parts = urlsplit(url)
    host = parts.netloc.lower()
    path = [p for p in parts.path.split("/") if p]
    query = parse_qs(parts.query)
    try:
        if host.endswith("greenhouse.io"):
            return _greenhouse(path, query)
        if host == "jobs.lever.co" or host.endswith(".lever.co"):
            if len(path) >= 2:
                return ats.lever_get(path[0], path[1])
        if host == "jobs.ashbyhq.com" and len(path) >= 2:
            return ats.ashby_get(path[0], path[1])
        if host == "apply.workable.com":
            return _workable(path)
        if host.endswith("ycombinator.com") and host != "news.ycombinator.com" and "jobs" in path:
            job = yc.job_from_url(url)
            if job:
                return job
        if host == "news.ycombinator.com" and query.get("id"):
            job = hn.job_from_item(query["id"][0])
            if job:
                return job
        if host.endswith("workatastartup.com") and path[:1] == ["jobs"]:
            raise UnreadablePosting(
                "workatastartup.com needs a login. Open the same role on "
                "ycombinator.com/companies/<company>/jobs and paste that link."
            )
        if host.endswith("linkedin.com"):
            return _linkedin(url, path, query)
    except ats.BoardNotFound as err:
        raise UnreadablePosting(f"the board API has no such posting ({err}); it may have closed") from err
    return _generic(url)


def _greenhouse(path: List[str], query: Dict[str, List[str]]) -> Dict[str, Any]:
    # boards.greenhouse.io/<token>/jobs/<id>, job-boards.greenhouse.io/<token>/jobs/<id>,
    # or an embed link with ?for=<token>&token=<id>
    if "jobs" in path and path.index("jobs") >= 1 and len(path) > path.index("jobs") + 1:
        index = path.index("jobs")
        return ats.greenhouse_get(path[index - 1], path[index + 1])
    if query.get("for") and query.get("token"):
        return ats.greenhouse_get(query["for"][0], query["token"][0])
    raise UnreadablePosting("could not find the board name and job id in that Greenhouse link")


def _workable(path: List[str]) -> Dict[str, Any]:
    # apply.workable.com/<account>/j/<shortcode>
    if len(path) >= 3 and path[1] == "j":
        return ats.workable_get(path[0], path[2])
    raise UnreadablePosting("Workable links look like apply.workable.com/<company>/j/<code>")


_LI_ID = re.compile(r"(\d{8,})")


def _linkedin(url: str, path: List[str], query: Dict[str, List[str]]) -> Dict[str, Any]:
    job_id = None
    if query.get("currentJobId"):
        job_id = query["currentJobId"][0]
    else:
        match = _LI_ID.search("/".join(path))
        job_id = match.group(1) if match else None
    if not job_id:
        raise UnreadablePosting("no job id in that LinkedIn link; use a linkedin.com/jobs/view/<id> URL")
    resp = http.fetch(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}",
                      headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                                             "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"},
                      cache_ttl=6 * 3600, retries=1)
    if not resp.ok:
        raise UnreadablePosting(
            f"LinkedIn returned HTTP {resp.status} for that posting. Add it by hand: "
            "seek add --company <name> --title <role> --url <link>"
        )
    return parse_linkedin(resp.text, job_id)


def _first(pattern: str, text: str) -> Optional[str]:
    match = re.search(pattern, text, re.S)
    if not match:
        return None
    return strip_html(match.group(1)) or None


def parse_linkedin(page: str, job_id: str) -> Dict[str, Any]:
    title = _first(r'class="[^"]*top-card-layout__title[^"]*"[^>]*>(.*?)</h[1-3]>', page)
    company = _first(r'class="[^"]*topcard__org-name-link[^"]*"[^>]*>(.*?)</a>', page) or \
        _first(r'class="[^"]*topcard__flavor"[^>]*>(.*?)</span>', page)
    if not title or not company:
        raise UnreadablePosting("the LinkedIn page did not contain a readable posting; it may have closed")
    company = company.split(" | ")[0].strip()
    link = re.search(r'<a[^>]*topcard__org-name-link[^>]*>', page)
    company_url = None
    if link:
        href = re.search(r'href="([^"?]+)', link.group(0))
        company_url = html.unescape(href.group(1)) if href else None
    location = _first(r'class="[^"]*topcard__flavor topcard__flavor--bullet[^"]*"[^>]*>(.*?)</span>', page)
    posted = _first(r'class="[^"]*posted-time-ago__text[^"]*"[^>]*>(.*?)</span>', page)
    applicants = _first(r'class="[^"]*num-applicants__caption[^"]*"[^>]*>(.*?)</(?:span|figcaption)>', page)
    description = _first(r'class="[^"]*show-more-less-html__markup[^"]*"[^>]*>(.*?)</div>', page) or ""
    criteria = {}
    for item in re.findall(r'<li class="description__job-criteria-item">(.*?)</li>', page, re.S):
        label = _first(r"<h3[^>]*>(.*?)</h3>", item)
        value = _first(r"<span[^>]*>(.*?)</span>", item)
        if label and value:
            criteria[label.lower()] = value
    seniority = criteria.get("seniority level")
    return make_job(
        f"linkedin:{job_id}", "linkedin", company, title,
        company={"linkedin_url": company_url} if company_url else {},
        url=f"https://www.linkedin.com/jobs/view/{job_id}", apply_url=f"https://www.linkedin.com/jobs/view/{job_id}",
        location=location, remote=looks_remote(location, title),
        employment_type=criteria.get("employment type"),
        level_hint=None if not seniority or seniority == "Not Applicable" else seniority,
        description=description, posted_at=parse_date(posted),
        extra={"applicants": applicants, "posted_relative": posted, "industries": criteria.get("industries")},
    )


_JSON_LD = re.compile(r'(?is)<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>')


def _find_job_posting(node: Any) -> Optional[Dict[str, Any]]:
    if isinstance(node, list):
        for item in node:
            found = _find_job_posting(item)
            if found:
                return found
    elif isinstance(node, dict):
        kind = node.get("@type")
        if kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind):
            return node
        if "@graph" in node:
            return _find_job_posting(node["@graph"])
    return None


def parse_json_ld(page: str, url: str) -> Optional[Dict[str, Any]]:
    """Build a posting from a schema.org JobPosting block, if the page has one."""
    for block in _JSON_LD.findall(page):
        try:
            data = json.loads(html.unescape(block.strip()))
        except ValueError:
            try:
                data = json.loads(block.strip())
            except ValueError:
                continue
        posting = _find_job_posting(data)
        if not posting:
            continue
        org = posting.get("hiringOrganization") or {}
        if isinstance(org, str):
            org = {"name": org}
        location = _json_ld_location(posting.get("jobLocation"))
        salary = _json_ld_salary(posting.get("baseSalary"))
        remote = posting.get("jobLocationType") == "TELECOMMUTE" or looks_remote(location)
        website = org.get("sameAs") or org.get("url")
        if isinstance(website, list):
            website = website[0] if website else None
        hints = {}
        if website and domain_of(website) != domain_of(url):
            hints["website"] = website
        employment = posting.get("employmentType")
        if isinstance(employment, list):
            employment = ", ".join(str(e) for e in employment)
        name = org.get("name") or ""
        title = posting.get("title") or posting.get("name") or ""
        if not name or not title:
            continue
        return make_job(
            "web:" + re.sub(r"[^a-z0-9]+", "-", url.lower().split("//", 1)[-1])[:120], "web", name, title,
            company=hints, url=url, apply_url=url, location=location, remote=remote,
            employment_type=employment, salary=salary,
            description=strip_html(posting.get("description")),
            posted_at=parse_date(posting.get("datePosted")),
        )
    return None


def _json_ld_location(value: Any) -> Optional[str]:
    if not value:
        return None
    places = value if isinstance(value, list) else [value]
    names = []
    for place in places[:3]:
        if isinstance(place, str):
            names.append(place)
            continue
        address = place.get("address") if isinstance(place, dict) else None
        if isinstance(address, dict):
            bits = [address.get("addressLocality"), address.get("addressRegion"), address.get("addressCountry")]
            bits = [b.get("name") if isinstance(b, dict) else b for b in bits]
            text = ", ".join(str(b) for b in bits if b)
            if text:
                names.append(text)
        elif isinstance(address, str):
            names.append(address)
    return "; ".join(names) or None


def _json_ld_salary(value: Any) -> Optional[str]:
    if not isinstance(value, dict):
        return None
    amount = value.get("value")
    currency = value.get("currency") or ""
    if isinstance(amount, dict):
        low, high, unit = amount.get("minValue"), amount.get("maxValue"), (amount.get("unitText") or "").lower()
        if low and high:
            return f"{currency} {low:,} to {high:,} per {unit or 'year'}".strip()
        if amount.get("value"):
            return f"{currency} {amount['value']:,} per {unit or 'year'}".strip()
    return None


def _generic(url: str) -> Dict[str, Any]:
    resp = http.fetch(url, cache_ttl=3 * 3600, retries=1)
    if not resp.ok:
        raise UnreadablePosting(
            f"{domain_of(url) or url} returned HTTP {resp.status}. Add it by hand: "
            "seek add --company <name> --title <role> --url <link>"
        )
    job = parse_json_ld(resp.text, url)
    if job:
        return job
    raise UnreadablePosting(
        "that page has no machine-readable posting. Add it by hand: "
        "seek add --company <name> --title <role> --url <link>"
    )
