"""The local page: one HTML file that shows the pipeline, the outreach log, the matches and the profile.

`seek ui` serves it on 127.0.0.1. It records a posting's status and what happened to a message
(through seek/track.py), saves an edited draft, and, once the operator has linked their Gmail
account, sends one draft per press of Send (through seek/sending.py, which holds the rules a
message must pass). Settings turns starting at login on and off (seek/autostart.py). `seek ui --export FILE` writes the same page as a read-only snapshot. The
profile is shown, not edited. An offer letter dropped on the page is kept in data/offers/ for the
operator's agent to read (seek/offers.py); the page never reads it and is not told an offer's amounts
until the operator asks to see them.

The page holds personal data, so the server:
  - listens on the loopback address only,
  - answers only requests addressed to 127.0.0.1 or localhost (a page on another site cannot
    reach it by pointing a hostname at this machine),
  - takes changes only with a token that is written into the page it served.
Every string from a posting is untrusted. The page builds its elements with textContent and
never assembles HTML from data; ui.html explains the same rule on its side.
"""
from __future__ import annotations

import base64
import functools
import hmac
import html
import json
import os
import secrets
import socketserver
import sqlite3
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from contextlib import closing
from typing import Any, Dict, List, Optional, Tuple

from . import autostart, config, db, gmail, install, live, outreach as outreach_mod, profile as profile_mod, profile_doc
from . import offers, picks, report, sending, track
from .util import age_label, days_since, now_iso, today

DEFAULT_PORT = 8765
MATCH_LIMIT = 3000
FIRST_LOOK = 3         # companies with a match before the dashboard opens during a first scan
MAX_BODY = 64 * 1024
TEMPLATE = config.PACKAGE_DIR / "ui.html"
FONTS = (("Geist", "geist.woff2"), ("Geist Mono", "geist-mono.woff2"))   # seek/fonts, SIL Open Font License

_JOB_FIELDS = ("id", "company_id", "score", "status", "company", "title", "location", "source", "url",
               "salary", "equity", "active", "notes")
_COMPANY_FIELDS = ("one_liner", "team_size", "stage", "yc_batch", "website")
_PERSON_FIELDS = ("id", "full_name", "title", "role", "email", "email_status", "linkedin_url")
_PROFILE_FIELDS = ("name", "headline", "location", "graduation", "start_date", "work_authorization", "links",
                   "education", "experience", "projects", "skills", "preferences", "targets", "exclude", "pitch",
                   "answers", "sources", "updated_at")


