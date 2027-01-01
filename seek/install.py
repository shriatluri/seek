"""What is left to set up, and the starter lists a new checkout begins with."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from . import config, db, live, profile_doc

START_PROMPT = "Set up seek for me"
def profile_lacks(prof: Dict[str, Any]) -> List[str]:
    """What a first scan and a first draft cannot do without. Takes the profile as written: the
    defaults `profile.load` fills in would hide what was never asked."""
    targets = prof.get("targets") or {}
    return [what for what, there in (
        ("your name", prof.get("name")), ("the roles you want", targets.get("roles")),
        ("your level", targets.get("levels")), ("where you want to work", targets.get("locations")),
        ("work you are proud of", (prof.get("pitch") or {}).get("proof")),
    ) if not there]


def setup_steps(conn) -> List[Dict[str, Any]]:
    """Where first-time setup stands: each step, whether it is done, and how to do it."""
    def count(sql: str) -> int:
        return conn.execute(sql).fetchone()[0]

    prof = profile_doc.read_raw()
    lacks = profile_lacks(prof)
    complete = profile_doc.check(prof)["complete"]
    boards, firms = count("SELECT COUNT(*) FROM boards"), count("SELECT COUNT(*) FROM vc_boards")
    scan = live.scanning()
    return [
        {"step": "sources", "done": bool(boards and firms), "how": "seek setup",
         "detail": f"{boards} company boards and {firms} venture firms watched"},
        {"step": "profile", "done": not lacks, "how": "the build-profile skill",
         "detail": f"{complete}% complete" + (f"; still needs {', '.join(lacks)}" if lacks else "")},
        {"step": "scan", "done": bool(db.kv_get(conn, "last_scan")),
         "how": "nothing: a scan is running now" if scan else "seek scan",
         "detail": f"{count('SELECT COUNT(*) FROM jobs')} postings stored"},
    ]


def seed(conn, table: str) -> Dict[str, int]:
    """Add the starter list of company boards or of venture firms."""
    if table == "boards":
        rows = json.loads((config.PACKAGE_DIR / "boards_seed.json").read_text(encoding="utf-8"))
        sql = "INSERT OR IGNORE INTO boards (ats, token, company_name, domain, origin) VALUES (?, ?, ?, ?, 'seed')"
        values = [(r["ats"], r["token"], r["company"], r.get("domain")) for r in rows]
    else:
        rows = json.loads((config.PACKAGE_DIR / "vc_seed.json").read_text(encoding="utf-8"))
        sql = "INSERT OR IGNORE INTO vc_boards (platform, host, board_id, name) VALUES (?, ?, ?, ?)"
        values = [(r["platform"], r["host"], r["board_id"], r["name"]) for r in rows]
    added = sum(conn.execute(sql, row).rowcount for row in values)
    conn.commit()
    return {"added": added, "total": len(rows)}


def first_seed(conn) -> None:
    """Fill a watchlist only while it is empty, so a board someone removed does not come back."""
    for table in ("boards", "vc_boards"):
        if not conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]:
            seed(conn, table)
