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
