"""The two workflows: scan sources into a scored shortlist, and work one posting end to end."""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from . import company as company_mod
from . import config, db, facts, fields, http, outreach, quality, report
from .emails import waterfall
from .people import finder, pick_targets, rank_for_job
from .profile import dedup_key, score_job
from .sources import ats, hn, posting, simplify, vc, yc
from .util import company_key, domain_of, now_iso

Log = Optional[Callable[[str], None]]
STORE_MIN = 40         # low on purpose: a fitting role at a company nobody has looked up yet must still be stored
# Quick ones first, so a first scan has something to show early. vc before boards: it adds boards to read.
ALL_SOURCES = ("simplify", "hn", "yc", "vc", "boards")
VC_HYDRATE_CAP = 120    # postings per VC scan whose description is fetched from the company's board
AUTO_WATCH_MAX = 25     # company boards one VC scan may add to the watchlist
AUTO_WATCH_TOTAL = 300  # and the most it may ever hold there (SEEK_AUTO_WATCH_TOTAL)


def _score_view(job: Dict[str, Any]) -> Dict[str, Any]:
    """Flatten a source posting into the shape score_job reads."""
    hints = job.get("company") or {}
    if not hints.get("yc_batch") and job.get("source") != "yc":
        # Free startup signal: is this company in the YC directory?
        row = company_mod.yc_lookup(job.get("company_name") or "")
        if row and hints.get("domain") and row.get("website") and domain_of(row["website"]) != hints["domain"]:
            row = None  # same name, different company
        if row and row.get("status") == "Inactive":
            row = None  # a closed company is not hiring, so this is another one with its name
        if row:
            hints = job["company"] = dict(hints)
            hints.setdefault("yc_slug", row.get("slug"))
            hints["yc_batch"] = row.get("batch")
            for key in ("website", "one_liner"):
                if row.get(key):
                    hints.setdefault(key, row[key])
            if isinstance(row.get("team_size"), int):
                if not hints.get("team_size"):
                    hints["team_size"], hints["team_size_source"] = row["team_size"], "yc"
            hints.setdefault("tags", row.get("tags") or [])
    view = dict(job)
    view["company"] = job.get("company_name")
    view["yc_batch"] = hints.get("yc_batch")
    view["team_size"] = hints.get("team_size")
    view["one_liner"] = hints.get("one_liner")
    view["tags"] = hints.get("tags") or []
    view["investors"] = hints.get("investors") or []
    view["stage"] = hints.get("stage")
    return view


def _can_hydrate(job: Dict[str, Any]) -> bool:
    if job.get("description"):
        return False
    return job["source"] in ("yc", "greenhouse") or (job.get("extra") or {}).get("ats") in ats.ATS_NAMES


def _hydrate(job: Dict[str, Any]) -> Dict[str, Any]:
    """Fetch the posting text from where the posting really lives."""
    extra = job.get("extra") or {}
    try:
        if job["source"] == "yc":
            return yc.hydrate(job)
        if job["source"] == "greenhouse":
            return ats.hydrate(job)
        if extra.get("ats") in ats.ATS_NAMES and not job.get("description"):
            full = ats.get_job(extra["ats"], extra["token"], extra["id"], job.get("company_name"))
            job["description"] = full.get("description") or ""
            for key in ("employment_type", "salary", "location"):
                if full.get(key) and not job.get(key):
                    job[key] = full[key]
    except (http.NetError, ats.BoardNotFound, KeyError, ValueError):
        pass
    return job


def store_job(conn: sqlite3.Connection, job: Dict[str, Any], score: int, reasons: List[str]) -> Dict[str, Any]:
    """Write one posting with its company and any contacts the posting named."""
    hints = dict(job.get("company") or {})
    website = hints.get("website")
    if website and not hints.get("domain") and company_mod.usable_domain(domain_of(website)):
        hints["domain"] = domain_of(website)
        hints["domain_source"] = "posting"
    investors = hints.pop("investors", None)
    company_id = db.upsert_company(conn, job["company_name"], **hints)
    if investors:
        db.add_investors(conn, company_id, investors)
    if isinstance(hints.get("team_size"), int) and hints["team_size"] > 0:
        # The companies table keeps the first size it was given; the dated readings show the trend.
        source = "yc" if job["source"] == "yc" else hints.get("team_size_source") or "vc_boards"
        facts.add_history(conn, company_id, "team_size", hints["team_size"], source)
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