def _list(value: Any) -> List[Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else []


def _job_view(job: Dict[str, Any]) -> Dict[str, Any]:
    """One posting. What is true of the whole company is left to `_company_view`, which is sent once."""
    view = {key: job.get(key) for key in _JOB_FIELDS}
    reasons = _list(job.get("reasons"))
    about_company = set(report.company_reasons(reasons))
    view["reasons"] = [reason for reason in reasons if reason not in about_company]
    view["other_sources"] = sorted(set(job.get("other_sources") or []) - {job.get("source")})
    view["posted"] = age_label(job.get("posted_at"))
    view["age_days"] = days_since(job.get("posted_at"))
    return view


def _assessment(job: Dict[str, Any], full: bool) -> Optional[Dict[str, Any]]:
    """The company's quality assessment. Without `full`, only the scores: the evidence is large."""
    value = job.get("assessment")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not isinstance(value, dict):
        return None
    if full:
        return value
    brief = {key: value.get(key) for key in ("score", "coverage", "verdict")}
    brief["parts"] = [{key: part.get(key) for key in ("key", "label", "score")} for part in value.get("parts") or []]
    return brief


def _company_view(job: Dict[str, Any], full: bool = False) -> Dict[str, Any]:
    view = {key: job.get(key) for key in _COMPANY_FIELDS}
    view.update(id=job.get("company_id"), name=job.get("company"), investors=_list(job.get("investors")),
                why=[r for r in report.company_reasons(_list(job.get("reasons"))) if not r.startswith("company:")], assessment=_assessment(job, full))
    return view


def _person_view(person: Dict[str, Any]) -> Dict[str, Any]:
    view = {key: person.get(key) for key in _PERSON_FIELDS}
    view["status_label"] = report.STATUS_LABEL.get(person.get("email_status"), person.get("email_status") or "none")
    return view


def state(conn: sqlite3.Connection, profile: Optional[Dict[str, Any]] = None, raw_profile: Optional[Dict[str, Any]] = None,
          match_limit: int = MATCH_LIMIT, full: bool = False) -> Dict[str, Any]:
    """What the lists show, as plain JSON. Descriptions and the evidence behind a company's scores are
    left out because they are large; the page asks for them with `detail` when one is opened. `full`
    keeps the evidence, for a snapshot that has no server to ask."""
    profile = profile_mod.load() if profile is None else profile
    raw_profile = profile_doc.read_raw() if raw_profile is None else raw_profile
    floor = int((profile.get("targets") or {}).get("min_score") or 55)

    fresh = report.collapse_duplicates(db.rows(
        conn, db.JOB_SELECT + " WHERE j.active = 1 AND j.status = 'new' AND j.score >= ? "
        "ORDER BY j.score DESC, j.first_seen DESC", (floor,)))
    matches = [_job_view(job) for job in fresh[:match_limit]]

    outreach = track.list_outreach(conn)
    for row in outreach:
        row["status_label"] = report.STATUS_LABEL.get(row.get("email_status"), row.get("email_status") or "none")

    # Postings the operator has acted on, plus any that a draft or a message is attached to.
    touched = sorted({row["job_id"] for row in outreach if row["job_id"]})
    marks = ",".join("?" * len(touched))
    pipeline_rows = db.rows(
        conn, db.JOB_SELECT + " WHERE j.status NOT IN ('new', 'skipped')"
        + (f" OR j.id IN ({marks})" if touched else "") + " ORDER BY j.score DESC, j.id DESC", touched)
    pipeline = []
    for job in pipeline_rows:
        view = _job_view(job)
        view["people"] = [_person_view(p) for p in db.people_for_job(conn, job["id"])]
        pipeline.append(view)

    agent_picks = picks.current(conn)
    picked_rows = [db.get_job(conn, pick["job_id"]) for pick in agent_picks["picks"]]
    for pick, job in zip(agent_picks["picks"], picked_rows):   # a pick may score below the floor, so it brings its role
        pick["job"] = _job_view(job)

    companies: Dict[int, Dict[str, Any]] = {}
    for job in fresh[:match_limit] + pipeline_rows + picked_rows:   # best posting first, so its reasons speak for the company
        if job["company_id"] not in companies:
            companies[job["company_id"]] = _company_view(job, full)

    counts = {status: 0 for status in db.JOB_STATUSES}
    for row in db.rows(conn, "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"):
        counts[row["status"]] = row["n"]
    setup, sample = _setup(conn, raw_profile, fresh), bool(db.kv_get(conn, "demo"))
    totals = db.one(conn, "SELECT COUNT(*) AS total, SUM(active) AS open FROM jobs") or {}

    return {
        "generated_at": now_iso(),
        "today": today(),
        "last_scan": db.kv_get(conn, "last_scan"),
        "scan": live.scanning(),
        "sample": sample,      # `seek demo`: the page says its data is invented
        "mark": mark(conn),
        "setup": setup,
        "tour": not (full or setup or sample or db.kv_get(conn, "tour_seen")),    # once, on the first dashboard
        "settings": None if full else _settings(),
        "min_score": floor,
        "statuses": list(db.JOB_STATUSES),
        "channels": list(track.CHANNELS),
        "counts": counts,
        "stored": {"total": totals.get("total") or 0, "open": totals.get("open") or 0},
        "companies": companies,
        "matches": matches,
        "matches_total": len(fresh),
        "picks": agent_picks,
        "pipeline": pipeline,
        "outreach": outreach,
        "mail": sending.status(conn),
        "offers": [] if full else offers.for_page(conn),      # a snapshot may be passed on, so it has none
        "profile": {key: raw_profile[key] for key in _PROFILE_FIELDS if raw_profile.get(key)},
        "profile_check": profile_doc.check(raw_profile),
    }


def _setup(conn: sqlite3.Connection, raw_profile: Dict[str, Any], fresh: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Until there is something to look at, the page shows the way there instead of an empty dashboard. A first
    scan goes on for minutes, so its first few companies are enough."""
    lacks = install.profile_lacks(raw_profile)
    if db.kv_get(conn, "last_scan") or (not lacks and len({job["company_id"] for job in fresh}) >= FIRST_LOOK):
        return None
    return {"say": install.START_PROMPT, "lacks": lacks}


def _settings() -> Dict[str, Any]:
    """What the Settings view shows that is kept nowhere else on the page. The profile is not among it."""
    found = autostart.status()
    return {"data_dir": str(config.data_dir()),
            "autostart": {"works_here": autostart.works_here(), "on": found["on"], "blocked": found["blocked"],
                          "other": found["command"] if found["on"] and found["command"] != str(live.COMMAND) else None}}


def mark(conn: sqlite3.Connection) -> str:
    """Changes when there is something new to show. Cheap, so an open page can ask every few seconds."""
    jobs = conn.execute("SELECT COUNT(*), SUM(score), MAX(status_at) FROM jobs").fetchone()
    rest = conn.execute("SELECT (SELECT COUNT(*) FROM outreach), (SELECT MAX(id) FROM picks), "
                        "(SELECT COUNT(*) || MAX(updated_at) FROM offers)").fetchone()
    try:
        written = config.profile_path().stat().st_mtime_ns
    except OSError:
        written = 0
    return "/".join(str(part) for part in (*jobs, *rest, db.kv_get(conn, "last_scan"), written))


def detail(conn: sqlite3.Connection, job_id: Optional[int] = None, company_id: Optional[int] = None) -> Dict[str, Any]:
    """One posting opened up (its text, its people), or one company; either way with the full assessment."""
    if job_id is not None:
        job = db.get_job(conn, job_id)
        if job is None:
            raise ValueError(f"there is no posting #{job_id}")
        view = _job_view(job)
        view["description"] = job.get("description") or ""
        view["people"] = [_person_view(p) for p in db.people_for_job(conn, job_id)]
        return {"job": view, "company": _company_view(job, full=True)}
    jobs = db.rows(conn, db.JOB_SELECT + " WHERE j.company_id = ? AND j.active = 1 ORDER BY j.score DESC, j.id DESC",
                   (company_id,))
    if not jobs:
        raise ValueError("that company has no open postings")
    return {"company": _company_view(jobs[0], full=True),
            "jobs": [_job_view(job) for job in report.collapse_duplicates(jobs) if job["score"] > 0]}


def _id(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{what} must be a positive whole number")
    return value


def _pair(conn: sqlite3.Connection, action: Dict[str, Any], job: Dict[str, Any]) -> Dict[str, Any]:
    person = db.one(conn, "SELECT * FROM people WHERE id = ?", (_id(action.get("person"), "person"),))
    if person is None:
        raise ValueError(f"there is no person #{action.get('person')}")
    if person["company_id"] != job["company_id"]:
        raise ValueError(f"{person['full_name']} is not at {job['company']}")
    return person


def apply(conn: sqlite3.Connection, action: Any, redirect_uri: str = "", sender_name: str = "") -> Dict[str, Any]:
    """Carry out one change asked for by the page. Returns {'message': what was done} and, when the
    operator has to be sent somewhere, {'go': url}.

    Raises ValueError with a message fit to show when the request does not make sense.
    """
    if not isinstance(action, dict):
        raise ValueError("the request is not an object")
    kind = action.get("kind")
    if kind == "gmail_link":
        try:
            return {"message": "Opening Google to connect your account.", "go": gmail.begin(redirect_uri)}
        except gmail.MailError as err:
            raise ValueError(str(err)) from err
    if kind == "gmail_unlink":
        gmail.unlink()
        return {"message": "Gmail is disconnected."}
    if kind == "offer_remove":
        offers.remove(conn, _id(action.get("offer"), "offer"))
        return {"message": "The offer is gone, with seek's copy of its letter."}
    if kind == "tour_seen":
        db.kv_set(conn, "tour_seen", now_iso())
        conn.commit()
        return {"message": "You can take the tour again from Settings."}
    if kind == "autostart":
        if not isinstance(action.get("on"), bool):
            raise ValueError("on must be true or false")
        if action["on"]:
            autostart.turn_on()
            return {"message": "On. Your page will be here each time you log in, so bookmark it."}
        autostart.turn_off()
        return {"message": "Off. This page keeps running until you restart."}
    return {"message": _apply_to_job(conn, kind, action, sender_name)}


def _apply_to_job(conn: sqlite3.Connection, kind: Any, action: Dict[str, Any], sender_name: str) -> str:
    job = db.get_job(conn, _id(action.get("job"), "job"))
    if job is None:
        raise ValueError(f"there is no posting #{action.get('job')}")
    if kind == "send":
        return sending.send_draft(conn, job, _pair(conn, action, job), action.get("subject"), action.get("body"),
                                  confirmed_to=action.get("to"), sender_name=sender_name)
    if kind == "draft":
        person = _pair(conn, action, job)
        subject, body = sending.clean_text(action.get("subject"), action.get("body"))
        if outreach_mod.save_draft(conn, job["id"], person["id"], subject, body) is None:
            raise ValueError("that message has already gone out, so its text can no longer be changed")
        conn.commit()
        return f"Draft to {person['full_name']} saved. Nothing was sent."
    if kind == "status":
        note = action.get("note")
        if note is not None and not isinstance(note, str):
            raise ValueError("note must be text")
        track.set_status(conn, job, str(action.get("status")), (note or "")[:500])
        return f"#{job['id']} {job['title']} is now '{action.get('status')}'."
    if kind == "outreach":
        person = _pair(conn, action, job)
        days = action.get("follow_up_days", track.FOLLOW_UP_DAYS)
        if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= 60:
            raise ValueError("follow_up_days must be between 0 and 60")
        status = str(action.get("status"))
        follow_up = track.record_outreach(conn, job, person, status, channel=str(action.get("channel") or "email"),
                                          follow_up_days=days)
        return (f"Marked {status}: {person['full_name']} about {job['title']}."
                + (f" Follow-up due {follow_up}." if follow_up else ""))
    raise ValueError(f"'{kind}' is not something this page can do")


@functools.lru_cache(maxsize=1)
def _font_faces() -> str:
    """The two typefaces, written into the page so it asks the network for nothing."""
    faces = []
    for family, name in FONTS:
        data = base64.b64encode((config.PACKAGE_DIR / "fonts" / name).read_bytes()).decode("ascii")
        faces.append(f'@font-face {{ font-family: "{family}"; font-weight: 100 900; font-display: block; '
                     f'src: url(data:font/woff2;base64,{data}) format("woff2"); }}')
    return "\n".join(faces)


def page(boot: Dict[str, Any], nonce: str = "") -> str:
    """The page with its data written in. With no nonce (an export) it carries its own content policy."""
    html = TEMPLATE.read_text(encoding="utf-8")
    # '<' never appears raw inside the script block, so no string in the data can close it.
    data = json.dumps(boot, default=str, separators=(",", ":")).replace("<", "\\u003c")
    data = data.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    policy = "" if nonce else (
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\'; '
        'style-src \'unsafe-inline\'; font-src data:; img-src data:; base-uri \'none\'; form-action \'none\'">')
    return (html.replace("<!--__POLICY__-->", policy, 1)
            .replace('nonce="__NONCE__"', f'nonce="{nonce}"' if nonce else "")
            .replace("/*__FONTS__*/", _font_faces(), 1)
            .replace("/*__BOOT__*/null", data, 1))


def export(path: str) -> str:
    """Write a read-only snapshot of the page. It contains the profile and every contact; keep it local."""
    with closing(db.connect()) as conn:
        text = page({"live": False, "state": state(conn, full=True)})
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


class _Handler(BaseHTTPRequestHandler):
    server_version = "seek"
    token = ""
    allowed_hosts: Tuple[str, ...] = ()
    db_path: Optional[str] = None
    stamp = 0                       # which version of the code this server runs
    seen: Optional[float] = None    # when an open page last asked for something

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the base class names it
        return

    def _send(self, code: int, body: bytes, content_type: str, nonce: str = "") -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if nonce:
            self.send_header("Content-Security-Policy",
                             f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; "
                             "connect-src 'self'; font-src data:; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: Dict[str, Any]) -> None:
        self._send(code, json.dumps(payload, default=str).encode("utf-8"), "application/json; charset=utf-8")

    def _local(self) -> bool:
        if (self.headers.get("Host") or "").lower() in self.allowed_hosts:
            return True
        self._json(403, {"ok": False, "error": "this page answers only on 127.0.0.1 or localhost"})
        return False

    def _linked_back(self, query: Dict[str, List[str]]) -> None:
        """Google sent the operator back here after the consent screen."""
        first = lambda key: (query.get(key) or [""])[0]
        try:
            if first("error"):
                raise gmail.MailError("Google reported: " + first("error").replace("_", " ")
                                      + ". Nothing was connected.")
            gmail.finish(first("state"), first("code"))
        except gmail.MailError as err:
            text = ("<!doctype html><meta charset=utf-8><title>seek</title><body style=\"font:16px system-ui;margin:48px\">"
                    f"<p>Gmail was not connected.</p><p>{html.escape(str(err))}</p><p><a href=\"/#outreach\">Back to seek</a></p>")
            self._send(400, text.encode("utf-8"), "text/html; charset=utf-8")
            return
        self.send_response(303)
        self.send_header("Location", "/#outreach")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802 - the base class names it
        if not self._local():
            return
        path, _, raw_query = self.path.partition("?")
        query = urllib.parse.parse_qs(raw_query)
        try:
            if path.startswith("/api/") and path != "/api/ping":
                type(self).seen = time.monotonic()
            if path == "/api/ping":
                seen = type(self).seen
                self._json(200, {"app": "seek", "pid": os.getpid(), "stamp": self.stamp,
                                 "seen": None if seen is None else round(time.monotonic() - seen, 1)})
            elif path == "/api/progress":
                with closing(db.connect(self.db_path)) as conn:
                    self._json(200, {"ok": True, "scan": live.scanning(), "mark": mark(conn)})
            elif path == "/" and ("state" in query or "code" in query or "error" in query):
                self._linked_back(query)
            elif path == "/":
                nonce = secrets.token_urlsafe(16)
                with closing(db.connect(self.db_path)) as conn:
                    text = page({"live": True, "token": self.token, "state": state(conn)}, nonce)
                self._send(200, text.encode("utf-8"), "text/html; charset=utf-8", nonce)
            elif path == "/api/state":
                with closing(db.connect(self.db_path)) as conn:
                    self._json(200, {"ok": True, "state": state(conn)})
            elif path in ("/api/job", "/api/company", "/api/offer"):
                number = (query.get("id") or [""])[0]
                if not (number.isascii() and number.isdigit() and len(number) < 16):
                    self._json(400, {"ok": False, "error": "id must be a whole number"})
                    return
                with closing(db.connect(self.db_path)) as conn:
                    try:
                        found = {"offer": offers.get(conn, int(number))} if path == "/api/offer" else detail(conn, **{"job_id" if path == "/api/job" else "company_id": int(number)})
                    except ValueError as err:
                        self._json(404, {"ok": False, "error": str(err)})
                        return
                self._json(200, dict(found, ok=True))
            else:
                self._json(404, {"ok": False, "error": "not found"})
        except (sqlite3.Error, ValueError, OSError) as err:
            self._json(500, {"ok": False, "error": str(err)})

    def do_POST(self) -> None:  # noqa: N802
        if not self._local():
            return
        letter = self.path == "/api/offers"         # the body is the PDF itself, not JSON
        if self.path != "/api/action" and not letter:
            self._json(404, {"ok": False, "error": "not found"})
            return
        origin = self.headers.get("Origin")
        if origin and origin.lower() not in tuple(f"http://{host}" for host in self.allowed_hosts):
            self._json(403, {"ok": False, "error": "request came from another site"})
            return
        if not hmac.compare_digest(self.headers.get("X-Seek-Token") or "", self.token):
            self._json(403, {"ok": False, "error": "This page is out of date. Reload it."})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 < length <= (offers.MAX_LETTER if letter else MAX_BODY):
            self._json(400, {"ok": False, "error": "request is empty or too large"})
            return
        try:
            sent = self.rfile.read(length)
            with closing(db.connect(self.db_path)) as conn:
                if letter:
                    offers.add_letter(conn, urllib.parse.unquote(self.headers.get("X-File-Name") or ""), sent)
                    self._json(200, {"ok": True, "message": "Letter kept. Now ask your agent to read it.", "state": state(conn)})
                    return
                action = json.loads(sent.decode("utf-8"))
                result = apply(conn, action, redirect_uri=f"http://{self.allowed_hosts[0]}",
                               sender_name=str(profile_doc.read_raw().get("name") or ""))
                self._json(200, dict(result, ok=True, state=state(conn)))
        except ValueError as err:
            self._json(400, {"ok": False, "error": str(err)})
        except (sqlite3.Error, OSError) as err:
            self._json(500, {"ok": False, "error": str(err)})


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self) -> None:
        """Without the base class's search for this machine's name. Nothing here uses the name, and where the
        resolver is slow (18 seconds on one Mac) the page does not answer until the search is over."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def make_server(port: int = DEFAULT_PORT, db_path: Optional[str] = None) -> Tuple[ThreadingHTTPServer, str]:
    """A server bound to the loopback address. Port 0 picks a free one. Returns (server, url)."""
    token = secrets.token_urlsafe(32)
    handler = type("Handler", (_Handler,), {"token": token, "db_path": db_path, "stamp": live.code_stamp(), "seen": None})
    server = _Server(("127.0.0.1", port), handler)
    bound = server.server_address[1]
    handler.allowed_hosts = (f"127.0.0.1:{bound}", f"localhost:{bound}")
    return server, f"http://127.0.0.1:{bound}/"


def serve(port: int = DEFAULT_PORT, open_browser: bool = True, announce=print) -> int:
    try:
        server, url = make_server(port)
    except OSError as err:
        found = live.running()
        announce(f"The page is already running at {found['url']}. To stop it: seek open --stop" if found else
                 f"Could not listen on port {port}: {err.strerror or err}. Try: seek ui --port {port + 1}")
        return 1
    live.announce_server(server.server_address[1])
    announce(f"seek is at {url}  (this machine only; Ctrl-C to stop)")
    if open_browser:
        try:
            webbrowser.open(url)
        except webbrowser.Error:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
