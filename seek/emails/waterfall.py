"""Find one person's work address, cheapest method first, and say how sure the answer is.

  1. an address already published or verified for this person
  2. name patterns checked against the domain's own mail server (free)
  3. Hunter email finder (needs a key; charged only when it finds one)
  4. Apollo people match (needs a key; one credit)
  5. the most likely pattern, labelled as a guess

Statuses: verified, published, accept_all, guess, unknown, invalid.
Only 'verified' and 'published' mean an address is known to exist.
"""
from __future__ import annotations

import sqlite3
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import apollo as apollo_api
from .. import company as company_mod
from .. import db, http
from .. import hunter as hunter_api
from . import dns, patterns, smtp

Log = Optional[Callable[[str], None]]


def _result(email: Optional[str], status: str, source: str, verification: str, note: str,
            steps: List[str]) -> Dict[str, Any]:
    return {"email": email, "status": status, "source": source, "verification": verification,
            "note": note, "steps": steps}


def _save(conn: sqlite3.Connection, person_id: int, result: Dict[str, Any]) -> Dict[str, Any]:
    db.set_person_email(conn, person_id, result["email"], result["status"], result["source"],
                        result["verification"], result["note"] or None)
    conn.commit()
    result["person_id"] = person_id
    return result


def find_email(conn: sqlite3.Connection, person: Dict[str, Any], job_id: Optional[int] = None,
               use_paid: bool = True, log: Log = None) -> Dict[str, Any]:
    """Run the waterfall for one person row and store the verdict on it."""
    from ..people.finder import _ledger, within_budget  # local import: finder imports this package

    say = log or (lambda message: None)
    steps: List[str] = []
    person_id = int(person["id"])
    if person.get("email") and person.get("email_status") in ("verified", "published"):
        steps.append(f"already have {person['email']} ({person['email_status']})")
        return {"email": person["email"], "status": person["email_status"], "source": person.get("email_source") or "",
                "verification": person.get("verification_source") or "", "note": person.get("notes") or "",
                "steps": steps, "person_id": person_id}

    company = db.get_company(conn, person["company_id"])
    domain = (company or {}).get("domain")
    if not domain:
        return _save(conn, person_id, _result(None, "unknown", "", "", "No company domain on file.", steps))
    if domain in dns.WEBMAIL:
        return _save(conn, person_id, _result(None, "unknown", "", "", "Company domain is a webmail host.", steps))

    ledger = _ledger(conn, job_id)
    apollo = apollo_api.Apollo(ledger=ledger)
    hunter = hunter_api.Hunter(ledger=ledger)
    first = person.get("first_name") or ""
    last = person.get("last_name") or ""
    fallback: Optional[Tuple[str, str, str, str, str]] = None  # email, status, source, verification, note
    matched_apollo = False

    # A masked Apollo preview has to be revealed before any pattern can be built.
    if person.get("source") == "apollo" and person.get("source_ref") and len(patterns.clean_part(last)) < 2:
        if use_paid and apollo.enabled and within_budget(conn, "apollo"):
            try:
                found = apollo.people_match(person_id=person["source_ref"])
                matched_apollo = True
            except (apollo_api.ApolloError, http.NetError) as err:
                found = {}
                steps.append(f"Apollo match failed: {err}")
            if found:
                full = found.get("name") or " ".join(p for p in (found.get("first_name"), found.get("last_name")) if p)
                if full:
                    person_id = db.rename_person(conn, person_id, full)
                    first, last = found.get("first_name") or first, found.get("last_name") or last
                if found.get("linkedin_url"):
                    conn.execute("UPDATE people SET linkedin_url = COALESCE(linkedin_url, ?) WHERE id = ?",
                                 (found["linkedin_url"], person_id))
                conn.commit()
                if found.get("email"):
                    status = apollo_api.status_from_apollo(found.get("email_status"))
                    steps.append(f"Apollo match: {found['email']} ({found.get('email_status')})")
                    if status == "verified":
                        return _save(conn, person_id, _result(found["email"].lower(), "verified", "apollo:people/match",
                                                              "apollo", "", steps))
                    fallback = (found["email"].lower(), "unknown", "apollo:people/match", "",
                                "Apollo has this address but has not verified it.")
                else:
                    steps.append("Apollo match: no email on file")
        else:
            steps.append("Name is masked in the Apollo preview; revealing it needs an Apollo key and budget.")

    mx = company_mod.refresh_mail_facts(conn, company)
    if not mx:
        return _save(conn, person_id, _result(None, "unknown", "", "", f"{domain} has no mail server (no MX record).", steps))

    company = db.get_company(conn, person["company_id"])
    options = patterns.candidates(first, last, domain, company.get("email_pattern"), company.get("team_size"))
    if fallback and fallback[0] not in [e for e, _ in options]:
        options.insert(0, (fallback[0], "provider"))
    if not options:
        return _save(conn, person_id, _result(None, "unknown", "", "", "Need at least a first name to build an address.", steps))

    smtp_outcome = "disabled"
    if company.get("accept_all") == 1:
        smtp_outcome = "accept_all"
        steps.append(f"{domain} is known to accept any address; skipping the server check")
    elif smtp.available():
        check = smtp.verify(domain, [email for email, _ in options], mx)
        steps.append(f"mail server check: {check['detail']}")
        if check["accept_all"] is True:
            smtp_outcome = "accept_all"
            conn.execute("UPDATE companies SET accept_all = 1 WHERE id = ?", (company["id"],))
            conn.commit()
        elif check["accept_all"] is False:
            conn.execute("UPDATE companies SET accept_all = 0 WHERE id = ?", (company["id"],))
            conn.commit()
            valid = next(((e, p) for e, p in options if check["results"].get(e) == smtp.VALID), None)
            if valid:
                email, pattern = valid
                if pattern in patterns.PATTERNS and not company.get("email_pattern"):
                    conn.execute("UPDATE companies SET email_pattern = ?, pattern_source = 'smtp' WHERE id = ?",
                                 (pattern, company["id"]))
                say(f"{email} accepted by the mail server")
                source = "apollo:people/match" if pattern == "provider" else f"pattern:{pattern}"
                return _save(conn, person_id, _result(email, "verified", source, "smtp", "", steps))
            smtp_outcome = "none_valid"
            steps.append("the server rejected every common pattern for this name")
        else:
            smtp_outcome = "unreachable"

    full_last = len(patterns.clean_part(last)) >= 2
    if use_paid and hunter.enabled and full_last and within_budget(conn, "hunter"):
        try:
            found = hunter.email_finder(domain, first, last)
        except (hunter_api.HunterError, http.NetError) as err:
            found = {}
            steps.append(f"Hunter finder failed: {err}")
        if found.get("email"):
            verdict = hunter_api.status_from_hunter((found.get("verification") or {}).get("status"))
            steps.append(f"Hunter finder: {found['email']} (score {found.get('score')}, {verdict})")
            if verdict == "verified":
                return _save(conn, person_id, _result(found["email"].lower(), "verified", "hunter:email-finder",
                                                      "hunter", "", steps))
            fallback = (found["email"].lower(), verdict if verdict != "invalid" else "unknown", "hunter:email-finder",
                        "hunter", f"Hunter score {found.get('score')}; not confirmed.")
        elif found is not None and "email" in found:
            steps.append("Hunter finder: nothing")

    if use_paid and apollo.enabled and full_last and not matched_apollo and within_budget(conn, "apollo"):
        try:
            found = apollo.people_match(first_name=first, last_name=last, domain=domain)
        except (apollo_api.ApolloError, http.NetError) as err:
            found = {}
            steps.append(f"Apollo match failed: {err}")
        if found.get("email"):
            status = apollo_api.status_from_apollo(found.get("email_status"))
            steps.append(f"Apollo match: {found['email']} ({found.get('email_status')})")
            if status == "verified":
                return _save(conn, person_id, _result(found["email"].lower(), "verified", "apollo:people/match",
                                                      "apollo", "", steps))
            if fallback is None:
                fallback = (found["email"].lower(), "unknown", "apollo:people/match", "",
                            "Apollo has this address but has not verified it.")

    if fallback:
        email, status, source, verification, note = fallback
        if smtp_outcome == "accept_all":
            status = "accept_all"
            note = (note + " Domain accepts all mail, so only a send confirms it.").strip()
        return _save(conn, person_id, _result(email, status, source, verification, note, steps))
    if smtp_outcome == "none_valid":
        return _save(conn, person_id, _result(
            None, "unknown", "", "smtp",
            "The mail server rejected every common pattern for this name. Try LinkedIn, or a paid finder.", steps))
    email, pattern = options[0]
    if smtp_outcome == "accept_all":
        return _save(conn, person_id, _result(
            email, "accept_all", f"pattern:{pattern}", "smtp",
            "Pattern address. The domain accepts all mail, so only a send confirms it.", steps))
    reason = "the mail server would not answer" if smtp_outcome == "unreachable" else "server checks are off"
    return _save(conn, person_id, _result(
        email, "guess", f"pattern:{pattern}", "", f"Pattern address, not confirmed ({reason}).", steps))