class Judge:
    """Scores postings against the profile, using what is stored about their companies."""

    def __init__(self, conn: sqlite3.Connection, profile: Dict[str, Any]):
        self.conn, self.profile, self.targets = conn, profile, profile.get("targets") or {}
        self.look_again()

    def look_again(self) -> None:
        self.stored = quality.Stored(self.conn)
        self.looked = time.monotonic()

    def __call__(self, job: Dict[str, Any]) -> Tuple[int, List[str]]:
        view = _score_view(job)
        known = self.stored.by_key.get(company_key(job["company_name"]))
        if known:    # a company already stored is judged on everything known about it
            view["judge"] = lambda: self.stored.judge(known, self.targets, view)
        return score_job(view, self.profile)


def ingest(conn: sqlite3.Connection, raw_jobs: Iterable[Dict[str, Any]], profile: Dict[str, Any],
           store_min: int = STORE_MIN, hydrate_cap: int = 80, force: bool = False) -> Dict[str, Any]:
    """Score postings and store the ones worth keeping. Returns counts and the ids of new matches."""
    stats: Dict[str, Any] = {"seen": 0, "kept": 0, "new": 0, "new_ids": []}
    hydrated = 0
    score = Judge(conn, profile)
    for job in raw_jobs:
        stats["seen"] += 1
        if not job.get("company_name") or not job.get("title"):
            continue
        points, reasons = score(job)
        if points < store_min and not force:
            continue
        if _can_hydrate(job) and hydrated < hydrate_cap:
            hydrated += 1
            _hydrate(job)
            points, reasons = score(job)
            if points < store_min and not force:
                continue
        try:
            saved = store_job(conn, job, points, reasons)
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
                raw = []
                for done, total, jobs in yc.read(profile, limit=yc_limit):
                    raw += jobs
                    if done % 25 == 0:
                        say(f"  YC {done}/{total} companies")
                stats = ingest(conn, raw, profile)
                stats["closed"] = mark_closed(conn, "yc:", [j["uid"] for j in raw], {j["company_name"] for j in raw})
            elif source == "hn":
                thread = hn.latest_thread()
                say(f"HN: {thread['title'] if thread else 'no thread found'}")
                raw = hn.scan(thread["id"], fields.other_roles(profile)) if thread else []
                stats = ingest(conn, raw, profile)
            elif source == "simplify":
                raw = []
                if "new_grad" in levels or not levels:
                    raw += simplify.scan("new_grad", max_age_days)
                if "intern" in levels:
                    raw += simplify.scan("intern", max_age_days)
                say(f"Simplify lists: {len(raw)} recent listings")
                stats = ingest(conn, raw, profile)
            elif source == "vc":
                stats = _scan_vc(conn, profile, say)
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
    if any("error" not in stats for stats in results.values()):
        # One pass over everything stored, so a posting's score does not depend on which source
        # saw it last (a company's investors and stage arrive from VC boards, after its postings).
        facts.gather_directory(conn)
        facts.record_boards(conn)
        rescore(conn, profile)
    db.kv_set(conn, "last_scan", now_iso())
    conn.commit()
    return results


def _scan_vc(conn: sqlite3.Connection, profile: Dict[str, Any], say: Callable[[str], None]) -> Dict[str, Any]:
    """Read the watched VC portfolio boards, then watch the company boards the matches live on."""
    boards = db.rows(conn, "SELECT * FROM vc_boards WHERE enabled = 1 ORDER BY name")
    if not boards:
        say("vc: no VC boards watched. Add the starter list with: seek vcs seed")
        return {"seen": 0, "kept": 0, "new": 0, "new_ids": [], "failed": [], "watched": []}
    say(f"VC boards: reading {len(boards)}")
    known: Dict[str, Dict[str, Any]] = {}
    counts: Dict[int, int] = {}
    failed: List[str] = []
    for done, (board, jobs, error) in enumerate(vc.read(boards, profile), 1):
        vc.merge(known, jobs)
        if error:
            failed.append(error)
        else:
            counts[board["id"]] = len(jobs)
        if done % 10 == 0 or done == len(boards):
            say(f"  VC boards {done}/{len(boards)}")
    raw = list(known.values())
    # Best first, so the description budget goes to the likeliest matches.
    raw.sort(key=lambda job: -score_job(_score_view(job), profile)[0])
    stats = ingest(conn, raw, profile, hydrate_cap=VC_HYDRATE_CAP)
    stamp = now_iso()
    for board in boards:
        if board["id"] in counts:
            conn.execute("UPDATE vc_boards SET last_scan = ?, last_count = ? WHERE id = ?",
                         (stamp, counts[board["id"]], board["id"]))
    conn.commit()
    stats["failed"] = failed
    stats["watched"] = auto_watch(conn, profile) if config.get_bool("SEEK_AUTO_WATCH", True) else []
    if stats["watched"]:
        say(f"vc: now watching {len(stats['watched'])} more company board(s): " + ", ".join(stats["watched"][:8])
            + (" ..." if len(stats["watched"]) > 8 else ""))
    if failed:
        say(f"vc: {len(failed)} board(s) failed: " + "; ".join(failed[:3]))
    return stats


