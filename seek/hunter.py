"""Hunter.io API v2 client (optional; needs HUNTER_API_KEY).

Used for three things: listing the people Hunter knows at a domain, finding one person's
address, and verifying an address. The key travels in a header, never in the URL.
Credit figures recorded in the ledger are estimates from Hunter's published pricing.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, Optional

from . import config, http

BASE = "https://api.hunter.io/v2"
Ledger = Optional[Callable[[str, str, float, bool, str], None]]


class HunterError(Exception):
    pass


class Hunter:
    def __init__(self, key: Optional[str] = None, ledger: Ledger = None):
        self.key = key if key is not None else config.hunter_key()
        self.ledger = ledger

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    def _call(self, endpoint: str, params: Dict[str, Any], cache_ttl: float = 0) -> http.Response:
        if not self.key:
            raise HunterError("HUNTER_API_KEY is not set")
        clean = {k: v for k, v in params.items() if v not in (None, "")}
        return http.fetch(f"{BASE}/{endpoint}", params=clean, headers={"X-API-KEY": self.key},
                          cache_ttl=cache_ttl, timeout=40)

    def _log(self, endpoint: str, credits: float, ok: bool, detail: str) -> None:
        if self.ledger:
            self.ledger("hunter", endpoint, credits, ok, detail)

    @staticmethod
    def _error(resp: http.Response) -> str:
        data = resp.json_or({}) or {}
        errors = data.get("errors") or []
        if errors and isinstance(errors, list):
            return f"HTTP {resp.status}: {errors[0].get('details') or errors[0].get('id')}"
        return f"HTTP {resp.status}"

    def account(self) -> Dict[str, Any]:
        """Plan and remaining credits. Free to call."""
        resp = self._call("account", {})
        if not resp.ok:
            raise HunterError(self._error(resp))
        return resp.json().get("data", {})

    def domain_search(self, domain: Optional[str] = None, company: Optional[str] = None,
                      department: Optional[str] = None, seniority: Optional[str] = None,
                      limit: int = 10) -> Dict[str, Any]:
        """People and addresses Hunter has for a domain. Returns the raw 'data' object plus 'total'.

        Free plans cap limit + offset at 10. Cached for a week so a repeat costs nothing.
        """
        resp = self._call("domain-search", {
            "domain": domain, "company": company if not domain else None, "department": department,
            "seniority": seniority, "limit": limit, "type": "personal",
        }, cache_ttl=7 * 86400)
        label = f"{domain or company} dept={department or '-'} seniority={seniority or '-'}"
        if not resp.ok:
            self._log("domain-search", 0, False, f"{label}: {self._error(resp)}")
            raise HunterError(self._error(resp))
        body = resp.json()
        data = body.get("data") or {}
        data["total"] = (body.get("meta") or {}).get("results", 0)
        found = len(data.get("emails") or [])
        if not resp.cached:
            self._log("domain-search", 1 if found else 0, True, f"{label}: {found} people")
        return data

    def email_finder(self, domain: str, first_name: str, last_name: str) -> Dict[str, Any]:
        """Best address for one named person at a domain. Charged only when an address is returned."""
        resp = self._call("email-finder", {"domain": domain, "first_name": first_name, "last_name": last_name},
                          cache_ttl=30 * 86400)
        label = f"{first_name} {last_name} @ {domain}"
        if not resp.ok:
            self._log("email-finder", 0, False, f"{label}: {self._error(resp)}")
            raise HunterError(self._error(resp))
        data = resp.json().get("data") or {}
        if not resp.cached:
            self._log("email-finder", 1 if data.get("email") else 0, True,
                      f"{label}: {'found' if data.get('email') else 'nothing'}")
        return data

    def email_verifier(self, email: str) -> Dict[str, Any]:
        """Deliverability verdict for one address. Polls while Hunter answers 202 (still working)."""
        for attempt in range(4):
            resp = self._call("email-verifier", {"email": email}, cache_ttl=14 * 86400 if attempt == 0 else 0)
            if resp.status == 202:
                time.sleep(5)
                continue
            if resp.status == 222:
                self._log("email-verifier", 0, False, f"{email}: mail server gave an unexpected reply")
                return {"email": email, "status": "unknown"}
            if not resp.ok:
                self._log("email-verifier", 0, False, f"{email}: {self._error(resp)}")
                raise HunterError(self._error(resp))
            data = resp.json().get("data") or {}
            if not resp.cached:
                self._log("email-verifier", 0.5, True, f"{email}: {data.get('status')}")
            return data
        return {"email": email, "status": "unknown"}


def status_from_hunter(status: Optional[str]) -> str:
    """Translate Hunter's verdict to this tool's vocabulary."""
    return {"valid": "verified", "accept_all": "accept_all", "invalid": "invalid"}.get(status or "", "unknown")