def verify_address(conn: sqlite3.Connection, email: str, use_paid: bool = True) -> Dict[str, Any]:
    """Check one address the operator already has. Tries the mail server, then Hunter's verifier."""
    from ..people.finder import _ledger, within_budget

    email = email.strip().lower()
    domain = email.split("@")[-1]
    steps: List[str] = []
    mx = dns.mx_hosts(domain)
    if not mx:
        return {"email": email, "status": "invalid", "steps": [f"{domain} has no MX record"]}
    status = "unknown"
    if smtp.available():
        check = smtp.verify(domain, [email], mx)
        steps.append(f"mail server check: {check['detail']}")
        if check["accept_all"] is True:
            status = "accept_all"
        elif check["accept_all"] is False:
            status = {"valid": "verified", "invalid": "invalid"}.get(check["results"].get(email, ""), "unknown")
    hunter = hunter_api.Hunter(ledger=_ledger(conn, None))
    if status in ("unknown", "accept_all") and use_paid and hunter.enabled and within_budget(conn, "hunter"):
        try:
            data = hunter.email_verifier(email)
            verdict = hunter_api.status_from_hunter(data.get("status"))
            steps.append(f"Hunter verifier: {data.get('status')} (score {data.get('score')})")
            if verdict in ("verified", "invalid") or status == "unknown":
                status = verdict
        except (hunter_api.HunterError, http.NetError) as err:
            steps.append(f"Hunter verifier failed: {err}")
    return {"email": email, "status": status, "steps": steps}
