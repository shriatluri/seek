"""The agent's picks: what it would put in front of the operator today, in its own order, and why.

`quality.py` and `profile.py` rank on evidence and nobody types a score. Judgment lives here instead,
beside the ranking and never inside it: a pick changes no score and no status. An agent may pick a
company the score puts at 140th as long as it says why, and says what worries it.

Judgment has to earn its place, so each list is stored with the list the score alone would have given
on the same day. `review` compares what the operator then did with the two, and that comparison, with
the reasons they gave for skipping, is what the agent learns from. What it learns it writes in
data/taste.md, which is the agent's reading of the operator and not the operator's words; the profile
holds those.
"""
from __future__ import annotations

import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from . import config, db, report
from .util import now_iso

MAX_PICKS = 10
KEPT = ("shortlisted", "reached", "applied", "interviewing", "offer", "rejected")   # 'rejected' was applied to first
TASTE_LIMIT = 6000


def taste_path():
    return config.data_dir() / "taste.md"


def _by_score(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """One posting per company with an unreviewed opening, best score first."""
    return [group["roles"][0] for group in report.group_by_company(report._select(conn, status="new")) if group["score"] > 0]


def validate(conn: sqlite3.Connection, raw: Any) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Check a list before it is stored. Returns (clean picks, problems); store only if no problems."""
    items = raw.get("picks") if isinstance(raw, dict) else raw
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_PICKS:
        return [], [f'the file must hold {{"picks": [ ... ]}} with 1 to {MAX_PICKS} picks, best first']
    clean: List[Dict[str, Any]] = []
    problems: List[str] = []
    companies: Dict[int, int] = {}
    for index, item in enumerate(items, 1):
        if not isinstance(item, dict):
            problems.append(f"pick {index}: is not an object")
            continue
        errors = []
        extra = sorted(set(item) - {"job", "why", "doubt"})
        if extra:
            errors.append(f"unknown field(s) {', '.join(extra)}; a pick is an order and a reason, never a score")
        number = item.get("job")
        job = db.get_job(conn, number) if isinstance(number, int) and not isinstance(number, bool) else None
        if job is None:
            errors.append(f"there is no posting #{number}")
        elif job["status"] != "new" or not job["active"]:
            errors.append(f"#{number} is {'closed' if not job['active'] else 'already ' + job['status']}; pick something the operator has not decided on")
        elif job["score"] <= 0:
            errors.append(f"#{number} is ruled out by the profile")
        elif job["company_id"] in companies:
            errors.append(f"{job['company']} is already pick {companies[job['company_id']]}; give one role per company")
        else:
            companies[job["company_id"]] = index
        text = {key: " ".join(str(item.get(key) or "").split()) for key in ("why", "doubt")}
        for key, what in (("why", "what makes it worth their time"), ("doubt", "what could make it a mistake")):
            if not 15 <= len(text[key]) <= 280:
                errors.append(f"{key} must say {what} in 15 to 280 characters")
        problems += [f"pick {index}: {error}" for error in errors]
        if not errors:
            clean.append(dict(text, job_id=job["id"], company_id=job["company_id"]))
    return clean, problems


def save(conn: sqlite3.Connection, clean: List[Dict[str, Any]]) -> str:
    """Store a validated list, and beside it the list the score alone gives. Returns its timestamp."""
    made_at = now_iso()
    ranked = _by_score(conn)
    place = {job["company_id"]: n for n, job in enumerate(ranked, 1)}
    conn.execute("DELETE FROM picks WHERE made_at = ?", (made_at,))
    for n, pick in enumerate(clean, 1):
        conn.execute("INSERT INTO picks (made_at, source, place, company_id, job_id, score_place, why, doubt) "
                     "VALUES (?, 'agent', ?, ?, ?, ?, ?, ?)",
                     (made_at, n, pick["company_id"], pick["job_id"], place.get(pick["company_id"]), pick["why"], pick["doubt"]))
    for n, job in enumerate(ranked[:len(clean)], 1):
        conn.execute("INSERT INTO picks (made_at, source, place, company_id, job_id, score_place) VALUES (?, 'score', ?, ?, ?, ?)",
                     (made_at, n, job["company_id"], job["id"], n))
    conn.commit()
    return made_at


def current(conn: sqlite3.Connection) -> Dict[str, Any]:
    """The latest list, without roles the operator has since decided on or that closed, and how each moved."""
    runs = [r["made_at"] for r in db.rows(
        conn, "SELECT DISTINCT made_at FROM picks WHERE source = 'agent' ORDER BY made_at DESC LIMIT 2")]
    if not runs:
        return {"made_at": None, "picks": []}
    before = {r["company_id"]: r["place"] for r in db.rows(
        conn, "SELECT company_id, place FROM picks WHERE source = 'agent' AND made_at = ?", (runs[1],))} if len(runs) > 1 else None
    found = []
    for row in db.rows(conn, "SELECT p.* FROM picks p JOIN jobs j ON j.id = p.job_id WHERE p.source = 'agent' AND p.made_at = ? "
                             "AND j.status = 'new' AND j.active = 1 ORDER BY p.place", (runs[0],)):
        was = None if before is None else before.get(row["company_id"])
        found.append(dict({key: row[key] for key in ("place", "company_id", "job_id", "score_place", "why", "doubt")},
                          was=was, fresh=before is not None and was is None))
    return {"made_at": runs[0], "picks": found}


def review(conn: sqlite3.Connection, limit: int = 60) -> Dict[str, Any]:
    """What the operator did with past picks, next to what they did with the score's own list."""
    decisions: Dict[int, List[Dict[str, Any]]] = {}
    for job in db.rows(conn, db.JOB_SELECT + " WHERE j.status != 'new' ORDER BY COALESCE(j.status_at, '') DESC, j.id DESC"):
        decisions.setdefault(job["company_id"], []).append(job)

    def outcome(row: Dict[str, Any]) -> str:
        since = [j for j in decisions.get(row["company_id"], []) if (j.get("status_at") or "") >= row["first"]]
        if any(j["status"] in KEPT for j in since):
            return "kept"
        return "skipped" if any(j["status"] == "skipped" for j in since) else "undecided"

    tally, picked = {}, []
    for source in ("agent", "score"):
        rows = db.rows(conn, "SELECT p.company_id, c.name AS company, MIN(p.made_at) AS first, COUNT(*) AS times, "
                             "MIN(p.score_place) AS score_place FROM picks p JOIN companies c ON c.id = p.company_id "
                             "WHERE p.source = ? GROUP BY p.company_id ORDER BY first DESC", (source,))
        counts = {"kept": 0, "skipped": 0, "undecided": 0}
        for row in rows:
            row["outcome"] = outcome(row)
            counts[row["outcome"]] += 1
        tally[source] = counts
        if source == "agent":
            picked = rows
    recent = [{"job": j["id"], "company": j["company"], "title": j["title"], "status": j["status"], "on": (j.get("status_at") or "")[:10] or None,
               "score": j["score"], "notes": j.get("notes")} for rows in decisions.values() for j in rows]
    recent.sort(key=lambda r: (r["on"] or "", r["job"]), reverse=True)
    path = taste_path()
    taste = path.read_text(encoding="utf-8")[:TASTE_LIMIT] if path.exists() else ""
    return {"tally": tally, "picked": picked[:limit], "decisions": recent[:limit], "taste": taste, "taste_file": str(path)}


def lines(conn: sqlite3.Connection) -> List[str]:
    found = current(conn)
    if not found["picks"]:
        return ["No picks yet. The live-rankings skill makes them: seek picks set --file picks.json"]
    out = [f"Picks from {found['made_at'][:10]}"]
    for pick in found["picks"]:
        job = db.get_job(conn, pick["job_id"]) or {}
        place = f"score puts it at {pick['score_place']}" if pick["score_place"] else "not ranked by score"
        out += [f"{pick['place']:>2}. {job.get('company')} · {job.get('title')}  (#{pick['job_id']}, {place})",
                f"    {pick['why']}", f"    Doubt: {pick['doubt']}"]
    return out


def review_lines(found: Dict[str, Any]) -> List[str]:
    out = []
    for source, name in (("agent", "Agent's picks"), ("score", "Score alone")):
        t = found["tally"][source]
        decided = t["kept"] + t["skipped"]
        rate = f"{t['kept'] / decided:.0%} kept" if decided else "nothing decided yet"
        out.append(f"{name + ':':<15} {rate} ({t['kept']} kept, {t['skipped']} skipped, {t['undecided']} undecided)")
    out += ["", "What the operator decided, newest first:"]
    for row in found["decisions"]:
        out.append(f"  {row['on'] or 'undated':<10}  {row['status']:<12} {row['company']} · {row['title']} ({row['score']})")
        out += ["              " + line for line in (row["notes"] or "").splitlines()]
    return out + ["", f"Taste notes ({found['taste_file']}):", found["taste"] or "  none yet"]
