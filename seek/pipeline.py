"""The two workflows: scan sources into a scored shortlist, and work one posting end to end."""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Callable, Dict, Iterable, List, Optional

from . import company as company_mod
from . import db, http, outreach, report
from .emails import waterfall
from .people import finder, pick_targets, rank_for_job
from .profile import dedup_key, score_job
from .sources import ats, hn, posting, simplify, yc
from .util import company_key, domain_of, now_iso

Log = Optional[Callable[[str], None]]
STORE_MIN = 40
ALL_SOURCES = ("yc", "hn", "simplify", "boards")


def _score_view(job: Dict[str, Any]) -> Dict[str, Any]:
    """Flatten a source posting into the shape score_job reads."""
    hints = job.get("company") or {}
    if not hints.get("yc_batch") and job.get("source") != "yc":
        # Free startup signal: is this company in the YC directory?
        row = company_mod.yc_lookup(job.get("company_name") or "")
        if row:
            hints = job["company"] = dict(hints)
            hints.setdefault("yc_slug", row.get("slug"))
            hints["yc_batch"] = row.get("batch")
            for key in ("website", "one_liner"):
                if row.get(key):
                    hints.setdefault(key, row[key])
            if isinstance(row.get("team_size"), int):
                hints.setdefault("team_size", row["team_size"])
            hints.setdefault("tags", row.get("tags") or [])
    view = dict(job)
    view["company"] = job.get("company_name")
    view["yc_batch"] = hints.get("yc_batch")
    view["team_size"] = hints.get("team_size")
    view["one_liner"] = hints.get("one_liner")
    view["tags"] = hints.get("tags") or []
    return view


def _hydrate(job: Dict[str, Any]) -> Dict[str, Any]:
    try:
        if job["source"] == "yc":
            return yc.hydrate(job)
        if job["source"] == "greenhouse":
            return ats.hydrate(job)
    except http.NetError:
        pass
    return job


def store_job(conn: sqlite3.Connection, job: Dict[str, Any], score: int, reasons: List[str]) -> Dict[str, Any]:
    """Write one posting with its company and any contacts the posting named."""
    hints = dict(job.get("company") or {})
    website = hints.get("website")
    if website and not hints.get("domain") and company_mod.usable_domain(domain_of(website)):
        hints["domain"] = domain_of(website)
        hints["domain_source"] = "posting"
    company_id = db.upsert_company(conn, job["company_name"], **hints)
    saved = db.upsert_job(
        conn, job["uid"], job["source"], company_id,
        title=job["title"], url=job.get("url"), apply_url=job.get("apply_url"), location=job.get("location"),
        remote=job.get("remote"), employment_type=job.get("employment_type"), level_hint=job.get("level_hint"),
        salary=job.get("salary"), equity=job.get("equity"), description=job.get("description") or "",
        posted_at=job.get("posted_at"), score=score, reasons=reasons,
        dedup_key=dedup_key(job["company_name"], job["title"]), extra=job.get("extra") or {},
    )
    team_size = hints.get("team_size")
    for item in job.get("contacts") or []:
        fields = {k: v for k, v in item.items() if k != "full_name"}
        try:
            person_id = db.upsert_person(conn, company_id, item["full_name"], **fields)
        except ValueError:
            continue
        db.link_person(conn, saved["id"], person_id, rank_for_job(item, team_size))
    return saved


def ingest(conn: sqlite3.Connection, raw_jobs: Iterable[Dict[str, Any]], profile: Dict[str, Any],
           store_min: int = STORE_MIN, hydrate_cap: int = 80, force: bool = False) -> Dict[str, Any]:
    """Score postings and store the ones worth keeping. Returns counts and the ids of new matches."""
    stats: Dict[str, Any] = {"seen": 0, "kept": 0, "new": 0, "new_ids": []}
    hydrated = 0
    for job in raw_jobs:
        stats["seen"] += 1
        if not job.get("company_name") or not job.get("title"):
            continue
        score, reasons = score_job(_score_view(job), profile)
        if score < store_min and not force:
            continue
        if not job.get("description") and job["source"] in ("yc", "greenhouse") and hydrated < hydrate_cap:
            hydrated += 1
            _hydrate(job)
            score, reasons = score_job(_score_view(job), profile)
            if score < store_min and not force:
                continue
        try:
            saved = store_job(conn, job, score, reasons)
        except ValueError:
            continue
        stats["kept"] += 1
        if saved["created"]:
            stats["new"] += 1
            stats["new_ids"].append(saved["id"])
    conn.commit()
    return stats


