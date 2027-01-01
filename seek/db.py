"""SQLite store: companies, jobs, people, outreach, watched boards, company facts and a cost ledger.

One file at data/seek.db. Every table is plain enough to inspect with the sqlite3 CLI.
"""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Dict, Iterable, List, Optional

from . import config
from .util import company_key, now_iso, split_name

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY,
    key TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    domain TEXT,
    domain_source TEXT,
    website TEXT,
    yc_slug TEXT,
    yc_batch TEXT,
    team_size INTEGER,
    one_liner TEXT,
    linkedin_url TEXT,
    tags TEXT,
    email_pattern TEXT,
    pattern_source TEXT,
    accept_all INTEGER,
    mx_provider TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    uid TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    company_id INTEGER NOT NULL REFERENCES companies(id),
    title TEXT NOT NULL,
    url TEXT,
    apply_url TEXT,
    location TEXT,
    remote INTEGER,
    employment_type TEXT,
    level_hint TEXT,
    salary TEXT,
    equity TEXT,
    description TEXT,
    posted_at TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    score INTEGER NOT NULL DEFAULT 0,
    reasons TEXT,
    dedup_key TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    notes TEXT,
    extra TEXT
);
CREATE INDEX IF NOT EXISTS jobs_company ON jobs(company_id);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, score);
CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL REFERENCES companies(id),
    name_key TEXT NOT NULL,
    full_name TEXT NOT NULL,
    first_name TEXT,
    last_name TEXT,
    title TEXT,
    role TEXT NOT NULL DEFAULT 'team',
    linkedin_url TEXT,
    twitter_url TEXT,
    source TEXT,
    source_ref TEXT,
    email TEXT,
    email_status TEXT,
    email_source TEXT,
    verification_source TEXT,
    provider_has_email INTEGER,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(company_id, name_key)
);
CREATE TABLE IF NOT EXISTS job_people (
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    rank INTEGER NOT NULL DEFAULT 100,
    PRIMARY KEY (job_id, person_id)
);
CREATE TABLE IF NOT EXISTS outreach (
    id INTEGER PRIMARY KEY,
    job_id INTEGER REFERENCES jobs(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    channel TEXT NOT NULL DEFAULT 'email',
    status TEXT NOT NULL DEFAULT 'drafted',
    subject TEXT,
    body TEXT,
    follow_up_on TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(job_id, person_id, channel)
);
CREATE TABLE IF NOT EXISTS boards (
    id INTEGER PRIMARY KEY,
    ats TEXT NOT NULL,
    token TEXT NOT NULL,
    company_name TEXT NOT NULL,
    domain TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_scan TEXT,
    last_count INTEGER,
    UNIQUE(ats, token)
);
CREATE TABLE IF NOT EXISTS vc_boards (
    id INTEGER PRIMARY KEY,
    platform TEXT NOT NULL,
    host TEXT NOT NULL,
    board_id TEXT NOT NULL,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_scan TEXT,
    last_count INTEGER,
    UNIQUE(platform, host)
);
CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    provider TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    credits REAL NOT NULL DEFAULT 0,
    ok INTEGER NOT NULL DEFAULT 1,
    detail TEXT,
    job_id INTEGER
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS company_facts (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL REFERENCES companies(id),
    metric TEXT NOT NULL,
    value REAL,
    label TEXT,
    led INTEGER NOT NULL DEFAULT 0,
    text TEXT NOT NULL,
    url TEXT,
    job_id INTEGER REFERENCES jobs(id),
    fact_date TEXT,
    kind TEXT NOT NULL,
    origin TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS company_facts_company ON company_facts(company_id, metric);
CREATE TABLE IF NOT EXISTS company_history (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL REFERENCES companies(id),
    metric TEXT NOT NULL,
    source TEXT NOT NULL,
    seen_on TEXT NOT NULL,
    value REAL NOT NULL,
    UNIQUE(company_id, metric, source, seen_on)
);
CREATE TABLE IF NOT EXISTS picks (
    id INTEGER PRIMARY KEY,
    made_at TEXT NOT NULL,
    source TEXT NOT NULL,
    place INTEGER NOT NULL,
    company_id INTEGER NOT NULL REFERENCES companies(id),
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    score_place INTEGER,
    why TEXT,
    doubt TEXT
);
CREATE INDEX IF NOT EXISTS picks_run ON picks(source, made_at);
CREATE TABLE IF NOT EXISTS offers (
    id INTEGER PRIMARY KEY,
    company TEXT,
    role TEXT,
    level TEXT,
    location TEXT,
    start_date TEXT,
    deadline TEXT,
    base REAL,
    bonus REAL,
    sign_on REAL,
    equity TEXT,
    equity_value REAL,
    equity_years REAL,
    vesting TEXT,
    currency TEXT,
    status TEXT NOT NULL,
    notes TEXT,
    letter TEXT,
    letter_name TEXT,
    read_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

JOB_STATUSES = ("new", "shortlisted", "reached", "applied", "interviewing", "offer", "rejected", "skipped")
OUTREACH_STATUSES = ("drafted", "sent", "replied", "bounced", "no_reply")
PERSON_ROLES = ("recruiter", "hiring_manager", "founder", "team", "generic")

# Higher wins when two sources disagree about an address.
EMAIL_STATUS_RANK = {"verified": 5, "published": 4, "accept_all": 3, "guess": 2, "unknown": 1, "invalid": 0, None: -1, "": -1}


def connect(path: Optional[str] = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path or config.db_path()), timeout=30)
    conn.row_factory = sqlite3.Row
    for attempt in range(40):       # SQLite does not wait its turn for this one, so two first openings can collide
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            break
        except sqlite3.OperationalError as err:
            if "locked" not in str(err) or attempt == 39:
                raise
            time.sleep(0.05)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


# Columns added after the first release: (table, column, declaration).
_ADDED_COLUMNS = (
    ("companies", "investors", "TEXT"),   # JSON list of investor names, from VC job boards
    ("companies", "stage", "TEXT"),       # funding stage as the source reported it, e.g. 'seed'
    ("companies", "assessment", "TEXT"),  # JSON from quality.assess: how good the company is, and why
    ("jobs", "status_at", "TEXT"),        # when the operator last decided on it
    ("boards", "origin", "TEXT"),         # 'seed', 'manual' or 'vc' (found through a VC board)
    ("outreach", "sent_via", "TEXT"),     # 'gmail' when the page sent it; empty when the operator sent it elsewhere
    ("outreach", "sent_at", "TEXT"),
    ("outreach", "message_id", "TEXT"),   # the mail provider's id for a message the page sent
)


def _migrate(conn: sqlite3.Connection) -> None:
    for table, column, declaration in _ADDED_COLUMNS:
        have = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in have:
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
            except sqlite3.OperationalError as err:     # another process opened the new database first
                if "duplicate column" not in str(err):
                    raise
    conn.commit()


def row_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    return dict(row) if row is not None else None


def rows(conn: sqlite3.Connection, sql: str, args: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, tuple(args)).fetchall()]


def one(conn: sqlite3.Connection, sql: str, args: Iterable[Any] = ()) -> Optional[Dict[str, Any]]:
    return row_dict(conn.execute(sql, tuple(args)).fetchone())


# --- companies ---------------------------------------------------------------

_COMPANY_FIELDS = (
    "domain", "domain_source", "website", "yc_slug", "yc_batch", "team_size", "one_liner",
    "linkedin_url", "tags", "email_pattern", "pattern_source", "accept_all", "mx_provider", "stage",
)


def upsert_company(conn: sqlite3.Connection, name: str, **fields: Any) -> int:
    """Insert a company or fill in fields it is missing. Existing values are kept unless overwrite=True."""
    overwrite = bool(fields.pop("overwrite", False))
    key = company_key(name)
    if not key:
        raise ValueError(f"company name has no usable characters: {name!r}")
    if isinstance(fields.get("tags"), (list, tuple)):
        fields["tags"] = json.dumps(list(fields["tags"]))
    stamp = now_iso()
    existing = one(conn, "SELECT * FROM companies WHERE key = ?", (key,))
    if existing is None:
        cols = ["key", "name", "created_at", "updated_at"]
        vals: List[Any] = [key, name.strip(), stamp, stamp]
        for field in _COMPANY_FIELDS:
            if fields.get(field) not in (None, ""):
                cols.append(field)
                vals.append(fields[field])
        cur = conn.execute(
            f"INSERT INTO companies ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals
        )
        return int(cur.lastrowid)
    sets, vals = [], []
    for field in _COMPANY_FIELDS:
        value = fields.get(field)
        if value in (None, ""):
            continue
        if overwrite or existing.get(field) in (None, ""):
            if existing.get(field) != value:
                sets.append(f"{field} = ?")
                vals.append(value)
    if sets:
        sets.append("updated_at = ?")
        vals.extend([stamp, existing["id"]])
        conn.execute(f"UPDATE companies SET {', '.join(sets)} WHERE id = ?", vals)
    return int(existing["id"])


def add_investors(conn: sqlite3.Connection, company_id: int, names: Iterable[str]) -> List[str]:
    """Merge investor names into a company's list. Returns the list as stored."""
    row = one(conn, "SELECT investors FROM companies WHERE id = ?", (company_id,))
    current: List[str] = json.loads(row["investors"]) if row and row.get("investors") else []
    merged = list(current)
    for name in names:
        if name and name not in merged:
            merged.append(name)
    if merged != current:
        conn.execute("UPDATE companies SET investors = ? WHERE id = ?", (json.dumps(merged), company_id))
    return merged


def get_company(conn: sqlite3.Connection, company_id: int) -> Optional[Dict[str, Any]]:
    return one(conn, "SELECT * FROM companies WHERE id = ?", (company_id,))


def find_company(conn: sqlite3.Connection, ref: str) -> Optional[Dict[str, Any]]:
    """Look a company up by id, name or domain."""
    if ref.isdigit():
        found = get_company(conn, int(ref))
        if found:
            return found
    found = one(conn, "SELECT * FROM companies WHERE key = ?", (company_key(ref),))
    if found:
        return found
    return one(conn, "SELECT * FROM companies WHERE domain = ?", (ref.lower().strip(),))


# --- jobs --------------------------------------------------------------------

_JOB_FIELDS = (
    "title", "url", "apply_url", "location", "remote", "employment_type", "level_hint", "salary",
    "equity", "description", "posted_at", "score", "reasons", "dedup_key", "extra",
)


def upsert_job(conn: sqlite3.Connection, uid: str, source: str, company_id: int, **fields: Any) -> Dict[str, Any]:
    """Insert or refresh a posting. Returns {'id', 'created'}. Status and notes are never overwritten."""
    for key in ("reasons", "extra"):
        if isinstance(fields.get(key), (list, dict)):
            fields[key] = json.dumps(fields[key])
    if isinstance(fields.get("remote"), bool):
        fields["remote"] = int(fields["remote"])
    stamp = now_iso()
    existing = one(conn, "SELECT id, description FROM jobs WHERE uid = ?", (uid,))
    if existing is None:
        cols = ["uid", "source", "company_id", "first_seen", "last_seen"]
        vals: List[Any] = [uid, source, company_id, stamp, stamp]
        for field in _JOB_FIELDS:
            if fields.get(field) is not None:
                cols.append(field)
                vals.append(fields[field])
        if "title" not in cols:
            raise ValueError("a job needs a title")
        cur = conn.execute(f"INSERT INTO jobs ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)
        return {"id": int(cur.lastrowid), "created": True}
    sets, vals = ["last_seen = ?", "active = 1"], [stamp]
    for field in _JOB_FIELDS:
        value = fields.get(field)
        if value is None:
            continue
        if field == "description" and not value and existing.get("description"):
            continue
        sets.append(f"{field} = ?")
        vals.append(value)
    vals.append(existing["id"])
    conn.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE id = ?", vals)
    return {"id": int(existing["id"]), "created": False}


JOB_SELECT = """
SELECT j.*, c.name AS company, c.domain AS domain, c.yc_batch AS yc_batch, c.team_size AS team_size,
       c.one_liner AS one_liner, c.website AS website, c.investors AS investors, c.stage AS stage,
       c.assessment AS assessment
FROM jobs j JOIN companies c ON c.id = j.company_id
"""


def get_job(conn: sqlite3.Connection, job_id: int) -> Optional[Dict[str, Any]]:
    return one(conn, JOB_SELECT + " WHERE j.id = ?", (job_id,))


# --- people ------------------------------------------------------------------

def name_key(full_name: str) -> str:
    return company_key(full_name)


def upsert_person(conn: sqlite3.Connection, company_id: int, full_name: str, **fields: Any) -> int:
    """Insert a person or enrich the existing row. A better-ranked email status replaces a worse one."""
    full_name = " ".join((full_name or "").split())
    key = name_key(full_name)
    if not key:
        raise ValueError("a person needs a name")
    first, last = split_name(full_name)
    fields.setdefault("first_name", first)
    fields.setdefault("last_name", last)
    stamp = now_iso()
    existing = one(conn, "SELECT * FROM people WHERE company_id = ? AND name_key = ?", (company_id, key))
    plain = ("first_name", "last_name", "title", "linkedin_url", "twitter_url", "source", "source_ref", "notes",
             "provider_has_email")
    if existing is None:
        cols = ["company_id", "name_key", "full_name", "created_at", "updated_at"]
        vals: List[Any] = [company_id, key, full_name, stamp, stamp]
        for field in plain + ("role", "email", "email_status", "email_source", "verification_source"):
            if fields.get(field) not in (None, ""):
                cols.append(field)
                vals.append(fields[field])
        cur = conn.execute(f"INSERT INTO people ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)
        return int(cur.lastrowid)
    sets, vals = [], []
    for field in plain:
        value = fields.get(field)
        if value not in (None, "") and existing.get(field) in (None, ""):
            sets.append(f"{field} = ?")
            vals.append(value)
    # A specific role beats the generic 'team' default.
    role = fields.get("role")
    if role and role != existing.get("role") and existing.get("role") in (None, "", "team"):
        sets.append("role = ?")
        vals.append(role)
    if len(full_name) > len(existing.get("full_name") or ""):
        sets.append("full_name = ?")
        vals.append(full_name)
        for field in ("first_name", "last_name"):
            if fields.get(field):
                sets.append(f"{field} = ?")
                vals.append(fields[field])
    if fields.get("email"):
        new_rank = EMAIL_STATUS_RANK.get(fields.get("email_status"), 1)
        old_rank = EMAIL_STATUS_RANK.get(existing.get("email_status"), 1) if existing.get("email") else -1
        if new_rank > old_rank or (new_rank == old_rank and not existing.get("email")):
            for field in ("email", "email_status", "email_source", "verification_source"):
                sets.append(f"{field} = ?")
                vals.append(fields.get(field))
    if sets:
        sets.append("updated_at = ?")
        vals.extend([stamp, existing["id"]])
        conn.execute(f"UPDATE people SET {', '.join(sets)} WHERE id = ?", vals)
    return int(existing["id"])


def set_person_email(conn: sqlite3.Connection, person_id: int, email: Optional[str], status: str,
                     source: str, verification: str = "", notes: Optional[str] = None) -> None:
    """Write an email verdict unconditionally (used after the waterfall has decided)."""
    sets = "email = ?, email_status = ?, email_source = ?, verification_source = ?, updated_at = ?"
    vals: List[Any] = [email, status, source, verification, now_iso()]
    if notes is not None:
        sets += ", notes = ?"
        vals.append(notes)
    vals.append(person_id)
    conn.execute(f"UPDATE people SET {sets} WHERE id = ?", vals)


def rename_person(conn: sqlite3.Connection, person_id: int, full_name: str) -> int:
    """Give a previewed person their real name. If that name already exists at the company, merge into it.

    Returns the id of the row that now represents the person.
    """
    person = one(conn, "SELECT * FROM people WHERE id = ?", (person_id,))
    if person is None:
        raise ValueError(f"no person {person_id}")
    full_name = " ".join(full_name.split())
    key = name_key(full_name)
    if not key or key == person["name_key"]:
        return person_id
    first, last = split_name(full_name)
    clash = one(conn, "SELECT id FROM people WHERE company_id = ? AND name_key = ? AND id != ?",
                (person["company_id"], key, person_id))
    if clash is None:
        conn.execute(
            "UPDATE people SET full_name = ?, name_key = ?, first_name = ?, last_name = ?, updated_at = ? WHERE id = ?",
            (full_name, key, first, last, now_iso(), person_id),
        )
        return person_id
    keep = int(clash["id"])
    upsert_person(conn, person["company_id"], full_name, **{
        k: person[k] for k in ("title", "role", "linkedin_url", "twitter_url", "source", "source_ref", "email",
                               "email_status", "email_source", "verification_source", "provider_has_email")
        if person.get(k) not in (None, "")
    })
    for link in rows(conn, "SELECT job_id, rank FROM job_people WHERE person_id = ?", (person_id,)):
        link_person(conn, link["job_id"], keep, link["rank"])
    conn.execute("DELETE FROM job_people WHERE person_id = ?", (person_id,))
    conn.execute("UPDATE OR IGNORE outreach SET person_id = ? WHERE person_id = ?", (keep, person_id))
    conn.execute("DELETE FROM outreach WHERE person_id = ?", (person_id,))
    conn.execute("DELETE FROM people WHERE id = ?", (person_id,))
    return keep


def link_person(conn: sqlite3.Connection, job_id: int, person_id: int, rank: int = 100) -> None:
    conn.execute(
        "INSERT INTO job_people (job_id, person_id, rank) VALUES (?, ?, ?) "
        "ON CONFLICT(job_id, person_id) DO UPDATE SET rank = MIN(rank, excluded.rank)",
        (job_id, person_id, rank),
    )


def people_for_job(conn: sqlite3.Connection, job_id: int) -> List[Dict[str, Any]]:
    return rows(
        conn,
        "SELECT p.*, jp.rank AS rank FROM people p JOIN job_people jp ON jp.person_id = p.id "
        "WHERE jp.job_id = ? ORDER BY jp.rank, p.id",
        (job_id,),
    )


def people_for_company(conn: sqlite3.Connection, company_id: int) -> List[Dict[str, Any]]:
    return rows(conn, "SELECT * FROM people WHERE company_id = ? ORDER BY id", (company_id,))


# --- ledger and kv -----------------------------------------------------------

def ledger_add(conn: sqlite3.Connection, provider: str, endpoint: str, credits: float = 0,
               ok: bool = True, detail: str = "", job_id: Optional[int] = None) -> None:
    conn.execute(
        "INSERT INTO ledger (ts, provider, endpoint, credits, ok, detail, job_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (now_iso(), provider, endpoint, credits, int(ok), detail[:300], job_id),
    )


def credits_used_today(conn: sqlite3.Connection, provider: str) -> float:
    row = conn.execute(
        "SELECT COALESCE(SUM(credits), 0) FROM ledger WHERE provider = ? AND ts >= ?",
        (provider, now_iso()[:10]),
    ).fetchone()
    return float(row[0])


def kv_get(conn: sqlite3.Connection, key: str, default: Optional[str] = None) -> Optional[str]:
    row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def kv_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
