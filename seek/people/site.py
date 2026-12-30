"""Addresses a company publishes on its own website (mailto links and visible text).

A small startup's site often lists founders@ or jobs@, and sometimes a named person.
Only addresses on the company's own domain are kept.
"""
from __future__ import annotations

import html
import re
from typing import Any, Dict, List

from .. import http
from ..sources.hn import contact_from_email, extract_emails

PATHS = ("", "/careers", "/jobs", "/about", "/team", "/company", "/contact")
_MAILTO = re.compile(r'(?i)mailto:([^"\'?>\s]+)')
_SKIP_LOCALS = {"noreply", "no-reply", "donotreply", "privacy", "legal", "security", "abuse", "press", "media",
                "sales", "billing", "support", "help", "dpo", "unsubscribe", "example", "name", "you", "your"}


def published_contacts(domain: str, max_pages: int = 4) -> List[Dict[str, Any]]:
    """Fetch a few standard pages and return contacts for addresses found on the company domain."""
    found: List[str] = []
    fetched = 0
    for path in PATHS:
        if fetched >= max_pages:
            break
        try:
            resp = http.fetch(f"https://{domain}{path}", cache_ttl=3 * 86400, timeout=12, retries=0)
        except http.NetError:
            if path == "":
                break
            continue
        if not resp.ok or "html" not in resp.headers.get("content-type", "html"):
            continue
        fetched += 1
        page = html.unescape(resp.text[:600_000])
        for address in _MAILTO.findall(page):
            found.extend(extract_emails(address))
        visible = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", page)
        found.extend(extract_emails(re.sub(r"<[^>]+>", " ", visible)))
    contacts: List[Dict[str, Any]] = []
    seen = set()
    for email in found:
        local, _, host = email.partition("@")
        if email in seen or not (host == domain or host.endswith("." + domain)):
            continue
        if local in _SKIP_LOCALS or len(local) > 40:
            continue
        seen.add(email)
        contacts.append(contact_from_email(email, "company_site"))
    return contacts[:6]
