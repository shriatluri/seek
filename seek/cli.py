"""Command line for seek. Every command prints text for people, or JSON with --json for agents."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__, company as company_mod
from . import config, db, facts as facts_mod, gmail, http, outreach, pipeline, profile as profile_mod, profile_doc
from . import autostart, demo, install as install_mod, live, offers, picks, quality, report, scan, track, ui
from .emails import dns, smtp, waterfall
from .people import PERSON_ROLE_HELP, classify_title, finder, rank_for_job
from .sources import ats, vc
from .sources.posting import UnreadablePosting
from .util import age_label, clip, now


def _out(args: argparse.Namespace, payload: Any, text: str) -> None:
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2, default=str))
    else:
        print(text)


def _log(args: argparse.Namespace):
    quiet = getattr(args, "json", False) or getattr(args, "quiet", False)
    return (lambda message: None) if quiet else (lambda message: print(message, file=sys.stderr))


def _job_or_exit(conn, ref: str) -> Dict[str, Any]:
    if not str(ref).isdigit():
        raise SystemExit(f"'{ref}' is not a job id. List ids with: seek jobs")
    job = db.get_job(conn, int(ref))
    if job is None:
        raise SystemExit(f"No job #{ref}. List ids with: seek jobs")
    return job


def _person_or_exit(conn, ref: str) -> Dict[str, Any]:
    person = db.one(conn, "SELECT * FROM people WHERE id = ?", (int(ref),)) if str(ref).isdigit() else None
    if person is None:
        raise SystemExit(f"No person #{ref}. See people with: seek show <job-id>")
    return person


_LIST_FIELDS = ("id", "score", "status", "company", "title", "location", "posted_at", "source", "url", "salary",
                "equity", "level_hint", "yc_batch", "team_size", "stage", "investors", "one_liner", "reasons",
                "contacts", "has_address",
                "other_sources", "active")


def _slim(job: Dict[str, Any]) -> Dict[str, Any]:
    """List views leave out the description so an agent's context is not flooded."""
    return {key: job.get(key) for key in _LIST_FIELDS}


def _people_lines(people: List[Dict[str, Any]]) -> List[str]:
    lines = []
    for person in people:
        email = person.get("email") or "no address yet"
        status = report.STATUS_LABEL.get(person.get("email_status"), person.get("email_status") or "")
        label = f"{email} [{status}]" if person.get("email") else email
        lines.append(f"  person #{person['id']:<4} {clip(person['full_name'], 28):<28} "
                     f"{clip(person.get('title') or person['role'], 34):<34} {person['role']:<14} {label}")
    return lines or ["  nobody yet. Run: seek people <job-id>"]


# --- commands ----------------------------------------------------------------

def cmd_doctor(args: argparse.Namespace) -> int:
    checks: List[Dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str, required: bool = True) -> None:
        checks.append({"check": name, "ok": ok, "detail": detail, "required": required})

    version = sys.version_info
    check("python", version >= (3, 9), f"{version.major}.{version.minor}.{version.micro} (needs 3.9+)")
    try:
        conn = db.connect()
        jobs = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        check("database", True, f"{config.db_path()} ({jobs} postings)")
    except Exception as err:  # noqa: BLE001 - doctor reports any failure
        conn = None
        check("database", False, f"{config.db_path()}: {err}")
    path = config.profile_path()
    prof = profile_mod.load()
    if path.is_file():
        lacks = install_mod.profile_lacks(profile_doc.read_raw())
        check("profile", not lacks, f"{path}" + (f" (still needs {', '.join(lacks)})" if lacks else ""))
        proof = bool((prof.get("pitch") or {}).get("proof"))
        check("pitch", proof, "drafts have work of yours to mention" if proof else
              "no proof lines yet; drafts need three: see the build-profile skill", required=False)
    else:
        check("profile", False, f"{path} missing. Ask your agent to \"set up seek\", or see: seek setup")
    try:
        online = bool(dns.mx_hosts("google.com"))
        check("network", online, "DNS-over-HTTPS reachable" if online else "DNS lookup returned nothing")
    except Exception as err:  # noqa: BLE001
        check("network", False, str(err))
    if smtp.available():
        port = smtp.port_open()
        check("smtp port 25", port,
              "open: addresses can be checked against mail servers for free" if port else
              "blocked on this network: lookups fall back to pattern guesses or paid providers", required=False)
    else:
        check("smtp port 25", False, "turned off by SEEK_SMTP_VERIFY=0", required=False)
    from . import hunter as hunter_api
    hunter = hunter_api.Hunter()
    if hunter.enabled:
        try:
            account = hunter.account()
            searches = (account.get("requests") or {}).get("searches") or {}
            check("hunter key", True, f"plan {account.get('plan_name')}, searches used "
                  f"{searches.get('used')}/{searches.get('available')}", required=False)
        except (hunter_api.HunterError, http.NetError) as err:
            check("hunter key", False, f"key rejected: {err}", required=False)
    else:
        check("hunter key", False, "not set (optional). Adds recruiter lists and a finder.", required=False)
    check("apollo key", bool(config.apollo_key()),
          "set" if config.apollo_key() else "not set (optional). Adds people search by title.", required=False)
    mail = gmail.status()
    check("gmail sending", mail["linked"],
          f"linked as {mail['address'] or 'your account'}; drafts can be sent from `seek ui`" if mail["linked"]
          else "client set, not linked yet. Press Connect Gmail in `seek ui`" if mail["configured"]
          else "not set (optional). Lets you send a draft from `seek ui`; see the README", required=False)
    failed = [c for c in checks if not c["ok"] and c["required"]]
    text = "\n".join(f"{'ok  ' if c['ok'] else ('FAIL' if c['required'] else 'off ')}  {c['check']:<14} {c['detail']}"
                     for c in checks)
    text += "\n\n" + ("Ready." if not failed else f"{len(failed)} required check(s) failed.")
    _out(args, {"ok": not failed, "checks": checks}, text)
    return 0 if not failed else 1


def cmd_install(args: argparse.Namespace) -> int:
    if args.list:
        found = install_mod.status()
        _out(args, found, "\n".join(f"{'-' if not a['found'] else 'added' if a['installed'] else 'found':<6} {a['key']:<12} "
                                    f"{a['agent']:<38} {a['dir']}" for a in found))
        return 0
    try:
        if args.remove:
            if not args.agents and not args.dir:
                if autostart.status()["command"] == str(live.COMMAND):
                    autostart.turn_off()
                live.stop()
            result = install_mod.remove(args.agents, args.dir)
            lines = [f"Removed {n} skills from {where}" for where, n in result["removed"].items()] or ["No seek skills found."]
            lines.append(f"Your profile and data are untouched in {result['home']}")
            _out(args, result, "\n".join(lines))
            return 0
        result = install_mod.install(args.agents, args.dir)
    except (ValueError, OSError) as err:
        raise SystemExit(f"Not installed: {err}")
    by_hand = sys.stdout.isatty() and not args.json and not args.no_start
    _out(args, result, install_mod.install_text(result, by_hand))
    return install_mod.carry_on(result) if by_hand else 0


