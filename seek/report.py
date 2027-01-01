"""Files and text the workflows hand back: the per-posting run folder and the shortlist digest."""
from __future__ import annotations

import csv
import json
import sqlite3
from typing import Any, Dict, List, Optional

from . import config, db
from .util import age_label, clip, days_since, slug, today

SOURCE_PRIORITY = {"yc": 0, "greenhouse": 1, "lever": 1, "ashby": 1, "workable": 1, "linkedin": 2, "web": 2,
                   "manual": 2, "vc": 3, "hn": 3, "simplify": 4}
STATUS_LABEL = {
    "verified": "verified", "published": "published by the company", "accept_all": "pattern, domain accepts all",
    "guess": "pattern, unconfirmed", "unknown": "unconfirmed", "invalid": "invalid", None: "none", "": "none",
}


def collapse_duplicates(jobs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep one row per role when the same posting arrived through several sources.

    The row shown is the one from the richest source; it carries the best score any copy earned,
    so a list sorted by score stays sorted.
    """
    best: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for job in jobs:
        key = job.get("dedup_key") or f"id:{job['id']}"
        current = best.get(key)
        if current is None:
            best[key] = dict(job, other_sources=[])
            order.append(key)
            continue
        rank_new = (SOURCE_PRIORITY.get(job["source"], 5), -job["score"])
        rank_old = (SOURCE_PRIORITY.get(current["source"], 5), -current["score"])
        top = max(job["score"], current["score"])
        if rank_new < rank_old:
            best[key] = dict(job, other_sources=current["other_sources"] + [current["source"]], score=top)
        else:
            current["other_sources"].append(job["source"])
            current["score"] = top
    return [best[key] for key in order]


# Reasons that describe the company, not one role at it. The grouped list shows them once.
_COMPANY_REASONS = ("company:", "investors:", "stage:", "hiring", "a company you named", "team of", "public or acquired")


def company_reasons(reasons: List[str]) -> List[str]:
    return [reason for reason in reasons or [] if reason.startswith(_COMPANY_REASONS)]


def _select(conn: sqlite3.Connection, status: Optional[str] = None, min_score: int = 0,
            since_days: Optional[float] = None, source: Optional[str] = None, company: Optional[str] = None,
            include_closed: bool = False) -> List[Dict[str, Any]]:
    sql = db.JOB_SELECT + " WHERE j.score >= ?"
    args: List[Any] = [min_score]
    if not include_closed:
        sql += " AND j.active = 1"
    if status:
        sql += " AND j.status = ?"
        args.append(status)
    if source:
        sql += " AND j.source = ?"
        args.append(source)
    if company:
        sql += " AND c.name LIKE ?"
        args.append(f"%{company}%")
    sql += " ORDER BY j.score DESC, j.first_seen DESC"
    jobs = db.rows(conn, sql, args)
    if since_days is not None:
        jobs = [j for j in jobs if (days_since(j["first_seen"]) or 0) <= since_days]
    jobs = collapse_duplicates(jobs)
    for job in jobs:
        job["reasons"] = json.loads(job["reasons"]) if job.get("reasons") else []
        job["investors"] = json.loads(job["investors"]) if job.get("investors") else []
        job["assessment"] = json.loads(job["assessment"]) if job.get("assessment") else None
    return jobs


def _with_contacts(conn: sqlite3.Connection, jobs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    for job in jobs:
        people = db.people_for_job(conn, job["id"])
        job["contacts"] = len([p for p in people if p["role"] != "generic"])
        job["has_address"] = any(p.get("email") for p in people)
    return jobs


def list_jobs(conn: sqlite3.Connection, limit: int = 30, **filters: Any) -> List[Dict[str, Any]]:
    """Stored postings, best first, with duplicates collapsed and contact counts attached."""
    return _with_contacts(conn, _select(conn, **filters)[:limit])


def group_by_company(jobs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Fold postings (best first) under their company; companies keep the order of their best posting."""
    groups: Dict[Any, Dict[str, Any]] = {}
    for job in jobs:
        group = groups.get(job["company_id"])
        if group is None:
            group = groups[job["company_id"]] = {
                "company": job["company"], "score": job["score"], "one_liner": job.get("one_liner"),
                "why": company_reasons(job.get("reasons")), "assessment": job.get("assessment"), "roles": [],
            }
        group["roles"].append(job)
    return list(groups.values())


def list_companies(conn: sqlite3.Connection, limit: int = 30, roles: Optional[int] = 3,
                   **filters: Any) -> List[Dict[str, Any]]:
    """The same postings as list_jobs, one entry per company with its roles under it.

    `limit` counts companies. Each shows its best `roles` postings (None for all) and says how
    many more there are, so one company with many openings cannot fill the list.
    """
    groups = group_by_company(_select(conn, **filters))[:limit]
    for group in groups:
        total = len(group["roles"])
        group["roles"] = _with_contacts(conn, group["roles"][:roles] if roles else group["roles"])
        group["open_roles"] = total
        group["more_roles"] = total - len(group["roles"])
    return groups


def job_line(job: Dict[str, Any]) -> str:
    bits = [f"#{job['id']}", f"{job['score']:>3}", clip(job["company"], 24), clip(job["title"], 46)]
    tail = [clip(job.get("location") or "location not given", 26), age_label(job.get("posted_at")), job["source"]]
    if job.get("yc_batch"):
        tail.append(f"YC {job['yc_batch']}")
    investors = job.get("investors") or []
    if isinstance(investors, str):
        investors = json.loads(investors)
    if investors:
        tail.append(investors[0] + (f" +{len(investors) - 1}" if len(investors) > 1 else ""))
    if job.get("contacts"):
        tail.append(f"{job['contacts']} contact(s)")
    return f"{bits[0]:<6} {bits[1]}  {bits[2]:<24}  {bits[3]:<46}  " + " · ".join(tail)


_PART_SHORT = {"investors": "investors", "talent": "talent", "pmf": "fit", "numbers": "numbers",
               "momentum": "momentum", "upside": "upside"}


def assessment_line(assessment: Optional[Dict[str, Any]]) -> str:
    """'quality 74 (62% known): investors 92, talent 78, fit ?, ...' on one line; ? is unknown."""
    if not assessment:
        return "quality not assessed yet: seek rescore"
    parts = ", ".join(f"{_PART_SHORT.get(p['key'], p['key'])} {'?' if p['score'] is None else p['score']}"
                      for p in assessment["parts"])
    score = "?" if assessment["score"] is None else assessment["score"]
    return f"quality {score} ({assessment['coverage']:.0%} known): {parts}"


def assessment_lines(assessment: Optional[Dict[str, Any]]) -> List[str]:
    """The whole memo for one company: each part, its score, and the evidence with its source."""
    if not assessment:
        return ["Not assessed yet. Run: seek rescore"]
    score = "unknown" if assessment["score"] is None else f"{assessment['score']} of 100"
    lines = [f"Quality: {score}, {assessment['coverage']:.0%} known, assessed {assessment['assessed_on']}",
             assessment["verdict"]]
    for part in assessment["parts"]:
        lines += ["", f"{part['label']} (weight {part['weight']}): " + ("unknown" if part["score"] is None else str(part["score"]))]
        for item in part["evidence"]:
            source = " · ".join(str(x) for x in (item["kind"], item["date"] or "undated", item["url"]) if x)
            lines += [f"  - {item['text']}", f"    {source}"]
    return lines


def company_lines(group: Dict[str, Any]) -> List[str]:
    """A company and its roles for the terminal: one heading line, then a line per role."""
    count = group["open_roles"]
    head = f"{group['company']}  ({count} role{'' if count == 1 else 's'})"
    lines = [" · ".join([head] + [reason for reason in group["why"] if not reason.startswith("company:")])]
    if group.get("assessment"):
        lines.append("  " + assessment_line(group["assessment"]))
    for job in group["roles"]:
        tail = [clip(job.get("location") or "location not given", 26), age_label(job.get("posted_at")), job["source"]]
        if job.get("contacts"):
            tail.append(f"{job['contacts']} contact(s)")
        lines.append(f"  #{job['id']:<5} {job['score']:>3}  {clip(job['title'], 50):<50}  " + " · ".join(tail))
    if group["more_roles"]:
        lines.append(f"  and {group['more_roles']} more: seek jobs --company \"{group['company']}\"")
    return lines


def digest(conn: sqlite3.Connection, profile: Dict[str, Any], since_days: Optional[float] = 1,
           limit: int = 25) -> str:
    """Markdown digest of the shortlist: new matches by company, then what is waiting on the operator."""
    floor = int((profile.get("targets") or {}).get("min_score") or 55)
    fresh = list_companies(conn, status="new", min_score=floor, since_days=since_days, limit=limit)
    lines = [f"# Job digest, {today()}", ""]
    strong = [g for g in fresh if g["score"] >= 75]
    good = [g for g in fresh if g["score"] < 75]
    window = "all time" if since_days is None else f"last {since_days:g} day(s)"
    if not fresh:
        lines += [f"No new matches at or above score {floor} in the {window}.", ""]
    for heading, groups in (("Strong matches", strong), ("Good matches", good)):
        if not groups:
            continue
        lines += [f"## {heading}", ""]
        for group in groups:
            best = group["roles"][0]
            count = group["open_roles"]
            lines.append(f"### {group['company']} ({count} matching role{'' if count == 1 else 's'}, best score {group['score']})")
            facts = [f"YC {best['yc_batch']}" if best.get("yc_batch") else None,
                     f"team of {best['team_size']}" if best.get("team_size") else None] + group["why"]
            if any(facts):
                lines.append("- " + " · ".join(f for f in facts if f))
            if group.get("one_liner"):
                lines.append(f"- What they do: {group['one_liner']}")
            for job in group["roles"]:
                facts = [job.get("location") or "location not given", f"posted {age_label(job.get('posted_at'))}",
                         job.get("salary"), f"equity {job['equity']}" if job.get("equity") else None]
                about_role = [r for r in job["reasons"] if r not in group["why"]]
                contact = f"{job['contacts']} named contact(s)" if job["contacts"] else "no contact yet"
                sources = ", ".join(dict.fromkeys([job["source"]] + job.get("other_sources", [])))
                lines.append(f"- **{job['title']}** (#{job['id']}, score {job['score']}): "
                             + " · ".join(f for f in facts if f))
                if about_role:
                    lines.append("  - Why it matched: " + "; ".join(about_role))
                lines.append(f"  - Contacts: {contact}. Next: `seek reach {job['id']}`")
                lines.append(f"  - Link: {job.get('url') or 'none'} ({sources})")
            if group["more_roles"]:
                lines.append(f"- and {group['more_roles']} more: `seek jobs --company \"{group['company']}\"`")
            lines.append("")
    waiting = db.rows(
        conn, db.JOB_SELECT + " WHERE j.status IN ('shortlisted', 'reached', 'applied', 'interviewing') "
        "ORDER BY j.status, j.score DESC LIMIT 30")
    if waiting:
        lines += ["## In progress", ""]
        for job in waiting:
            lines.append(f"- [{job['status']}] #{job['id']} {job['title']}, {job['company']}")
        lines.append("")
    follow_ups = db.rows(
        conn, "SELECT o.*, p.full_name, c.name AS company FROM outreach o JOIN people p ON p.id = o.person_id "
        "JOIN companies c ON c.id = p.company_id WHERE o.status = 'sent' AND o.follow_up_on IS NOT NULL "
        "AND o.follow_up_on <= ? ORDER BY o.follow_up_on", (today(),))
    if follow_ups:
        lines += ["## Follow-ups due", ""]
        for row in follow_ups:
            lines.append(f"- {row['full_name']} at {row['company']} (sent {row['updated_at'][:10]}, no reply logged)")
        lines.append("")
    counts = db.one(conn, "SELECT COUNT(*) AS total, SUM(active) AS open FROM jobs")
    lines.append(f"Stored postings: {counts['total']} ({counts['open'] or 0} open). "
                 f"Last scan: {db.kv_get(conn, 'last_scan', 'never')}.")
    return "\n".join(lines)


def ledger_table(rows: List[Dict[str, Any]]) -> List[str]:
    """Every paid or metered call as a markdown table. Free methods cost nothing and are not listed."""
    if not rows:
        return ["No paid provider calls. Everything came from free sources."]
    lines = ["| # | Provider | Endpoint | Result | Credits |", "|---|---|---|---|---|"]
    total = 0.0
    for index, row in enumerate(rows, 1):
        total += row["credits"]
        result = row["detail"] if row["ok"] else f"FAILED: {row['detail']}"
        lines.append(f"| {index} | {row['provider']} | {row['endpoint']} | {result} | {row['credits']:g} |")
    lines.append(f"| | | | Total | {total:g} |")
    return lines


def write_run(outcome: Dict[str, Any]) -> Dict[str, str]:
    """Write recruiters.csv, summary.md and drafts.md for one posting. Returns their paths."""
    job, company = outcome["job"], outcome["company"]
    folder = config.runs_dir() / f"{today()}-{slug(company['name'])[:30]}-{job['id']}"
    folder.mkdir(parents=True, exist_ok=True)
    extra = json.loads(job.get("extra") or "{}")

    csv_path = folder / "recruiters.csv"
    columns = ["company", "domain", "posting_title", "posting_url", "applicants", "person", "title", "role",
               "linkedin_url", "work_email", "email_status", "email_source", "verification_source", "notes"]
    with open(csv_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        for person in outcome["people"]:
            writer.writerow([
                company["name"], company.get("domain") or "", job["title"], job.get("url") or "",
                extra.get("applicants") or "", person["full_name"], person.get("title") or "", person["role"],
                person.get("linkedin_url") or "", person.get("email") or "", person.get("email_status") or "",
                person.get("email_source") or "", person.get("verification_source") or "", person.get("notes") or "",
            ])

    summary = [f"# {job['title']}, {company['name']}", ""]
    facts = [
        ("Posting", job.get("url") or "no link"),
        ("Location", job.get("location") or "not given"),
        ("Posted", age_label(job.get("posted_at"))),
        ("Applicants", extra.get("applicants")),
        ("Salary", job.get("salary")),
        ("Equity", job.get("equity")),
        ("Experience asked", job.get("level_hint")),
        ("Company", " · ".join(str(x) for x in (
            company.get("one_liner"), f"YC {company['yc_batch']}" if company.get("yc_batch") else None,
            f"team of {company['team_size']}" if company.get("team_size") else None) if x) or None),
        ("Email domain", f"{company.get('domain')} (source: {company.get('domain_source')})"
            if company.get("domain") else "not resolved"),
        ("Match score", f"{job['score']}: " + "; ".join(json.loads(job.get("reasons") or "[]"))),
    ]
    summary += [f"- **{label}:** {value}" for label, value in facts if value]
    summary += ["", "## People", "", "| Person | Title | Role | Email | Status |", "|---|---|---|---|---|"]
    for person in outcome["people"]:
        summary.append(
            f"| {person['full_name']} | {person.get('title') or ''} | {person['role']} | "
            f"{person.get('email') or ''} | {STATUS_LABEL.get(person.get('email_status'), person.get('email_status'))} |")
    if not outcome["people"]:
        summary.append("| nobody found | | | | |")
    summary += ["", "## How each address was found", ""]
    by_id = {p["id"]: p for p in outcome["people"]}
    for lookup in outcome["targets"]:
        person = by_id.get(lookup.get("person_id"), {})
        summary.append(f"**{person.get('full_name', 'unknown')}**: {lookup['email'] or 'no address'} "
                       f"({STATUS_LABEL.get(lookup['status'], lookup['status'])})")
        summary += [f"- {step}" for step in lookup["steps"]]
        if lookup.get("note"):
            summary.append(f"- Note: {lookup['note']}")
        summary.append("")
    if not outcome["targets"]:
        summary += ["No named person to look up.", ""]
    if outcome["notes"]:
        summary += ["## Notes", ""] + [f"- {note}" for note in outcome["notes"]] + [""]
    summary += ["## Provider calls", ""] + ledger_table(outcome["ledger"]) + [""]
    summary_path = folder / "summary.md"
    summary_path.write_text("\n".join(summary), encoding="utf-8")

    drafts = [f"# Drafts: {job['title']}, {company['name']}", "",
              "Nothing has been sent. Read, edit, and send from your own mailbox, then run "
              f"`seek sent {job['id']} <person-id>`.", ""]
    for item in outcome["drafts"]:
        person = item["person"]
        drafts.append(f"## {person['full_name']} ({person.get('title') or person['role']}), person #{person['id']}")
        drafts.append("")
        if item["warning"]:
            drafts.append(f"> {item['warning']}")
            drafts.append("")
        drafts.append(f"To: {person.get('email') or '(no address)'}")
        drafts.append(f"Subject: {item['subject']}")
        drafts.append("")
        drafts.append(item["body"])
        drafts.append("")
    if not outcome["drafts"]:
        drafts.append("No drafts: nobody to write to yet.")
    drafts_path = folder / "drafts.md"
    drafts_path.write_text("\n".join(drafts), encoding="utf-8")
    return {"folder": str(folder), "csv": str(csv_path), "summary": str(summary_path), "drafts": str(drafts_path)}
