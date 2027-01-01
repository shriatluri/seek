"""Work out a company's email domain, cheapest evidence first.

Order: what the posting already says, the YC directory, links in the posting text,
a public name-to-domain suggest API, then guarded guesses. Every answer records
where it came from so a wrong domain can be traced and corrected.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from typing import Any, Dict, List, Optional, Tuple

from . import db, http
from .emails import dns
from .util import company_key, domain_of

YC_ALL_URL = "https://yc-oss.github.io/api/companies/all.json"
SUGGEST_URL = "https://autocomplete.clearbit.com/v1/companies/suggest"

# Hosts that carry a posting or a profile, never a company's own mail.
NOT_COMPANY_DOMAINS = {
    "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "linkedin.com", "ycombinator.com",
    "workatastartup.com", "twitter.com", "x.com", "github.com", "notion.site", "notion.so", "google.com",
    "youtube.com", "medium.com", "calendly.com", "typeform.com", "airtable.com", "wellfound.com", "angel.co",
    "simplify.jobs", "myworkdayjobs.com", "icims.com", "smartrecruiters.com", "bamboohr.com", "rippling.com",
    "jobvite.com", "oraclecloud.com", "brassring.com", "taleo.net", "successfactors.com", "gem.com",
    "eightfold.ai", "breezy.hr", "recruitee.com", "teamtailor.com", "dover.com", "paylocity.com", "adp.com",
    "ultipro.com", "workday.com", "applytojob.com", "jazz.co", "pinpointhq.com", "comeet.com", "crunchbase.com",
    "linktr.ee", "bit.ly", "apple.com", "substack.com", "facebook.com", "instagram.com", "forms.gle",
}
_URL = re.compile(r"https?://[^\s<>\")\]]+")
_GUESS_TLDS = ("com", "ai", "io", "co", "dev", "app", "so", "xyz", "tech")


def usable_domain(domain: str) -> bool:
    return bool(domain) and domain not in NOT_COMPANY_DOMAINS and domain not in dns.WEBMAIL


_yc_index: Optional[Dict[str, Dict[str, Any]]] = None


_yc_lock = threading.Lock()


def _load_yc() -> Dict[str, Dict[str, Any]]:
    try:
        resp = http.fetch(YC_ALL_URL, cache_ttl=7 * 86400, timeout=90)
        rows = resp.json() if resp.ok else []
    except (http.NetError, ValueError):
        rows = []
    index: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        for label in [row.get("name")] + list(row.get("former_names") or []):
            key = company_key(label or "")
            if key and (key not in index or row.get("status") == "Active"):
                index[key] = row
    return index


def yc_lookup(name: str) -> Optional[Dict[str, Any]]:
    """Find a company in the full YC directory by name or former name. The directory is read once, on the
    first call; a caller on another thread waits for it."""
    global _yc_index
    with _yc_lock:
        if _yc_index is None:
            _yc_index = _load_yc()
    return _yc_index.get(company_key(name))


def _suggest(name: str) -> Optional[str]:
    try:
        resp = http.fetch(SUGGEST_URL, params={"query": name}, cache_ttl=7 * 86400, timeout=12, retries=1)
    except http.NetError:
        return None
    if not resp.ok:
        return None
    key = company_key(name)
    for row in resp.json_or([]) or []:
        domain = (row.get("domain") or "").lower()
        if not usable_domain(domain):
            continue
        if company_key(row.get("name") or "") == key or domain.split(".")[0].replace("-", "") == key:
            return domain
    return None


def _from_text(name: str, text: str) -> Optional[str]:
    """A link in the posting whose domain looks like the company's own name."""
    key = company_key(name)
    if not key or not text:
        return None
    counts: Dict[str, int] = {}
    for url in _URL.findall(text):
        domain = domain_of(url)
        if usable_domain(domain):
            counts[domain] = counts.get(domain, 0) + 1
    best = None
    for domain, count in sorted(counts.items(), key=lambda item: -item[1]):
        label = domain.split(".")[0].replace("-", "")
        if label == key or (len(key) >= 4 and (key in label or label in key) and len(label) >= 4):
            best = domain
            break
    return best


def _guess(name: str) -> Optional[str]:
    """Try <name>.<tld> for common startup TLDs. Accept only a domain that takes mail and names the company."""
    key = company_key(name)
    if len(key) < 3:
        return None
    for tld in _GUESS_TLDS:
        domain = f"{key}.{tld}"
        if not dns.mx_hosts(domain):
            continue
        try:
            resp = http.fetch(f"https://{domain}", cache_ttl=7 * 86400, timeout=10, retries=0)
        except http.NetError:
            continue
        if not resp.ok:
            continue
        title = re.search(r"(?is)<title[^>]*>(.*?)</title>", resp.text)
        head = (title.group(1) if title else "") + resp.text[:3000]
        if key in company_key(head):
            return domain
    return None


def resolve_domain(conn: sqlite3.Connection, company: Dict[str, Any], description: str = "",
                   allow_guess: bool = True) -> Tuple[Optional[str], str]:
    """Return (domain, source) for a company row, saving a new finding to the database."""
    if company.get("domain"):
        return company["domain"], company.get("domain_source") or "stored"
    name = company["name"]
    found: Optional[str] = None
    source = ""
    website = company.get("website")
    if website and usable_domain(domain_of(website)):
        found, source = domain_of(website), "posting"
    if not found:
        row = yc_lookup(name)
        if row and usable_domain(domain_of(row.get("website") or "")):
            found, source = domain_of(row["website"]), "yc_directory"
            db.upsert_company(
                conn, name, website=row.get("website"), yc_slug=row.get("slug"), yc_batch=row.get("batch"),
                team_size=row.get("team_size") if isinstance(row.get("team_size"), int) else None,
                one_liner=row.get("one_liner"), tags=row.get("tags") or [],
            )
    if not found:
        found = _from_text(name, description)
        source = "posting_text" if found else ""
    if not found:
        found = _suggest(name)
        source = "name_suggest" if found else ""
    if not found and allow_guess:
        found = _guess(name)
        source = "guess" if found else ""
    if found:
        db.upsert_company(conn, name, domain=found, domain_source=source)
        conn.commit()
        return found, source
    return None, "unresolved"


def set_domain(conn: sqlite3.Connection, company: Dict[str, Any], domain: str) -> None:
    """Operator override: record a domain as given, replacing whatever was inferred."""
    domain = domain_of(domain) or domain.strip().lower()
    conn.execute(
        "UPDATE companies SET domain = ?, domain_source = 'manual', email_pattern = NULL, pattern_source = NULL, "
        "accept_all = NULL, mx_provider = NULL WHERE id = ?",
        (domain, company["id"]),
    )
    conn.commit()


def refresh_mail_facts(conn: sqlite3.Connection, company: Dict[str, Any]) -> List[Tuple[int, str]]:
    """Look up MX records for the company's domain and remember which mail platform it uses."""
    hosts = dns.mx_hosts(company.get("domain") or "")
    provider = dns.mx_provider(hosts)
    if provider and provider != company.get("mx_provider"):
        conn.execute("UPDATE companies SET mx_provider = ? WHERE id = ?", (provider, company["id"]))
        conn.commit()
    return hosts