def cmd_setup(args: argparse.Namespace) -> int:
    conn = db.connect()
    install_mod.first_seed(conn)
    steps = install_mod.setup_steps(conn)
    left = next((s for s in steps if not s["done"]), None)
    lines = [f"{'done' if s['done'] else 'to do':<6} {s['step']:<8} {s['detail']}" for s in steps]
    lines += ["", f"Next: {left['step']}, with {left['how']}" if left else "seek is set up. See your page with: seek open"]
    _out(args, {"steps": steps, "next": left}, "\n".join(lines))
    return 0


def cmd_profile(args: argparse.Namespace) -> int:
    action, rest = args.action, args.values
    if action == "show":
        prof = profile_mod.load()
        _out(args, prof, f"{config.profile_path()}\n\n" + json.dumps(prof, indent=2, ensure_ascii=False))
        return 0
    if action == "check":
        report_ = profile_doc.check(profile_doc.read_raw())
        _out(args, report_, profile_doc.check_text(report_))
        return 0
    if action == "summary":
        head, lines = profile_doc.summary(profile_mod.load())
        _out(args, {"head": head, "lines": lines}, "\n".join([head or "(no name yet)"] + ["  " + line for line in lines]))
        return 0
    path = config.profile_path()
    before = profile_doc.read_raw()
    if action == "init":
        if path.is_file():
            raise SystemExit(f"{path} already exists. Change it with: seek profile merge <file>")
        after = {"name": "", "links": {}, "targets": {}, "exclude": {}, "pitch": {}}
    elif action == "merge":
        if len(rest) != 1:
            raise SystemExit("usage: seek profile merge <file.json>   (use - to read the JSON from standard input)")
        try:
            text = sys.stdin.read() if rest[0] == "-" else Path(rest[0]).read_text(encoding="utf-8")
            fragment = json.loads(text)
        except (OSError, ValueError) as err:
            raise SystemExit(f"Could not read a JSON object from {rest[0]}: {err}")
        if not isinstance(fragment, dict):
            raise SystemExit("The file must hold one JSON object: the sections to change.")
        after = profile_doc.merge(before, fragment)
    elif action == "set":
        if len(rest) != 2:
            raise SystemExit("usage: seek profile set <field.path> <value>   e.g. seek profile set targets.min_score 60")
        try:
            after = profile_doc.set_path(before, rest[0], profile_doc.parse_value(rest[1]))
        except ValueError as err:
            raise SystemExit(str(err))
    elif action == "answer":
        if len(rest) != 2:
            raise SystemExit('usage: seek profile answer "<question>" "<what they said>"')
        after = profile_doc.merge(before, {"answers": [profile_doc.answer(rest[0], rest[1])]})
    else:
        return 2
    try:
        profile_doc.write(after)
    except ValueError as err:
        raise SystemExit(str(err))
    rescored = None
    if profile_doc.changed_scoring(before, after) and not args.no_rescore:
        rescored = pipeline.rescore(db.connect(), profile_mod.load())
    report_ = profile_doc.check(profile_doc.read_raw())
    lines = [f"Saved {path}. The previous version is in {profile_doc.history_dir()}."]
    if rescored is not None:
        lines.append(f"Targets or exclusions changed: re-scored stored postings ({rescored} changed).")
    lines += ["", profile_doc.check_text(report_)]
    _out(args, {"saved": str(path), "rescored": rescored, "check": report_}, "\n".join(lines))
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    conn = db.connect()
    prof = profile_mod.load()
    sources = [s.strip() for s in args.sources.split(",") if s.strip()]
    install_mod.first_seed(conn)      # a scan may be the first command ever run here
    progress = live.ScanProgress(sources)
    try:
        results = scan.scan(conn, prof, sources, yc_limit=args.yc_limit, max_age_days=args.max_age, log=_log(args),
                            tell=progress.update)
    finally:
        progress.finish()
    floor = int((prof.get("targets") or {}).get("min_score") or 55)
    new_ids = [i for stats in results.values() for i in stats.get("new_ids", [])]
    found = set(new_ids)
    fresh = [j for j in report.list_jobs(conn, min_score=floor, limit=sys.maxsize) if j["id"] in found]
    lines = [f"{name}: " + (f"error: {s['error']}" if "error" in s else
                            f"{s['seen']} read, {s['kept']} matched, {s['new']} new"
                            + (f", {len(s['watched'])} company board(s) added to the watchlist" if s.get("watched") else "")
                            + (f", {len(s['failed'])} failed" if s.get("failed") else ""))
             for name, s in results.items()]
    lines.append("")
    lines.append(f"{len(fresh)} new posting(s) at or above score {floor}:")
    lines += [report.job_line(j) for j in fresh[: args.limit]]
    if len(fresh) > args.limit:
        lines.append(f"... and {len(fresh) - args.limit} more. See them with: seek jobs --status new")
    for stats in results.values():
        stats.pop("new_ids", None)
    _out(args, {"sources": results, "new_matches": [_slim(j) for j in fresh[: args.limit]],
                "new_match_count": len(fresh)}, "\n".join(lines))
    return 0


def cmd_rescore(args: argparse.Namespace) -> int:
    conn = db.connect()
    changed = pipeline.rescore(conn, profile_mod.load())
    _out(args, {"changed": changed}, f"Re-scored stored postings against the current profile: {changed} changed.")
    return 0


