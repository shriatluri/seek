"""Hacker News 'Who is hiring?' threads, read through the public Algolia API.

These monthly threads are where founders post roles directly, often with the email
address they want candidates to use. Each top-level comment is treated as one posting.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

from .. import http
from ..emails.dns import WEBMAIL
from ..util import domain_of, parse_date, strip_html
from . import contact, make_job

API = "https://hn.algolia.com/api/v1"
_EMAIL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# 'jane [at] acme [dot] com' or 'jane (at) acme.com': the bracketed "at" is unambiguous.
_OBFUSCATED = re.compile(
    r"([A-Za-z0-9._+-]+)\s*[\[\(\{<]\s*(?:at|AT)\s*[\]\)\}>]\s*"
    r"([A-Za-z0-9-]+(?:\s*(?:[\[\(\{<]\s*(?:dot|DOT)\s*[\]\)\}>]|\.)\s*[A-Za-z0-9-]+)+)"
)
# 'jane at acme dot com': a bare "at" only counts when "dot" is spelled out too.
_SPELLED = re.compile(r"\b([A-Za-z0-9._+-]+)\s+(?:at|AT)\s+([A-Za-z0-9-]+(?:\s+(?:dot|DOT)\s+[A-Za-z0-9-]+)+)\b")
_NOT_A_POSTING = re.compile(r"(?i)seeking work|seeking freelancer|applications? closed|\bclosed\b|position filled|"
                            r"role filled|\bfilled\b|no longer hiring")
_HREF = re.compile(r'href="([^"]+)"')
_BARE_URL = re.compile(r"https?://[^\s<>\")]+")
_ROLE = re.compile(
    r"(?i)engineer|developer|swe\b|programmer|technical staff|full[\s-]?stack|backend|frontend|"
    r"founding|researcher|scientist|devops|sre\b|intern"
)
_LOCATION = re.compile(
    r"(?i)\b(remote|onsite|on-site|hybrid|san francisco|sf\b|bay area|new york|nyc|seattle|boston|austin|"
    r"london|berlin|toronto|los angeles|palo alto|mountain view|usa|us\b|europe|worldwide)\b"
)
_NOT_COMPANY_SITES = {
    "linkedin.com", "twitter.com", "x.com", "github.com", "greenhouse.io", "lever.co", "ashbyhq.com",
    "workable.com", "ycombinator.com", "notion.site", "notion.so", "google.com", "youtube.com", "medium.com",
    "calendly.com", "typeform.com", "airtable.com", "wellfound.com", "angel.co", "gem.com", "bit.ly",
    "docs.google.com", "forms.gle", "substack.com", "apple.com", "crunchbase.com", "techcrunch.com",
    "rippling.com", "bamboohr.com", "breezy.hr", "workatastartup.com", "dover.com", "jobs.lever.co",
}
GENERIC_LOCALS = {
    "jobs", "job", "careers", "career", "hiring", "recruiting", "recruiter", "talent", "hello", "hi", "team",
    "founders", "info", "contact", "work", "join", "hr", "people", "apply", "eng", "engineering", "support",
}


def latest_thread() -> Optional[Dict[str, Any]]:
    resp = http.fetch(
        f"{API}/search_by_date",
        params={"tags": "story,author_whoishiring", "query": '"Who is hiring"', "hitsPerPage": 10},
        cache_ttl=3 * 3600,
    )
    if not resp.ok:
        raise http.NetError(f"HN search returned HTTP {resp.status}")
    for hit in resp.json().get("hits", []):
        if (hit.get("title") or "").lower().startswith("ask hn: who is hiring"):
            return {"id": int(hit["objectID"]), "title": hit["title"], "created_at": hit.get("created_at")}
    return None


def thread_comments(story_id: int) -> List[Dict[str, Any]]:
    comments: List[Dict[str, Any]] = []
    page = 0
    while True:
        resp = http.fetch(
            f"{API}/search_by_date",
            params={"tags": f"comment,story_{story_id}", "hitsPerPage": 1000, "page": page},
            cache_ttl=2 * 3600, timeout=60,
        )
        if not resp.ok:
            raise http.NetError(f"HN comments returned HTTP {resp.status}")
        data = resp.json()
        comments.extend(data.get("hits", []))
        page += 1
        if page >= int(data.get("nbPages") or 1) or page > 5:
            break
    return [c for c in comments if c.get("parent_id") == story_id and c.get("comment_text")]


def extract_emails(text: str) -> List[str]:
    """Plain and lightly obfuscated addresses ('jane [at] acme [dot] com'), lowercased and de-duplicated."""
    found = [m.group(0) for m in _EMAIL.finditer(text)]
    for pattern in (_OBFUSCATED, _SPELLED):
        for match in pattern.finditer(text):
            local = match.group(1)
            domain = re.sub(r"\s*(?:[\[\(\{<]\s*dot\s*[\]\)\}>]|\s+dot\s+)\s*", ".", match.group(2), flags=re.I)
            domain = re.sub(r"\s+", "", domain)
            candidate = f"{local}@{domain}"
            if _EMAIL.fullmatch(candidate) and len(local) > 1:
                found.append(candidate)
    seen, out = set(), []
    for email in found:
        email = email.strip(".").lower()
        if email not in seen and not email.endswith((".png", ".jpg", ".gif")):
            seen.add(email)
            out.append(email)
    return out


def contact_from_email(email: str, source: str) -> Dict[str, Any]:
    """A published address becomes a contact. Shared inboxes are 'generic'; personal ones keep a first name."""
    local = email.split("@")[0]
    base = re.split(r"[._+-]", local)[0]
    if local in GENERIC_LOCALS or base in GENERIC_LOCALS:
        return contact(email, role="generic", source=source, email=email, email_status="published",
                       email_source=source, title="Shared hiring inbox", first_name="", last_name="")
    first = base.capitalize() if base.isalpha() and len(base) > 1 else ""
    return contact(email, role="team", source=source, email=email, email_status="published",
                   email_source=source, title="Contact named on the posting", first_name=first, last_name="")


def parse_comment(hit: Dict[str, Any], wanted: Iterable[str] = ()) -> Optional[Dict[str, Any]]:
    raw = hit.get("comment_text") or ""
    text = strip_html(raw)
    if len(text) < 40:
        return None
    first_line = text.split("\n", 1)[0].strip()
    segments = [s.strip() for s in re.split(r"\s*\|\s*", first_line) if s.strip()]
    if len(segments) < 2:
        segments = [s.strip() for s in re.split(r"\s+[-–—]\s+", first_line) if s.strip()]
    if _NOT_A_POSTING.search(first_line):
        return None
    company = _clean_company(segments[0] if segments else first_line)
    if not company or _ROLE.search(company):
        return None
    roles = [s for s in segments[1:] if len(s) < 140 and any(role.lower() in s.lower() for role in wanted)]
    roles += [s for s in segments[1:] if _ROLE.search(s) and len(s) < 140 and s not in roles]
    title = roles[0] if roles else "Engineering roles (see post)"
    locations = [s for s in segments[1:] if _LOCATION.search(s) and s not in roles and len(s) < 80]
    location = ", ".join(locations[:2]) or None
    head = first_line.lower()
    remote = "remote" in head and "no remote" not in head and "not remote" not in head

    urls = [u for u in _HREF.findall(raw)] + _BARE_URL.findall(text)
    website = None
    for url in urls:
        url = url.replace("&#x2F;", "/").replace("&amp;", "&")
        domain = domain_of(url)
        if domain and domain not in _NOT_COMPANY_SITES and not domain.endswith(".pdf"):
            website = "https://" + domain
            break
    emails = extract_emails(text)
    contacts = [contact_from_email(e, "hn_post") for e in emails[:3]]
    hints: Dict[str, Any] = {"website": website} if website else {}
    # An address on a company domain tells us where the company receives mail.
    work_domains = [e.split("@")[1] for e in emails if e.split("@")[1] not in WEBMAIL]
    if work_domains:
        site_domain = domain_of(website) if website else ""
        hints["domain"] = site_domain if site_domain in work_domains else work_domains[0]
        hints["domain_source"] = "posting_email"
    job = make_job(
        f"hn:{hit['objectID']}", "hn", company, title,
        company=hints,
        url=f"https://news.ycombinator.com/item?id={hit['objectID']}",
        apply_url=f"https://news.ycombinator.com/item?id={hit['objectID']}",
        location=location, remote=remote,
        description=text, posted_at=parse_date(hit.get("created_at")),
        contacts=contacts,
        extra={"hn_author": hit.get("author"), "first_line": first_line[:300], "all_roles": roles[:6]},
    )
    return job


def _clean_company(segment: str) -> str:
    value = _BARE_URL.sub("", segment)
    value = re.sub(r"\(.*?\)", "", value)
    value = re.split(r"(?i)\s+is hiring|\s+hiring\b|\s+-\s+|:", value)[0]
    value = value.strip(" -–—|.,")
    if not value or len(value) > 60 or len(value.split()) > 7:
        return ""
    return value


def scan(story_id: Optional[int] = None, wanted: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """Every parseable top-level posting in the newest 'Who is hiring?' thread (or the one given).

    `wanted` are target roles outside engineering, which a first line names in words this module does not know."""
    if story_id is None:
        thread = latest_thread()
        if not thread:
            return []
        story_id = thread["id"]
    jobs = []
    for hit in thread_comments(story_id):
        job = parse_comment(hit, wanted)
        if job:
            jobs.append(job)
    return jobs


def job_from_item(item_id: str) -> Optional[Dict[str, Any]]:
    """Read a single HN comment by id (for a pasted news.ycombinator.com/item link)."""
    resp = http.fetch(f"{API}/items/{item_id}", cache_ttl=3600)
    if not resp.ok:
        return None
    item = resp.json()
    hit = {"objectID": str(item.get("id")), "comment_text": item.get("text") or "",
           "created_at": item.get("created_at"), "author": item.get("author")}
    return parse_comment(hit)