def mark_closed(conn: sqlite3.Connection, uid_prefix: str, live_uids: Iterable[str],
                company_names: Optional[Iterable[str]] = None) -> int:
    """Flag stored postings that a full re-read of their source no longer lists."""
    live = set(live_uids)
    sql = "SELECT j.id, j.uid FROM jobs j JOIN companies c ON c.id = j.company_id WHERE j.active = 1 AND j.uid LIKE ?"
    args: List[Any] = [uid_prefix + "%"]
    keys = None
    if company_names is not None:
        keys = {company_key(name) for name in company_names}
        sql = sql.replace("SELECT j.id, j.uid", "SELECT j.id, j.uid, c.key AS ckey")
    closed = 0
    for row in db.rows(conn, sql, args):
        if row["uid"] in live or (keys is not None and row["ckey"] not in keys):
            continue
        conn.execute("UPDATE jobs SET active = 0 WHERE id = ?", (row["id"],))
        closed += 1
    conn.commit()
    return closed


def scan(conn: sqlite3.Connection, profile: Dict[str, Any], sources: Iterable[str] = ALL_SOURCES,
         yc_limit: int = 250, max_age_days: int = 45, log: Log = None) -> Dict[str, Dict[str, Any]]:
    """Pull every requested source, score against the profile, and store the matches."""
    say = log or (lambda message: None)
    results: Dict[str, Dict[str, Any]] = {}
    levels = set((profile.get("targets") or {}).get("levels") or [])
    for source in sources:
        try:
            if source == "yc":
                say(f"YC: reading up to {yc_limit or 'all'} hiring companies")
                raw = yc.scan(profile, limit=yc_limit, progress=lambda done, total: say(f"  YC {done}/{total} companies"))
                stats = ingest(conn, raw, profile)
                stats["closed"] = mark_closed(conn, "yc:", [j["uid"] for j in raw], {j["company_name"] for j in raw})
            elif source == "hn":
                thread = hn.latest_thread()
                say(f"HN: {thread['title'] if thread else 'no thread found'}")
                raw = hn.scan(thread["id"]) if thread else []
                stats = ingest(conn, raw, profile)
            elif source == "simplify":
                raw = []
                if "new_grad" in levels or not levels:
                    raw += simplify.scan("new_grad", max_age_days)
                if "intern" in levels:
                    raw += simplify.scan("intern", max_age_days)
                say(f"Simplify lists: {len(raw)} recent listings")
                stats = ingest(conn, raw, profile)
            elif source == "boards":
                stats = _scan_boards(conn, profile, say)
            else:
                results[source] = {"error": f"unknown source '{source}'"}
                continue
        except (http.NetError, ValueError) as err:
            results[source] = {"error": str(err)}
            say(f"{source}: failed ({err})")
            continue
        results[source] = stats
        say(f"{source}: {stats['seen']} read, {stats['kept']} match, {stats['new']} new")
    db.kv_set(conn, "last_scan", now_iso())
    conn.commit()
    return results


def _scan_boards(conn: sqlite3.Connection, profile: Dict[str, Any], say: Callable[[str], None]) -> Dict[str, Any]:
    total: Dict[str, Any] = {"seen": 0, "kept": 0, "new": 0, "new_ids": [], "closed": 0, "failed": []}
    boards = db.rows(conn, "SELECT * FROM boards WHERE enabled = 1 ORDER BY company_name")
    for board in boards:
        try:
            raw = ats.list_jobs(board["ats"], board["token"], board["company_name"])
        except ats.BoardNotFound:
            total["failed"].append(f"{board['company_name']} ({board['ats']}:{board['token']}) not found")
            continue
        except (http.NetError, ValueError, KeyError) as err:
            total["failed"].append(f"{board['company_name']}: {err}")
            continue
        if board.get("domain"):
            for job in raw:
                job["company"].setdefault("domain", board["domain"])
                job["company"].setdefault("domain_source", "board")
        stats = ingest(conn, raw, profile, hydrate_cap=25)
        for key in ("seen", "kept", "new"):
            total[key] += stats[key]
        total["new_ids"].extend(stats["new_ids"])
        total["closed"] += mark_closed(conn, f"{board['ats']}:{board['token']}:", [j["uid"] for j in raw])
        conn.execute("UPDATE boards SET last_scan = ?, last_count = ? WHERE id = ?",
                     (now_iso(), len(raw), board["id"]))
        conn.commit()
    say(f"boards: {len(boards)} watched" + (f", {len(total['failed'])} failed" if total["failed"] else ""))
    return total


def rescore(conn: sqlite3.Connection, profile: Dict[str, Any]) -> int:
    """Re-run scoring over every stored posting. Use after editing profile.json."""
    changed = 0
    for job in db.rows(conn, db.JOB_SELECT):
        company = db.get_company(conn, job["company_id"]) or {}
        view = dict(job)
        view["tags"] = json.loads(company["tags"]) if company.get("tags") else []
        score, reasons = score_job(view, profile)
        if score != job["score"] or json.dumps(reasons) != job.get("reasons"):
            conn.execute("UPDATE jobs SET score = ?, reasons = ? WHERE id = ?", (score, json.dumps(reasons), job["id"]))
            changed += 1
    conn.commit()
    return changed