def cmd_jobs(args: argparse.Namespace) -> int:
    conn = db.connect()
    prof = profile_mod.load()
    floor = args.min_score if args.min_score is not None else int((prof.get("targets") or {}).get("min_score") or 55)
    filters = dict(status=args.status, min_score=floor, since_days=args.since, source=args.source,
                   company=args.company, include_closed=args.closed)
    nothing = "No postings match. Run `seek scan`, or lower the bar with --min-score."
    if args.flat:
        jobs = report.list_jobs(conn, limit=args.limit, **filters)
        _out(args, [_slim(j) for j in jobs], "\n".join(report.job_line(j) for j in jobs) if jobs else nothing)
        return 0
    # Naming a company means "show me its roles", so none are folded away.
    roles = None if args.company or args.roles == 0 else args.roles
    groups = report.list_companies(conn, limit=args.limit, roles=roles, **filters)
    text = "\n\n".join("\n".join(report.company_lines(g)) for g in groups) if groups else nothing
    _out(args, [dict(g, roles=[_slim(j) for j in g["roles"]]) for g in groups], text)
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    conn = db.connect()
    job = pipeline.ensure_description(conn, _job_or_exit(conn, args.job))
    people = db.people_for_job(conn, job["id"])
    notes = db.rows(conn, "SELECT o.*, p.full_name FROM outreach o JOIN people p ON p.id = o.person_id "
                          "WHERE o.job_id = ?", (job["id"],))
    reasons = json.loads(job.get("reasons") or "[]")
    lines = [
        f"#{job['id']}  {job['title']}, {job['company']}",
        f"status {job['status']} · score {job['score']} · {job['source']} · posted {age_label(job.get('posted_at'))}"
        + ("" if job["active"] else " · CLOSED"),
        f"location: {job.get('location') or 'not given'}",
    ]
    for label, key in (("salary", "salary"), ("equity", "equity"), ("experience", "level_hint"), ("link", "url")):
        if job.get(key):
            lines.append(f"{label}: {job[key]}")
    company_bits = [job.get("one_liner"), f"YC {job['yc_batch']}" if job.get("yc_batch") else None,
                    f"team of {job['team_size']}" if job.get("team_size") else None, job.get("domain")]
    lines.append("company: " + " · ".join(str(b) for b in company_bits if b))
    if reasons:
        lines.append("why: " + "; ".join(reasons))
    if job.get("notes"):
        lines.append(f"notes: {job['notes']}")
    lines += ["", "People:"] + _people_lines(people)
    if notes:
        lines += ["", "Outreach:"] + [f"  {n['full_name']}: {n['status']} ({n['updated_at'][:10]})" for n in notes]
    if not args.brief:
        lines += ["", "Description:", clip(job.get("description") or "(no description stored)", args.chars)]
    _out(args, {"job": job, "people": people, "outreach": notes}, "\n".join(lines))
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    conn = db.connect()
    prof = profile_mod.load()
    try:
        saved = pipeline.add_posting(conn, prof, url=args.url, company=args.company, title=args.title,
                                     domain=args.domain, location=args.location)
    except UnreadablePosting as err:
        raise SystemExit(f"Could not read that posting: {err}")
    except ValueError as err:
        raise SystemExit(str(err))
    job = db.get_job(conn, saved["id"])
    text = (f"{'Added' if saved['created'] else 'Already had'} #{job['id']}: {job['title']}, {job['company']} "
            f"(score {saved['score']}: {'; '.join(saved['reasons'])})\nNext: seek reach {job['id']}")
    _out(args, {"job": job, **saved}, text)
    return 0


def _resolve_job_ref(conn, prof: Dict[str, Any], ref: str) -> Dict[str, Any]:
    """Accept a job id or a posting URL."""
    if ref.isdigit():
        return _job_or_exit(conn, ref)
    if "." not in ref or " " in ref:
        raise SystemExit(f"'{ref}' is neither a job id nor a posting URL. List ids with: seek jobs")
    try:
        saved = pipeline.add_posting(conn, prof, url=ref)
    except UnreadablePosting as err:
        raise SystemExit(f"Could not read that posting: {err}")
    return db.get_job(conn, saved["id"])


def cmd_reach(args: argparse.Namespace) -> int:
    conn = db.connect()
    prof = profile_mod.load()
    job = _resolve_job_ref(conn, prof, args.job)
    outcome = pipeline.reach(conn, prof, job["id"], use_paid=not args.free, count=args.count,
                             write_files=not args.no_files, log=_log(args))
    job = outcome["job"]
    lines = [f"#{job['id']}  {job['title']}, {job['company']}",
             f"email domain: {outcome['company'].get('domain') or 'not resolved'}", "", "People:"]
    lines += _people_lines(outcome["people"])
    if outcome["notes"]:
        lines += [""] + [f"note: {n}" for n in outcome["notes"]]
    lines += [""] + report.ledger_table(outcome["ledger"])
    if outcome["files"]:
        lines += ["", f"summary: {outcome['files']['summary']}", f"drafts:  {outcome['files']['drafts']}",
                  f"csv:     {outcome['files']['csv']}"]
    lines += ["", "Nothing was sent. Read the drafts, send from your own mailbox, then: "
                  f"seek sent {job['id']} <person-id>"]
    payload = {k: outcome[k] for k in ("job", "company", "people", "targets", "notes", "ledger", "files")}
    payload["drafts"] = [{"person_id": d["person"]["id"], "to": d["person"].get("email"), "subject": d["subject"],
                          "body": d["body"], "warning": d["warning"]} for d in outcome["drafts"]]
    _out(args, payload, "\n".join(lines))
    return 0


def cmd_people(args: argparse.Namespace) -> int:
    conn = db.connect()
    job = _job_or_exit(conn, args.job)
    found = finder.find_people(conn, job, use_paid=not args.free, log=_log(args))
    lines = [f"#{job['id']}  {job['title']}, {job['company']}  (domain: {found['domain'] or 'not resolved'})", ""]
    lines += _people_lines(found["people"]) + [f"note: {n}" for n in found["notes"]]
    lines += ["", f"Look up an address with: seek email <person-id>   or run everything with: seek reach {job['id']}"]
    _out(args, found, "\n".join(lines))
    return 0


def cmd_add_person(args: argparse.Namespace) -> int:
    conn = db.connect()
    job = _job_or_exit(conn, args.job)
    role = args.role or classify_title(args.title)
    fields: Dict[str, Any] = {"title": args.title, "role": role, "source": "manual", "linkedin_url": args.linkedin}
    if args.email:
        fields.update(email=args.email.lower(), email_status="published" if args.confirmed else "unknown",
                      email_source="manual")
    person_id = db.upsert_person(conn, job["company_id"], args.name, **fields)
    person = db.one(conn, "SELECT * FROM people WHERE id = ?", (person_id,))
    db.link_person(conn, job["id"], person_id, rank_for_job(person, job.get("team_size")))
    conn.commit()
    _out(args, person, f"Saved person #{person_id}: {person['full_name']} ({role}) for {job['company']}.\n"
                       f"Next: seek email {person_id}")
    return 0