def auto_watch(conn: sqlite3.Connection, profile: Dict[str, Any], limit: int = AUTO_WATCH_MAX) -> List[str]:
    """Watch the company job boards behind good VC-board matches.

    A VC board shows a slice of a company's openings. Once one of them fits, reading the
    company's own board gives the rest, their full text, and notice when they close.
    """
    floor = int((profile.get("targets") or {}).get("min_score") or 55)
    removed = set(json.loads(db.kv_get(conn, "boards_removed", "[]") or "[]"))
    have = {(row["ats"], row["token"].lower()) for row in db.rows(conn, "SELECT ats, token FROM boards")}
    added: List[str] = []
    room = config.get_int("SEEK_AUTO_WATCH_TOTAL", AUTO_WATCH_TOTAL) - \
        conn.execute("SELECT COUNT(*) FROM boards WHERE origin = 'vc'").fetchone()[0]
    limit = min(limit, max(0, room))
    candidates = db.rows(conn, db.JOB_SELECT + " WHERE j.active = 1 AND j.source = 'vc' AND j.score >= ? "
                         "AND j.status NOT IN ('skipped', 'rejected') ORDER BY j.score DESC", (floor,))
    for job in candidates:
        if len(added) >= limit:
            break
        extra = json.loads(job.get("extra") or "{}")
        key = (extra.get("ats"), str(extra.get("token") or "").lower())
        if key[0] not in ats.ATS_NAMES or not key[1] or key in have or f"{key[0]}:{key[1]}" in removed:
            continue
        if (job.get("stage") or "") in ("ipo", "public", "acquisition", "acquired"):
            continue  # the link leads to a parent company's board, not a startup's
        have.add(key)
        conn.execute("INSERT OR IGNORE INTO boards (ats, token, company_name, domain, origin) VALUES (?, ?, ?, ?, 'vc')",
                     (extra["ats"], extra["token"], job["company"], job.get("domain")))
        added.append(job["company"])
    conn.commit()
    return added


def _scan_boards(conn: sqlite3.Connection, profile: Dict[str, Any], say: Callable[[str], None]) -> Dict[str, Any]:
    total: Dict[str, Any] = {"seen": 0, "kept": 0, "new": 0, "new_ids": [], "closed": 0, "failed": []}
    # Longest unread first, so a scan that gets stopped leaves different boards for the next one.
    boards = db.rows(conn, "SELECT * FROM boards WHERE enabled = 1 "
                           "ORDER BY last_scan IS NOT NULL, last_scan, company_name")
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


def rescore(conn: sqlite3.Connection, profile: Dict[str, Any], company_id: Optional[int] = None) -> int:
    """Judge every stored company again, then re-run scoring over its postings (or one company's).

    Use after editing profile.json or storing facts. Reads only the database. Returns how many
    postings changed.
    """
    changed = 0
    judged = quality.refresh(conn, profile, company_id)
    where, args = (" WHERE j.company_id = ?", [company_id]) if company_id else ("", [])
    tags = {row["id"]: row["tags"] for row in db.rows(conn, "SELECT id, tags FROM companies")}
    for job in db.rows(conn, db.JOB_SELECT + where, args):
        view = dict(job, judge=lambda: judged[job["company_id"]])
        view["tags"] = json.loads(tags[job["company_id"]]) if tags.get(job["company_id"]) else []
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
    rescore(conn, profile, db.get_job(conn, saved["id"])["company_id"])
    job = db.get_job(conn, saved["id"])
    return {"id": saved["id"], "created": saved["created"], "score": job["score"], "reasons": json.loads(job["reasons"])}


def ensure_description(conn: sqlite3.Connection, job: Dict[str, Any]) -> Dict[str, Any]:
    """Fetch the posting text if it was stored without one."""
    shaped = {"source": job["source"], "url": job.get("url"), "description": job.get("description") or "",
              "contacts": [], "company_name": job["company"], "extra": json.loads(job.get("extra") or "{}")}
    if not _can_hydrate(shaped):
        return job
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