def add_posting(conn: sqlite3.Connection, profile: Dict[str, Any], url: Optional[str] = None,
                company: Optional[str] = None, title: Optional[str] = None, domain: Optional[str] = None,
                location: Optional[str] = None, description: str = "") -> Dict[str, Any]:
    """Add one posting by URL, or by hand with a company and title. Always stored, whatever it scores."""
    if url and not (company and title):
        job = posting.from_url(url)
    else:
        if not company or not title:
            raise ValueError("give a posting URL, or both --company and --title")
        from .sources import make_job
        from .util import slug
        job = make_job(f"manual:{slug(company)}:{slug(title)}", "manual", company, title, url=url, apply_url=url,
                       location=location, description=description)
    if domain:
        job["company"]["domain"] = domain_of(domain) or domain.lower()
        job["company"]["domain_source"] = "manual"
    score, reasons = score_job(_score_view(job), profile)
    saved = store_job(conn, job, score, reasons)
    if domain:
        row = db.get_company(conn, db.get_job(conn, saved["id"])["company_id"])
        if row and row.get("domain") != job["company"]["domain"]:
            company_mod.set_domain(conn, row, job["company"]["domain"])
    conn.commit()
    return {"id": saved["id"], "created": saved["created"], "score": score, "reasons": reasons}


def ensure_description(conn: sqlite3.Connection, job: Dict[str, Any]) -> Dict[str, Any]:
    """Fetch the posting text if it was stored without one."""
    if job.get("description") or job["source"] not in ("yc", "greenhouse"):
        return job
    shaped = {"source": job["source"], "url": job.get("url"), "description": "", "contacts": [],
              "company_name": job["company"], "extra": json.loads(job.get("extra") or "{}")}
    _hydrate(shaped)
    if shaped["description"]:
        conn.execute("UPDATE jobs SET description = ? WHERE id = ?", (shaped["description"], job["id"]))
        conn.commit()
        job["description"] = shaped["description"]
    return job


def reach(conn: sqlite3.Connection, profile: Dict[str, Any], job_id: int, use_paid: bool = True,
          count: int = 2, write_files: bool = True, log: Log = None) -> Dict[str, Any]:
    """Posting in; people, addresses with a confidence label, drafts and a cost table out."""
    say = log or (lambda message: None)
    job = db.get_job(conn, job_id)
    if job is None:
        raise ValueError(f"no job with id {job_id}")
    job = ensure_description(conn, job)
    started = now_iso()

    found = finder.find_people(conn, job, use_paid=use_paid, log=say)
    people = found["people"]
    for person in people:
        if person.get("source") == "apollo" and person.get("provider_has_email") == 0:
            person["rank"] = person.get("rank", 100) + 8
    targets = pick_targets(people, count)
    say("targets: " + (", ".join(f"{p['full_name']} ({p['role']})" for p in targets) or "nobody named yet"))

    lookups = []
    for person in targets:
        result = waterfall.find_email(conn, person, job_id=job_id, use_paid=use_paid, log=say)
        lookups.append(result)
        say(f"  {person['full_name']}: {result['email'] or 'no address'} [{result['status']}]")

    for person in db.people_for_company(conn, job["company_id"]):
        db.link_person(conn, job_id, person["id"], rank_for_job(person, job.get("team_size")))
    conn.commit()
    people = db.people_for_job(conn, job_id)
    target_ids = {r["person_id"] for r in lookups}
    drafts = []
    for person in people:
        is_target = person["id"] in target_ids
        published = person.get("email_status") == "published"
        if not (is_target or published):
            continue
        text = outreach.draft(profile, job, person)
        if person.get("email"):
            outreach.save_draft(conn, job_id, person["id"], text["subject"], text["body"])
        drafts.append({"person": person, **text})
    if job["status"] == "new":
        conn.execute("UPDATE jobs SET status = 'shortlisted' WHERE id = ?", (job_id,))
    conn.commit()

    ledger = db.rows(conn, "SELECT * FROM ledger WHERE job_id = ? AND ts >= ? ORDER BY id", (job_id, started))
    company = db.get_company(conn, job["company_id"])
    outcome = {
        "job": db.get_job(conn, job_id), "company": company, "people": people, "targets": lookups,
        "drafts": drafts, "notes": found["notes"], "ledger": ledger, "files": {},
    }
    if write_files:
        outcome["files"] = report.write_run(outcome)
    return outcome