def cmd_email(args: argparse.Namespace) -> int:
    conn = db.connect()
    person = _person_or_exit(conn, args.person)
    result = waterfall.find_email(conn, person, use_paid=not args.free, log=_log(args))
    person = db.one(conn, "SELECT * FROM people WHERE id = ?", (result["person_id"],))
    lines = [f"{person['full_name']}: {result['email'] or 'no address'} "
             f"[{report.STATUS_LABEL.get(result['status'], result['status'])}]"]
    lines += [f"  - {step}" for step in result["steps"]]
    if result.get("note"):
        lines.append(f"  note: {result['note']}")
    _out(args, result, "\n".join(lines))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    conn = db.connect()
    result = waterfall.verify_address(conn, args.email, use_paid=not args.free)
    text = f"{result['email']}: {report.STATUS_LABEL.get(result['status'], result['status'])}\n" + \
        "\n".join(f"  - {s}" for s in result["steps"])
    _out(args, result, text)
    return 0


def cmd_context(args: argparse.Namespace) -> int:
    """Everything an agent needs to write a draft for one posting, as JSON."""
    conn = db.connect()
    prof = profile_mod.load()
    job = pipeline.ensure_description(conn, _job_or_exit(conn, args.job))
    people = db.people_for_job(conn, job["id"])
    bundle = {
        "job": {k: job.get(k) for k in ("id", "title", "company", "location", "salary", "equity", "level_hint",
                                        "posted_at", "url", "one_liner", "yc_batch", "team_size", "description")},
        "posted": age_label(job.get("posted_at")),
        "people": [{k: p.get(k) for k in ("id", "full_name", "first_name", "title", "role", "email", "email_status",
                                          "linkedin_url")} for p in people],
        "me": {key: prof.get(key) for key in (
            "name", "headline", "graduation", "start_date", "work_authorization", "location", "links", "pitch",
            "education", "experience", "projects", "skills", "preferences", "answers") if prof.get(key)},
        "rules": ["Four or five sentences.", "Use the posting's own words for the role and one must-have.",
                  "One concrete thing I did that matches, taken from me.pitch.proof or a highlight under "
                  "me.experience or me.projects. Never invent one.", "One link, one question.",
                  "Never send. Save with: seek draft <job-id> <person-id> --subject ... --body-file ..."],
    }
    print(json.dumps(bundle, indent=2, default=str))
    return 0


def cmd_draft(args: argparse.Namespace) -> int:
    conn = db.connect()
    prof = profile_mod.load()
    job = pipeline.ensure_description(conn, _job_or_exit(conn, args.job))
    if args.person and (args.body_file or args.body):
        person = _person_or_exit(conn, args.person)
        body = Path(args.body_file).read_text(encoding="utf-8") if args.body_file else args.body
        subject = args.subject or outreach.draft(prof, job, person)["subject"]
        private = offers.amounts_in(conn, f"{subject}\n{body}")
        if private:
            raise SystemExit(f"Not saved: the draft repeats an amount from an offer ({', '.join(private)}). Offers are "
                             "private; take it out.")
        saved = outreach.save_draft(conn, job["id"], person["id"], subject, body.strip())
        conn.commit()
        if saved is None:
            raise SystemExit("A message to this person about this job is already marked sent; draft not replaced.")
        _out(args, {"outreach_id": saved}, f"Draft saved for {person['full_name']}. Nothing was sent.")
        return 0
    people = db.people_for_job(conn, job["id"])
    if args.person:
        people = [p for p in people if str(p["id"]) == str(args.person)]
    else:
        people = [p for p in people if p.get("email")]
    if not people:
        raise SystemExit(f"Nobody with an address for job #{job['id']} yet. Run: seek reach {job['id']}")
    stored = {r["person_id"]: r for r in db.rows(conn, "SELECT * FROM outreach WHERE job_id = ?", (job["id"],))}
    drafts, lines = [], []
    for person in people:
        text = outreach.draft(prof, job, person)
        saved = stored.get(person["id"])
        if saved and saved.get("body"):
            text["subject"], text["body"] = saved["subject"] or text["subject"], saved["body"]
        drafts.append({"person_id": person["id"], "to": person.get("email"), **text,
                       "status": saved["status"] if saved else "not saved"})
        lines += [f"--- {person['full_name']} (person #{person['id']}) ---"]
        if text["warning"]:
            lines.append(f"! {text['warning']}")
        lines += [f"To: {person.get('email') or '(no address)'}", f"Subject: {text['subject']}", "", text["body"], ""]
    lines.append("Nothing was sent.")
    _out(args, drafts, "\n".join(lines))
    return 0


def _set_outreach(args: argparse.Namespace, status: str) -> int:
    conn = db.connect()
    job = _job_or_exit(conn, args.job)
    person = _person_or_exit(conn, args.person)
    follow_up = track.record_outreach(conn, job, person, status, channel=args.channel,
                                      follow_up_days=getattr(args, "follow_up", track.FOLLOW_UP_DAYS))
    extra = f" Follow-up due {follow_up}." if follow_up else ""
    _out(args, {"job": job["id"], "person": person["id"], "status": status, "follow_up_on": follow_up},
         f"Marked {status}: {person['full_name']} about #{job['id']} {job['title']}.{extra}")
    return 0


def cmd_sent(args: argparse.Namespace) -> int:
    return _set_outreach(args, "sent")


def cmd_outcome(args: argparse.Namespace) -> int:
    return _set_outreach(args, args.result)


def cmd_outreach(args: argparse.Namespace) -> int:
    conn = db.connect()
    # The list leaves out each draft's text; `seek draft <job> <person>` prints it.
    keep = ("id", "status", "channel", "follow_up_on", "updated_at", "job_id", "person_id", "full_name", "email",
            "company", "sent_via")
    found = [dict({key: row[key] for key in keep}, title=row["job_title"]) for row in track.list_outreach(conn)]
    lines = [f"{r['status']:<9} {r['updated_at'][:10]}  #{r['job_id']} {clip(r['title'] or '', 34):<34} "
             f"{clip(r['company'], 20):<20} {r['full_name']} <{r['email'] or 'no address'}>"
             + (f"  follow up {r['follow_up_on']}" if r["follow_up_on"] and r["status"] == "sent" else "")
             + ("  (sent from the page)" if r["sent_via"] == "gmail" and r["status"] != "drafted" else "")
             for r in found]
    _out(args, found, "\n".join(lines) if lines else "No outreach logged yet.")
    return 0


def cmd_track(args: argparse.Namespace) -> int:
    conn = db.connect()
    changed = []
    for ref in args.jobs:
        job = _job_or_exit(conn, ref)
        track.set_status(conn, job, args.status, args.note)
        changed.append(job["id"])
    _out(args, {"jobs": changed, "status": args.status}, f"Set {len(changed)} posting(s) to '{args.status}'.")
    return 0


