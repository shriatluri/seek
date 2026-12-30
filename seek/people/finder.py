"""Find the people behind a posting, free sources first.

  1. people the posting itself names (YC hiring manager, an address in an HN post)
  2. YC founders for the company
  3. addresses published on the company's own site
  4. Hunter domain search (needs a key, about one credit per call)
  5. Apollo people search (needs a key, no credits for previews)

Everyone found is stored against the company and ranked for the job.
"""
from __future__ import annotations

import sqlite3
from typing import Any, Callable, Dict, List, Optional

from .. import apollo as apollo_api
from .. import company as company_mod
from .. import config, db, http
from .. import hunter as hunter_api
from ..emails import patterns
from ..sources import yc
from . import (ENGINEERING_LEADER_TITLES, FALLBACK_PEOPLE_TITLES, RECRUITER_TITLES, classify_title,
               rank_for_job, site)

Log = Optional[Callable[[str], None]]


def _ledger(conn: sqlite3.Connection, job_id: Optional[int]):
    def write(provider: str, endpoint: str, credits: float, ok: bool, detail: str) -> None:
        db.ledger_add(conn, provider, endpoint, credits, ok, detail, job_id)
        conn.commit()
    return write


def within_budget(conn: sqlite3.Connection, provider: str) -> bool:
    limit = config.get_int(f"SEEK_{provider.upper()}_DAILY_CREDITS", 10)
    return db.credits_used_today(conn, provider) < limit


def find_people(conn: sqlite3.Connection, job: Dict[str, Any], use_paid: bool = True, log: Log = None) -> Dict[str, Any]:
    """Run the waterfall for one job. Returns {'people', 'domain', 'domain_source', 'notes'}."""
    say = log or (lambda message: None)
    notes: List[str] = []
    company = db.get_company(conn, job["company_id"])
    domain, domain_source = company_mod.resolve_domain(conn, company, job.get("description") or "")
    company = db.get_company(conn, job["company_id"])
    if not domain:
        notes.append("Company domain not found. Set it with: seek company set-domain "
                     f"\"{company['name']}\" <domain>")
    else:
        say(f"domain {domain} (from {domain_source})")
        if domain_source in ("guess", "name_suggest"):
            notes.append(f"Domain {domain} was inferred from the company name ({domain_source}); confirm it.")

    _yc_founders(conn, company, say)
    if domain:
        _site_contacts(conn, company, domain, say)
        if use_paid:
            _hunter(conn, job, company, domain, say, notes)
            _apollo(conn, job, company, domain, say, notes)

    company = db.get_company(conn, job["company_id"])
    for person in db.people_for_company(conn, company["id"]):
        db.link_person(conn, job["id"], person["id"], rank_for_job(person, company.get("team_size")))
    conn.commit()
    people = db.people_for_job(conn, job["id"])
    if not any(p["role"] in ("recruiter", "hiring_manager", "founder") for p in people):
        notes.append("No named recruiter, hiring manager or founder found from free sources. "
                     "Add a Hunter or Apollo key, or find a name yourself and save it with: seek add-person")
    return {"people": people, "domain": domain, "domain_source": domain_source, "notes": notes}


def _yc_founders(conn: sqlite3.Connection, company: Dict[str, Any], say: Callable[[str], None]) -> None:
    if not company.get("yc_slug") or db.kv_get(conn, f"yc_people:{company['id']}"):
        return
    try:
        props = yc.company_page(company["yc_slug"])
    except http.NetError:
        return
    added = 0
    for founder in ((props or {}).get("company") or {}).get("founders") or []:
        if not founder.get("full_name") or founder.get("is_active") is False:
            continue
        db.upsert_person(conn, company["id"], founder["full_name"], role="founder",
                         title=founder.get("title") or "Founder", source="yc_company",
                         linkedin_url=founder.get("linkedin_url"), twitter_url=founder.get("twitter_url"))
        added += 1
    db.kv_set(conn, f"yc_people:{company['id']}", "1")
    conn.commit()
    if added:
        say(f"YC company page: {added} founder(s)")


def _site_contacts(conn: sqlite3.Connection, company: Dict[str, Any], domain: str, say: Callable[[str], None]) -> None:
    if db.kv_get(conn, f"site_scan:{company['id']}"):
        return
    contacts = site.published_contacts(domain)
    for item in contacts:
        fields = {k: v for k, v in item.items() if k != "full_name"}
        db.upsert_person(conn, company["id"], item["full_name"], **fields)
    db.kv_set(conn, f"site_scan:{company['id']}", "1")
    conn.commit()
    if contacts:
        say(f"company site: {len(contacts)} published address(es)")


