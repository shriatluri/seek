"""MX lookups over DNS-over-HTTPS, so no resolver library is needed."""
from __future__ import annotations

from typing import List, Optional, Tuple

from .. import http

_RESOLVERS = (
    ("https://dns.google/resolve", {}),
    ("https://cloudflare-dns.com/dns-query", {"Accept": "application/dns-json"}),
)

WEBMAIL = {
    "gmail.com", "googlemail.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com", "icloud.com", "me.com",
    "aol.com", "proton.me", "protonmail.com", "hey.com", "fastmail.com", "msn.com", "pm.me", "gmx.com",
}


def mx_hosts(domain: str) -> List[Tuple[int, str]]:
    """MX records as (preference, host), best first. Empty when the domain cannot receive mail."""
    domain = domain.strip().lower().rstrip(".")
    if not domain or "." not in domain:
        return []
    for url, headers in _RESOLVERS:
        try:
            resp = http.fetch(url, params={"name": domain, "type": "MX"}, headers=headers, cache_ttl=24 * 3600,
                              timeout=10, retries=1)
        except http.NetError:
            continue
        data = resp.json_or({}) if resp.ok else {}
        if not isinstance(data, dict) or "Status" not in data:
            continue
        records = []
        for answer in data.get("Answer") or []:
            if answer.get("type") != 15:
                continue
            parts = str(answer.get("data", "")).split()
            if len(parts) == 2 and parts[0].isdigit():
                host = parts[1].rstrip(".")
                if host and host != ".":
                    records.append((int(parts[0]), host))
        return sorted(records)
    return []


def mx_provider(hosts: List[Tuple[int, str]]) -> Optional[str]:
    """Which mail platform a domain is on. Useful for judging how far an SMTP check can be trusted."""
    if not hosts:
        return None
    joined = " ".join(host.lower() for _, host in hosts)
    if "google.com" in joined or "googlemail.com" in joined:
        return "google"
    if "outlook.com" in joined or "protection.outlook" in joined:
        return "microsoft"
    for marker, name in (("pphosted", "proofpoint"), ("mimecast", "mimecast"), ("zoho", "zoho"),
                         ("barracuda", "barracuda"), ("messagingengine", "fastmail"), ("mailgun", "mailgun"),
                         ("amazonaws", "amazon"), ("icloud", "icloud"), ("protonmail", "proton")):
        if marker in joined:
            return name
    return "other"