def cmd_picks(args: argparse.Namespace) -> int:
    conn = db.connect()
    if args.action == "review":
        found = picks.review(conn)
        _out(args, found, "\n".join(picks.review_lines(found)))
        return 0
    if args.action == "set":
        if not args.file:
            raise SystemExit("usage: seek picks set --file picks.json   (use - for standard input)")
        try:
            raw = facts_mod.parse_file(sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8"))
        except (OSError, ValueError) as err:
            raise SystemExit(f"Could not read {args.file}: {err}")
        clean, problems = picks.validate(conn, raw)
        if problems:
            raise SystemExit("Nothing was stored. Fix these and run it again:\n" + "\n".join(f"  - {p}" for p in problems))
        picks.save(conn, clean)
    _out(args, picks.current(conn), "\n".join(picks.lines(conn)))
    return 0


def _parsed(company: Dict[str, Any]) -> Dict[str, Any]:
    """A company row with its assessment as an object, not a string of JSON."""
    return dict(company, assessment=json.loads(company["assessment"]) if company.get("assessment") else None)


def cmd_company(args: argparse.Namespace) -> int:
    conn = db.connect()
    if args.action == "research":
        prof = profile_mod.load()
        found = quality.to_research(conn, prof, limit=args.limit, fresh_days=args.fresh_days)
        lines = [f"{clip(r['company'], 26):<26} {r['best_posting']:>3} now, could be {r['could_be']:>3}   {r['coverage']:>4.0%} known   "
                 f"missing: {', '.join(r['unknown']).lower() or 'depth'}"
                 + (f"   (last researched {r['last_researched']})" if r["last_researched"] else "") for r in found]
        text = "\n".join(lines) if lines else "Nothing needs research: every company near the top is known or was researched lately."
        _out(args, found, text)
        return 0
    if args.action == "refresh":
        prof = profile_mod.load()
        directory = facts_mod.gather_directory(conn)
        boards = facts_mod.record_boards(conn)
        changed = pipeline.rescore(conn, prof)
        _out(args, {"directory": directory, "boards": boards, "rescored": changed},
             f"Read {directory['read']} YC directory entries ({directory['unmatched']} were another company with the same "
             f"name and were cleared) and {boards} board counts. {changed} posting(s) re-scored.")
        return 0
    if not args.company:
        raise SystemExit(f"usage: seek company {args.action} <company>")
    found = db.find_company(conn, args.company)
    if found is None:
        raise SystemExit(f"No company matching '{args.company}'.")
    if args.action == "set-domain":
        if not args.value:
            raise SystemExit("usage: seek company set-domain <company> <domain>")
        company_mod.set_domain(conn, found, args.value)
        found = db.get_company(conn, found["id"])
        _out(args, _parsed(found), f"{found['name']}: email domain set to {found['domain']}.")
        return 0
    if args.action in ("facts", "drop-fact"):
        if args.action == "facts":
            if not args.file:
                raise SystemExit('usage: seek company facts "<company>" --file facts.json   (use - for standard input)')
            try:
                raw = facts_mod.parse_file(sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8"))
            except (OSError, ValueError) as err:
                raise SystemExit(f"Could not read {args.file}: {err}")
            clean, problems = facts_mod.validate(raw, found)
            if problems:
                raise SystemExit("Nothing was stored. Fix these and run it again:\n" + "\n".join(f"  - {p}" for p in problems))
            facts_mod.add_researched(conn, found["id"], clean)
            done = f"Stored {len(clean)} fact(s) about {found['name']}."
        else:
            if not (args.value or "").isdigit() or not facts_mod.remove(conn, found["id"], int(args.value)):
                raise SystemExit("usage: seek company drop-fact <company> <fact id>   (ids of researched facts are in: seek company show)")
            done = f"Dropped fact #{args.value} about {found['name']}."
        pipeline.rescore(conn, profile_mod.load(), found["id"])
        found = _parsed(db.get_company(conn, found["id"]))
        _out(args, {"company": found["name"], "assessment": found["assessment"]},
             f"{done}\n{report.assessment_line(found['assessment'])}\n{found['assessment']['verdict']}")
        return 0
    people = db.people_for_company(conn, found["id"])
    found = _parsed(found)
    stored = facts_mod.for_company(conn, found["id"])
    researched = [f for f in stored if f["origin"] == "research"]
    lines = [f"{found['name']}  (#{found['id']})"] + report.assessment_lines(found["assessment"])
    if researched:
        lines += ["", "Researched facts:"]
        lines += [f"  #{f['id']:<5} {f['metric']:<16} {f['fact_date'] or 'undated':<10}  {clip(f['text'], 110)}" for f in researched]
    lines += ["", f"domain: {found.get('domain') or 'not resolved'} (source: {found.get('domain_source') or 'none'})",
              f"mail: {found.get('mx_provider') or 'not checked'} · pattern: {found.get('email_pattern') or 'unknown'} "
              f"· accepts all: {'unknown' if found.get('accept_all') is None else bool(found['accept_all'])}",
              "", "People:"] + _people_lines(people)
    _out(args, {"company": found, "people": people, "facts": stored,
                "history": facts_mod.history_for(conn, found["id"])}, "\n".join(lines))
    return 0


def cmd_boards(args: argparse.Namespace) -> int:
    conn = db.connect()
    if args.action == "list":
        found = db.rows(conn, "SELECT * FROM boards ORDER BY company_name")
        lines = [f"{'on ' if b['enabled'] else 'off'} {clip(b['company_name'], 26):<26} {b['ats']}:{clip(b['token'], 24):<24} "
                 f"{b['last_count'] if b['last_count'] is not None else '-':>5} jobs  last scan {b['last_scan'] or 'never'}"
                 + ("  (found through a VC board)" if b.get("origin") == "vc" else "")
                 for b in found]
        _out(args, found, "\n".join(lines) if lines else "No boards watched. Add some with: seek boards seed")
        return 0
    if args.action == "seed":
        done = install_mod.seed(conn, "boards")
        _out(args, done, f"Added {done['added']} board(s) from the starter list of {done['total']}.")
        return 0
    if not args.name:
        raise SystemExit(f"usage: seek boards {args.action} <company>")
    if args.action == "detect":
        found = ats.detect(args.name)
        text = "\n".join(f"{b['ats']}:{b['token']}  {b['jobs']} jobs  ({b['company_name']})" for b in found) or \
            f"No public board found for '{args.name}' on Greenhouse, Lever, Ashby or Workable."
        _out(args, found, text)
        return 0
    if args.action == "add":
        if args.ats and args.token:
            boards = [{"ats": args.ats, "token": args.token}]
            try:
                ats.list_jobs(args.ats, args.token)
            except (ats.BoardNotFound, http.NetError) as err:
                raise SystemExit(f"That board did not answer: {err}")
        else:
            boards = ats.detect(args.name)[:1]
            if not boards:
                raise SystemExit(f"No public board found for '{args.name}'. Give --ats and --token if you know them.")
        board = boards[0]
        conn.execute("INSERT OR REPLACE INTO boards (ats, token, company_name, domain, enabled, origin) "
                     "VALUES (?, ?, ?, ?, 1, 'manual')", (board["ats"], board["token"], args.name, args.domain))
        conn.commit()
        _out(args, board, f"Watching {args.name} on {board['ats']}:{board['token']}. It is read on the next scan.")
        return 0
    if args.action == "remove":
        gone = db.rows(conn, "SELECT ats, token FROM boards WHERE company_name = ? OR token = ?", (args.name, args.name))
        conn.execute("DELETE FROM boards WHERE company_name = ? OR token = ?", (args.name, args.name))
        # Remember the choice, so a VC scan does not add the same board back.
        removed = set(json.loads(db.kv_get(conn, "boards_removed", "[]") or "[]"))
        removed.update(f"{b['ats']}:{b['token'].lower()}" for b in gone)
        db.kv_set(conn, "boards_removed", json.dumps(sorted(removed)))
        conn.commit()
        _out(args, {"removed": len(gone)}, f"Removed {len(gone)} board(s).")
        return 0
    return 2


def cmd_vcs(args: argparse.Namespace) -> int:
    conn = db.connect()
    if args.action == "list":
        found = db.rows(conn, "SELECT * FROM vc_boards ORDER BY name")
        lines = [f"{'on ' if b['enabled'] else 'off'} {clip(b['name'], 30):<30} {b['platform']:<9} {clip(b['host'], 34):<34} "
                 f"{b['last_count'] if b['last_count'] is not None else '-':>5} read  last scan {b['last_scan'] or 'never'}"
                 for b in found]
        _out(args, found, "\n".join(lines) if lines else "No VC boards watched. Add the starter list with: seek vcs seed")
        return 0
    if args.action == "seed":
        done = install_mod.seed(conn, "vc_boards")
        _out(args, done, f"Added {done['added']} VC board(s) from the starter list of {done['total']}. "
                         "They are read on the next scan.")
        return 0
    if not args.name:
        raise SystemExit(f"usage: seek vcs {args.action} <board host or name>")
    if args.action in ("detect", "add"):
        try:
            board = vc.detect(args.name)
        except (vc.NotABoard, http.NetError) as err:
            raise SystemExit(str(err))
        if args.label:
            board["name"] = args.label
        if args.action == "detect":
            count = f", {board['postings']} postings" if board.get("postings") is not None else ""
            _out(args, board, f"{board['name']}: {board['platform']} board at {board['host']}{count}")
            return 0
        conn.execute("INSERT OR REPLACE INTO vc_boards (platform, host, board_id, name, enabled) VALUES (?, ?, ?, ?, 1)",
                     (board["platform"], board["host"], board["board_id"], board["name"]))
        conn.commit()
        _out(args, board, f"Watching {board['name']} ({board['platform']} board at {board['host']}). It is read on the next scan.")
        return 0
    if args.action == "remove":
        cur = conn.execute("DELETE FROM vc_boards WHERE name = ? OR host = ?", (args.name, args.name))
        conn.commit()
        _out(args, {"removed": cur.rowcount}, f"Removed {cur.rowcount} VC board(s).")
        return 0
    return 2


def cmd_digest(args: argparse.Namespace) -> int:
    conn = db.connect()
    prof = profile_mod.load()
    text = report.digest(conn, prof, since_days=None if args.all else args.since, limit=args.limit)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


def cmd_ledger(args: argparse.Namespace) -> int:
    conn = db.connect()
    since = (now() - timedelta(days=args.days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    found = db.rows(conn, "SELECT * FROM ledger WHERE ts >= ? ORDER BY id", (since,))
    totals: Dict[str, float] = {}
    for row in found:
        totals[row["provider"]] = totals.get(row["provider"], 0) + row["credits"]
    lines = report.ledger_table(found)
    lines += ["", "Credits by provider: " + (", ".join(f"{k} {v:g}" for k, v in totals.items()) or "none")]
    _out(args, {"rows": found, "totals": totals}, "\n".join(lines))
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    if args.export:
        path = ui.export(args.export)
        print(f"Wrote {path}. It holds your profile and contacts; keep it on this machine.")
        return 0
    return ui.serve(port=args.port, open_browser=not args.no_open)


def cmd_offer(args: argparse.Namespace) -> int:
    conn = db.connect()
    action, rest = args.action, args.values

    def number(value: str) -> int:
        if not (value.isascii() and value.isdigit()):
            raise ValueError(f"'{value}' is not an offer's number. See them with: seek offer")
        return int(value)

    try:
        if action == "list" and not rest:
            found = offers.every(conn)
            _out(args, found, offers.text(found))
            return 0
        if action == "add" and len(rest) == 1:
            path = Path(rest[0]).expanduser()
            offer = offers.get(conn, offers.add_letter(conn, path.name, path.read_bytes()))
            _out(args, offer, f"Kept a copy of the letter as offer #{offer['id']}. Your agent reads it at:\n{offer['letter_path']}\n"
                              f"and records the terms with: seek offer save {offer['id']} <file.json>")
            return 0
        if action == "save" and len(rest) == 2:
            fields = json.loads(sys.stdin.read() if rest[1] == "-" else Path(rest[1]).read_text(encoding="utf-8"))
            if not isinstance(fields, dict):
                raise ValueError("the file must hold one JSON object")
            offer_id = offers.save(conn, None if rest[0] == "new" else number(rest[0]), fields)
        elif action == "set" and len(rest) == 3:
            offer_id = offers.save(conn, number(rest[0]), {rest[1]: rest[2]})
        elif action == "remove" and len(rest) == 1:
            offers.remove(conn, number(rest[0]))
            _out(args, {"removed": number(rest[0])}, f"Offer #{rest[0]} is gone, with seek's copy of its letter.")
            return 0
        else:
            raise ValueError("usage: seek offer | add <letter.pdf> | save <number or new> <file.json or -> | "
                             "set <number> <field> <value> | remove <number>")
    except (ValueError, OSError) as err:
        raise SystemExit(f"Nothing changed: {err}")
    offer = offers.get(conn, offer_id)
    _out(args, offer, offers.text([offer]))
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    if getattr(args, "stop", False):
        stopped = live.stop()
        _out(args, {"stopped": stopped}, "The page is stopped." if stopped else "The page was not running.")
        return 0
    install_mod.first_seed(db.connect())
    try:
        result = live.open_page(always=sys.stdout.isatty())
    except OSError as err:
        raise SystemExit(f"Could not open the page: {err}")
    _out(args, result, live.open_text(result))
    return 0


def cmd_autostart(args: argparse.Namespace) -> int:
    try:
        if args.state == "on":
            result = autostart.turn_on()
            text = f"On. Your page will be there each time you log in: {result['url']}\nBookmark it. Turn this off with: seek autostart off"
        elif args.state == "off":
            result = {"on": False, "was_set": autostart.turn_off()}
            text = "Off. A page that is open now keeps running; seek open --stop ends it." if result["was_set"] else "It was already off."
        else:
            result = autostart.status()
            text = (f"On. At login it opens {result['command']}" if result["on"]
                    else "Off in System Settings, under Login Items. Turn it on with: seek autostart on" if result["blocked"]
                    else "Off. Turn it on with: seek autostart on")
    except (ValueError, OSError) as err:
        raise SystemExit(f"Nothing changed: {err}")
    _out(args, result, text)
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    if args.stop:
        print(f"Stopped {demo.stop()} demo page(s).")
        return 0
    known = demo.people()
    if args.who not in known:
        print("See seek at work with an invented person and invented companies. Nothing real is read, stored or sent.\n")
        print("\n".join(f"  seek demo {key:<7} {line}" for key, line in known.items()))
        print("\n--step waits for Enter before each scene. Stop the page with: seek demo --stop")
        return 0 if args.who is None else 2
    demo.play(args.who, step=args.step)
    return 0


# --- parser ------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--json", action="store_true", help="print machine-readable JSON")
    paid = argparse.ArgumentParser(add_help=False)
    paid.add_argument("--free", action="store_true", help="use free sources only; never spend provider credits")

    parser = argparse.ArgumentParser(
        prog="seek", description="Find startup jobs, the people behind them, and a verified way to reach them.")
    parser.add_argument("--version", action="version", version=f"seek {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    def add(name: str, func, help_text: str, parents=(shared,)):
        cmd = sub.add_parser(name, help=help_text, description=help_text, parents=list(parents))
        cmd.set_defaults(func=func)
        return cmd

    add("doctor", cmd_doctor, "check the setup: profile, network, mail port and provider keys")
    cmd = add("install", cmd_install, "add seek's skills to the coding agents on this machine, or take them out")
    cmd.add_argument("agents", nargs="*", metavar="agent",
                     help="which ones (default: every agent found): " + ", ".join(install_mod.BY_KEY))
    cmd.add_argument("--dir", metavar="FOLDER", help="a skills folder of any other agent")
    cmd.add_argument("--list", action="store_true", help="show the agents seek knows and which have it")
    cmd.add_argument("--remove", action="store_true", help="take the skills and the command out; keeps your data")
    cmd.add_argument("--no-start", action="store_true", help="do not open the page or offer to start an agent")
    cmd = add("open", cmd_open, "open your page in the browser; the same as `seek` on its own")
    cmd.add_argument("--stop", action="store_true", help="stop the page's server, which otherwise keeps running")
    cmd = add("autostart", cmd_autostart, "have your page running each time you log in to your Mac, or stop that")
    cmd.add_argument("state", nargs="?", choices=("on", "off"), help="leave out to see which it is")
    cmd = add("demo", cmd_demo, "watch seek work for an invented person: setup, matches, a first draft")
    cmd.add_argument("who", nargs="?", help="which person; leave out to list them")
    cmd.add_argument("--step", action="store_true", help="wait for Enter before each scene")
    cmd.add_argument("--stop", action="store_true", help="stop the demo's page")
    add("setup", cmd_setup, "watch the starter sources, then show what is left to set up")
    cmd = add("profile", cmd_profile, "show the profile, check what it is missing, or change it")
    cmd.add_argument("action", nargs="?", default="show",
                     choices=("show", "check", "summary", "merge", "set", "answer", "init"),
                     help="show (default) | check: what is missing, with the question to ask | summary | "
                          "merge <file.json or ->: lay new sections over the profile | set <field.path> <value> | "
                          "answer \"<question>\" \"<answer>\": keep something said in conversation | init")
    cmd.add_argument("values", nargs="*")
    cmd.add_argument("--no-rescore", action="store_true", help="do not re-score postings after a change to targets")

    cmd = add("offer", cmd_offer, "offers you already hold, for your agent to weigh other jobs against; kept private")
    cmd.add_argument("action", nargs="?", default="list", choices=("list", "add", "save", "set", "remove"),
                     help="list (default) | add <letter.pdf>: keep a copy for your agent to read | save <number or new> "
                          "<file.json or ->: record terms | set <number> <field> <value> | remove <number>")
    cmd.add_argument("values", nargs="*", help="fields, all optional: " + ", ".join(offers.FIELDS))

    cmd = add("scan", cmd_scan, "read job sources, score them against the profile and store the matches")
    cmd.add_argument("--sources", default=",".join(scan.ALL_SOURCES), help="comma list: yc,hn,simplify,vc,boards")
    cmd.add_argument("--yc-limit", type=int, default=250, help="how many YC companies to read, best fit first (0 = all)")
    cmd.add_argument("--max-age", type=int, default=45, help="ignore list entries older than this many days")
    cmd.add_argument("--limit", type=int, default=25, help="how many new matches to print")
    cmd.add_argument("--quiet", action="store_true", help="no progress lines")

    add("rescore", cmd_rescore, "re-score stored postings after editing the profile")

    cmd = add("jobs", cmd_jobs, "list stored postings by company, best match first")
    cmd.add_argument("--status", choices=db.JOB_STATUSES)
    cmd.add_argument("--min-score", type=int, help="default: targets.min_score from the profile")
    cmd.add_argument("--since", type=float, metavar="DAYS", help="only postings first seen in the last DAYS")
    cmd.add_argument("--source")
    cmd.add_argument("--company")
    cmd.add_argument("--closed", action="store_true", help="include postings that have closed")
    cmd.add_argument("--limit", type=int, default=30, help="how many companies (postings with --flat)")
    cmd.add_argument("--roles", type=int, default=3, metavar="N",
                     help="roles shown under each company; 0 for all (default 3, all with --company)")
    cmd.add_argument("--flat", action="store_true", help="one line per posting, not grouped by company")

    cmd = add("show", cmd_show, "show one posting with its people and outreach")
    cmd.add_argument("job")
    cmd.add_argument("--brief", action="store_true", help="leave out the description")
    cmd.add_argument("--chars", type=int, default=3000, help="how much of the description to print")

    cmd = add("add", cmd_add, "add one posting by URL, or by hand with --company and --title")
    cmd.add_argument("url", nargs="?")
    cmd.add_argument("--company")
    cmd.add_argument("--title")
    cmd.add_argument("--domain", help="the company's email domain, if you know it")
    cmd.add_argument("--location")

    cmd = add("reach", cmd_reach, "work one posting end to end: people, addresses, drafts", parents=(shared, paid))
    cmd.add_argument("job", help="job id or posting URL")
    cmd.add_argument("--count", type=int, default=2, help="how many people to look up addresses for")
    cmd.add_argument("--no-files", action="store_true", help="skip writing the run folder")
    cmd.add_argument("--quiet", action="store_true")

    cmd = add("people", cmd_people, "find the recruiter, hiring manager and founders for a posting", parents=(shared, paid))
    cmd.add_argument("job")
    cmd.add_argument("--quiet", action="store_true")

    cmd = add("add-person", cmd_add_person, "add a contact you found yourself to a posting")
    cmd.add_argument("job")
    cmd.add_argument("--name", required=True)
    cmd.add_argument("--title", default="")
    cmd.add_argument("--role", choices=db.PERSON_ROLES, help=PERSON_ROLE_HELP)
    cmd.add_argument("--email")
    cmd.add_argument("--confirmed", action="store_true", help="the address is known good (they gave it or published it)")
    cmd.add_argument("--linkedin")

    cmd = add("email", cmd_email, "find and check one person's work address", parents=(shared, paid))
    cmd.add_argument("person", help="person id")
    cmd.add_argument("--quiet", action="store_true")

    cmd = add("verify", cmd_verify, "check an address you already have", parents=(shared, paid))
    cmd.add_argument("email")

    cmd = add("context", cmd_context, "print everything needed to write a draft for a posting, as JSON", parents=())
    cmd.add_argument("job")

    cmd = add("draft", cmd_draft, "print drafts for a posting, or save a rewritten one")
    cmd.add_argument("job")
    cmd.add_argument("person", nargs="?")
    cmd.add_argument("--subject")
    cmd.add_argument("--body")
    cmd.add_argument("--body-file")

    cmd = add("sent", cmd_sent, "record that you sent a message; moves the posting to 'reached'")
    cmd.add_argument("job")
    cmd.add_argument("person")
    cmd.add_argument("--channel", default="email", choices=track.CHANNELS)
    cmd.add_argument("--follow-up", type=int, default=5, metavar="DAYS", help="remind after this many days")

    cmd = add("outcome", cmd_outcome, "record what happened to a sent message")
    cmd.add_argument("job")
    cmd.add_argument("person")
    cmd.add_argument("result", choices=("replied", "bounced", "no_reply"))
    cmd.add_argument("--channel", default="email", choices=track.CHANNELS)

    add("outreach", cmd_outreach, "list every draft and sent message")

    cmd = add("track", cmd_track, "set the status of one or more postings")
    cmd.add_argument("status", choices=db.JOB_STATUSES)
    cmd.add_argument("jobs", nargs="+")
    cmd.add_argument("--note")

    cmd = add("picks", cmd_picks, "the agent's own shortlist with its reasons, kept apart from the scores")
    cmd.add_argument("action", nargs="?", default="show", choices=("show", "set", "review"),
                     help="show: the current picks | set --file F: store a new list, best first | review: what the "
                          "operator did with past picks, against the score's own list, and the taste notes")
    cmd.add_argument("--file", help='JSON: {"picks": [{"job": id, "why": "...", "doubt": "..."}]}, or - for standard input')

    cmd = add("company", cmd_company, "show how good a company is and why, store facts about it, or correct its domain")
    cmd.add_argument("action", choices=("show", "research", "facts", "drop-fact", "refresh", "set-domain"),
                     help="show <company>: the assessment with its evidence, mail facts and people | research: which "
                          "companies most need looking up | facts <company> --file F: check and store sourced facts | "
                          "drop-fact <company> <id> | refresh: re-read the free sources for every company | "
                          "set-domain <company> <domain>")
    cmd.add_argument("company", nargs="?", help="name, id or domain")
    cmd.add_argument("value", nargs="?", help="the domain for set-domain, the fact id for drop-fact")
    cmd.add_argument("--file", help="JSON file of facts, or - for standard input")
    cmd.add_argument("--limit", type=int, default=20, help="how many companies research lists")
    cmd.add_argument("--fresh-days", type=int, default=60, help="research skips companies looked up within this many days")

    cmd = add("boards", cmd_boards, "manage the company job boards read on every scan")
    cmd.add_argument("action", choices=("list", "seed", "add", "remove", "detect"))
    cmd.add_argument("name", nargs="?")
    cmd.add_argument("--ats", choices=ats.ATS_NAMES)
    cmd.add_argument("--token")
    cmd.add_argument("--domain")

    cmd = add("vcs", cmd_vcs, "manage the venture-capital portfolio job boards read on every scan")
    cmd.add_argument("action", choices=("list", "seed", "add", "remove", "detect"))
    cmd.add_argument("name", nargs="?", help="board host such as jobs.accel.com (add, detect) or its name (remove)")
    cmd.add_argument("--label", help="display name for the investor, used in 'backed by ...'")

    cmd = add("digest", cmd_digest, "markdown digest of new matches and what is in progress", parents=())
    cmd.add_argument("--since", type=float, default=1, metavar="DAYS")
    cmd.add_argument("--all", action="store_true", help="every unreviewed match, whatever its age")
    cmd.add_argument("--limit", type=int, default=25)
    cmd.add_argument("--out", help="also write the digest to this file")

    cmd = add("ledger", cmd_ledger, "provider calls and credits spent")
    cmd.add_argument("--days", type=int, default=30)

    cmd = add("ui", cmd_ui, "open the local page: pipeline, outreach, matches and profile", parents=())
    cmd.add_argument("--port", type=int, default=ui.DEFAULT_PORT, help=f"default {ui.DEFAULT_PORT}; this machine only")
    cmd.add_argument("--no-open", action="store_true", help="do not open a browser")
    cmd.add_argument("--export", metavar="FILE", help="write a read-only snapshot to FILE instead of serving")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        if sys.stdout.isatty():
            args.func = cmd_open        # `seek` on its own, typed by a person
        else:
            parser.print_help()
            return 2
    config.load_env()
    try:
        return int(args.func(args) or 0)
    except http.NetError as err:
        print(f"Network error: {err}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