def _store_hunter_people(conn: sqlite3.Connection, company: Dict[str, Any], data: Dict[str, Any]) -> int:
    """Save people from a Hunter domain search and learn the domain's pattern from it."""
    pattern = patterns.from_hunter(data.get("pattern"))
    updates: Dict[str, Any] = {}
    if pattern and not company.get("email_pattern"):
        updates.update(email_pattern=pattern, pattern_source="hunter")
    if data.get("accept_all") is not None and company.get("accept_all") is None:
        updates["accept_all"] = int(bool(data.get("accept_all")))
    if updates:
        db.upsert_company(conn, company["name"], **updates)
    stored = 0
    for row in data.get("emails") or []:
        first, last = row.get("first_name"), row.get("last_name")
        if not first or not row.get("value"):
            continue
        title = row.get("position") or ""
        role = classify_title(title)
        if role == "team" and row.get("department") == "hr":
            role = "recruiter"
        elif role == "team" and row.get("seniority") == "executive" and row.get("department") in ("it", "executive"):
            role = "hiring_manager"
        status = hunter_api.status_from_hunter((row.get("verification") or {}).get("status"))
        db.upsert_person(
            conn, company["id"], f"{first} {last or ''}".strip(), first_name=first, last_name=last or "",
            title=title, role=role, source="hunter", linkedin_url=row.get("linkedin"),
            email=row["value"].lower(), email_status=status, email_source="hunter:domain-search",
            verification_source="hunter" if status in ("verified", "accept_all") else "",
        )
        stored += 1
    return stored


def _hunter(conn: sqlite3.Connection, job: Dict[str, Any], company: Dict[str, Any], domain: str,
            say: Callable[[str], None], notes: List[str]) -> None:
    client = hunter_api.Hunter(ledger=_ledger(conn, job["id"]))
    if not client.enabled:
        return
    if not within_budget(conn, "hunter"):
        notes.append("Hunter skipped: today's credit cap is used up (SEEK_HUNTER_DAILY_CREDITS).")
        return
    try:
        data = client.domain_search(domain=domain, department="hr")
        recruiters = _store_hunter_people(conn, company, data)
        say(f"Hunter: {recruiters} people in the talent team")
        small = company.get("team_size") is None or (company.get("team_size") or 0) <= 60
        if recruiters == 0 or small:
            data = client.domain_search(domain=domain, seniority="executive")
            leaders = _store_hunter_people(conn, db.get_company(conn, company["id"]), data)
            say(f"Hunter: {leaders} senior people")
    except (hunter_api.HunterError, http.NetError) as err:
        notes.append(f"Hunter failed: {err}")
    conn.commit()


def _store_apollo_previews(conn: sqlite3.Connection, company: Dict[str, Any], people: List[Dict[str, Any]],
                           default_role: str) -> int:
    stored = 0
    for row in people:
        first = row.get("first_name")
        if not first or not row.get("id"):
            continue
        last = row.get("last_name") or ""
        masked = row.get("last_name_obfuscated") or ""
        if not last and masked:
            last = masked[0].upper() + "."
        title = row.get("title") or ""
        role = classify_title(title)
        if role == "team":
            role = default_role
        db.upsert_person(
            conn, company["id"], f"{first} {last}".strip(), first_name=first,
            last_name=last if len(last.rstrip(".")) > 1 else "",
            title=title, role=role, source="apollo", source_ref=str(row["id"]),
            provider_has_email=1 if row.get("has_email") else 0,
        )
        stored += 1
    return stored


def _apollo(conn: sqlite3.Connection, job: Dict[str, Any], company: Dict[str, Any], domain: str,
            say: Callable[[str], None], notes: List[str]) -> None:
    client = apollo_api.Apollo(ledger=_ledger(conn, job["id"]))
    if not client.enabled:
        return
    try:
        result = client.people_search(domain, RECRUITER_TITLES)
        if not result["people"]:
            result = client.people_search(domain, FALLBACK_PEOPLE_TITLES)
        recruiters = _store_apollo_previews(conn, company, result["people"], "recruiter")
        if result["total"] > len(result["people"]):
            notes.append(f"Apollo lists {result['total']} talent people; only the first {len(result['people'])} were read.")
        leaders_result = client.people_search(domain, ENGINEERING_LEADER_TITLES)
        leaders = _store_apollo_previews(conn, company, leaders_result["people"], "hiring_manager")
        say(f"Apollo: {recruiters} talent people, {leaders} engineering leaders (previews, no credits)")
    except (apollo_api.ApolloError, http.NetError) as err:
        notes.append(f"Apollo failed: {err}")
    conn.commit()
