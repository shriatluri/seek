"""Apollo.io API client (optional; needs APOLLO_API_KEY).

People search costs no credits and returns previews: first name, a masked last name,
title and whether Apollo holds an email. Revealing a person (people/match) costs a credit.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from . import config, http

BASE = "https://api.apollo.io/api/v1"
Ledger = Optional[Callable[[str, str, float, bool, str], None]]


class ApolloError(Exception):
    pass


class Apollo:
    def __init__(self, key: Optional[str] = None, ledger: Ledger = None):
        self.key = key if key is not None else config.apollo_key()
        self.ledger = ledger

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    def _post(self, endpoint: str, params: Dict[str, Any], cache_ttl: float = 0) -> http.Response:
        if not self.key:
            raise ApolloError("APOLLO_API_KEY is not set")
        clean = {k: v for k, v in params.items() if v not in (None, "", [])}
        return http.fetch(
            f"{BASE}/{endpoint}", method="POST", params=clean,
            headers={"x-api-key": self.key, "Cache-Control": "no-cache", "Content-Type": "application/json",
                     "Accept": "application/json"},
            cache_ttl=cache_ttl, timeout=40,
        )

    def _log(self, endpoint: str, credits: float, ok: bool, detail: str) -> None:
        if self.ledger:
            self.ledger("apollo", endpoint, credits, ok, detail)

    @staticmethod
    def _error(resp: http.Response) -> str:
        data = resp.json_or({}) or {}
        message = data.get("error") or data.get("message") or ""
        return f"HTTP {resp.status}" + (f": {str(message)[:160]}" if message else "")

    def people_search(self, domain: str, titles: List[str], per_page: int = 25,
                      include_similar: bool = True) -> Dict[str, Any]:
        """Previews of people at a company holding any of the given titles. Zero credits."""
        resp = self._post("mixed_people/api_search", {
            "q_organization_domains_list[]": [domain],
            "person_titles[]": titles,
            "include_similar_titles": "true" if include_similar else "false",
            "per_page": per_page,
        }, cache_ttl=3 * 86400)
        label = f"{domain} titles={','.join(titles[:3])}"
        if not resp.ok:
            self._log("mixed_people/api_search", 0, False, f"{label}: {self._error(resp)}")
            raise ApolloError(self._error(resp))
        data = resp.json()
        people = data.get("people") or []
        if not resp.cached:
            self._log("mixed_people/api_search", 0, True, f"{label}: {len(people)} of {data.get('total_entries')}")
        return {"people": people, "total": data.get("total_entries") or len(people)}

    def people_match(self, person_id: Optional[str] = None, first_name: Optional[str] = None,
                     last_name: Optional[str] = None, domain: Optional[str] = None) -> Dict[str, Any]:
        """Reveal one person: full name, LinkedIn URL and work email when Apollo has one. One credit."""
        params: Dict[str, Any] = {"reveal_personal_emails": "false", "reveal_phone_number": "false"}
        if person_id:
            params["id"] = person_id
        else:
            params.update({"first_name": first_name, "last_name": last_name, "domain": domain})
        resp = self._post("people/match", params, cache_ttl=30 * 86400)
        label = person_id or f"{first_name} {last_name} @ {domain}"
        if not resp.ok:
            self._log("people/match", 0, False, f"{label}: {self._error(resp)}")
            raise ApolloError(self._error(resp))
        person = (resp.json() or {}).get("person") or {}
        if not resp.cached:
            self._log("people/match", 1 if person else 0, True,
                      f"{label}: {'email ' + str(person.get('email_status')) if person.get('email') else 'no email'}")
        return person


def status_from_apollo(status: Optional[str]) -> str:
    return "verified" if status == "verified" else "unknown"
