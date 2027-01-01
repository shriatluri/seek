"""Offers the operator already holds: the terms, the day to decide by, and the letter itself.

An offer is what every other job is weighed against, so the agent may read all of it. It is also
private, so three things are kept true here and by the callers: an offer changes no score, its
amounts reach the page only when the operator asks to see them, and `amounts_in` lets a draft that
repeats one be refused.

Every field is optional. seek cannot read a PDF: `add_letter` keeps a copy of it, and the operator's
agent reads that copy and records what it says with `save`.
"""
from __future__ import annotations

import math
import os
import re
import secrets
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import config, db
from .util import now_iso

STATUSES = ("open", "accepted", "declined", "expired")
MONEY = ("base", "bonus", "sign_on", "equity_value")
TEXT = ("company", "role", "level", "location", "equity", "vesting", "notes")
FIELDS = ("company", "role", "level", "location", "start_date", "deadline", "base", "bonus", "sign_on", "equity",
          "equity_value", "equity_years", "vesting", "currency", "status", "notes")
# What the page is sent with everything else. The rest it asks for, one offer at a time.
OPEN_FIELDS = ("id", "company", "role", "level", "location", "start_date", "deadline", "status", "letter_name",
               "read_at", "updated_at")
MAX_LETTER = 15 * 1024 * 1024
MAX_TEXT = 2000


def folder() -> Path:
    path = config.data_dir() / "offers"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _money(value: Any) -> float:
    """185000, "$185,000" and "185k" are the same amount."""
    if isinstance(value, str):
        found = re.fullmatch(r"[^\d\w.-]*([\d,]+(?:\.\d+)?)\s*([km]?)", value.strip().lower())
        if not found:
            raise ValueError(f"'{value}' is not an amount")
        value = float(found.group(1).replace(",", "") or "nan") * {"": 1, "k": 1e3, "m": 1e6}[found.group(2)]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value < 1e10:
        raise ValueError(f"'{value}' is not an amount")
    return float(value)


def _clean(field: str, value: Any) -> Any:
    if field in MONEY:
        return _money(value)
    if field == "equity_years":
        years = _money(value)
        if not 0 < years <= 20:
            raise ValueError("equity_years is the number of years the grant vests over, such as 4")
        return years
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    value = value.strip()
    if field in TEXT:
        if len(value) > MAX_TEXT:
            raise ValueError(f"{field} is longer than {MAX_TEXT} characters")
        return value if field == "notes" else " ".join(value.split())
    if field == "status":
        if value not in STATUSES:
            raise ValueError(f"'{value}' is not a status. Use one of: {', '.join(STATUSES)}")
    elif field == "currency":
        value = value.upper()
        if not re.fullmatch("[A-Z]{3}", value):
            raise ValueError("currency is three letters, such as USD")
    else:       # a date; a start may be known only to the month
        shape = "%Y-%m" if field == "start_date" and len(value) == 7 else "%Y-%m-%d"
        try:
            value = datetime.strptime(value, shape).strftime(shape)
        except ValueError:
            raise ValueError(f"{field} must be a date like 2027-01-31, not '{value}'")
    return value


def add_letter(conn: sqlite3.Connection, name: str, data: bytes) -> int:
    """Keep a copy of an offer letter, to be read later. Returns the offer's id."""
    if len(data) > MAX_LETTER:
        raise ValueError(f"that file is larger than {MAX_LETTER // 1024 // 1024} MB")
    if b"%PDF-" not in data[:1024]:
        raise ValueError("that is not a PDF. Save the letter as a PDF, or tell your agent the terms")
    shown = "".join(c for c in re.split(r"[/\\]", name)[-1] if c.isprintable()).strip()[:120] or "offer letter.pdf"
    for row in db.rows(conn, "SELECT id, letter FROM offers WHERE letter IS NOT NULL"):
        path = folder() / row["letter"]
        if path.is_file() and path.stat().st_size == len(data) and path.read_bytes() == data:
            return row["id"]                                        # the same letter dropped twice
    stored = secrets.token_hex(8) + ".pdf"                          # never the name it came with
    with os.fdopen(os.open(str(folder() / stored), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        out.write(data)
    stamp = now_iso()
    made = conn.execute("INSERT INTO offers (status, letter, letter_name, created_at, updated_at) VALUES ('open', ?, ?, ?, ?)",
                        (stored, shown, stamp, stamp))
    conn.commit()
    return int(made.lastrowid)


def save(conn: sqlite3.Connection, offer_id: Optional[int], fields: Dict[str, Any]) -> int:
    """Record terms, for a new offer when there is no id. An empty value clears a field. All or nothing."""
    unknown = sorted(set(fields) - set(FIELDS))
    if unknown:
        raise ValueError(f"an offer has no {', '.join(unknown)}. Fields: {', '.join(FIELDS)}")
    if not fields:
        raise ValueError("nothing to save")
    values = {key: None if value is None or value == "" else _clean(key, value) for key, value in fields.items()}
    if "status" in values and values["status"] is None:
        raise ValueError(f"status is one of: {', '.join(STATUSES)}")
    if offer_id is not None:
        get(conn, offer_id)
    stamp = now_iso()
    if offer_id is None:
        offer_id = int(conn.execute("INSERT INTO offers (status, created_at, updated_at) VALUES ('open', ?, ?)",
                                    (stamp, stamp)).lastrowid)
    values.update(updated_at=stamp, read_at=stamp)
    conn.execute(f"UPDATE offers SET {', '.join(key + ' = ?' for key in values)} WHERE id = ?", [*values.values(), offer_id])
    conn.commit()
    return offer_id


def _view(row: Dict[str, Any]) -> Dict[str, Any]:
    offer = dict(row)
    for key in (*MONEY, "equity_years"):
        if offer[key] is not None and offer[key] == int(offer[key]):
            offer[key] = int(offer[key])
    letter = offer.pop("letter")
    offer["letter_path"] = str(folder() / letter) if letter else None
    offer["first_year"] = first_year(offer)
    offer["days_left"] = None
    if offer["deadline"] and offer["status"] == "open":
        offer["days_left"] = (date.fromisoformat(offer["deadline"]) - date.today()).days
    return offer


def first_year(offer: Dict[str, Any]) -> Optional[int]:
    """About what a first year pays: base, bonus, sign-on and an even share of the equity. None without a base."""
    if offer.get("base") is None:
        return None
    grant, years = offer.get("equity_value"), offer.get("equity_years")
    return round(offer["base"] + (offer.get("bonus") or 0) + (offer.get("sign_on") or 0) + (grant / years if grant and years else 0))


def get(conn: sqlite3.Connection, offer_id: int) -> Dict[str, Any]:
    row = db.one(conn, "SELECT * FROM offers WHERE id = ?", (offer_id,))
    if row is None:
        raise ValueError(f"there is no offer #{offer_id}")
    return _view(row)


def every(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """All of them, the next one to decide on first."""
    return [_view(row) for row in db.rows(
        conn, "SELECT * FROM offers ORDER BY status != 'open', deadline IS NULL, deadline, id")]


def for_page(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """The same list without an amount in it, only whether there are any to show."""
    return [dict({key: offer[key] for key in (*OPEN_FIELDS, "days_left")},
                 terms=any(offer[key] is not None for key in (*MONEY, "equity", "vesting", "notes"))) for offer in every(conn)]


def remove(conn: sqlite3.Connection, offer_id: int) -> None:
    """Forget an offer and delete seek's copy of its letter. The file it was copied from is not touched."""
    path = get(conn, offer_id)["letter_path"]
    conn.execute("DELETE FROM offers WHERE id = ?", (offer_id,))
    conn.commit()
    if path and os.path.isfile(path):
        os.unlink(path)


_AMOUNT = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*([km])?\b", re.I)


def amounts_in(conn: sqlite3.Connection, text: str) -> List[str]:
    """The amounts from any offer that a text repeats, as the text writes them."""
    private = {offer[key] for offer in every(conn) for key in (*MONEY, "first_year") if (offer[key] or 0) >= 1000}
    return [found.group(0).strip() for found in _AMOUNT.finditer(text) if _money(found.group(1) + (found.group(2) or "")) in private]


def _amount(value: Any, currency: Optional[str]) -> str:
    return ("$" if currency in (None, "USD") else currency + " ") + f"{value:,}"


def text(offers: List[Dict[str, Any]]) -> str:
    """The list as a person reads it in a terminal."""
    if not offers:
        return ("No offers. Drop a letter on the Profile tab of your page, or: seek offer add <letter.pdf>\n"
                "Tell your agent the terms if there is no letter.")
    lines: List[str] = []
    for offer in offers:
        name = ", ".join(part for part in (offer["company"], offer["role"], offer["level"]) if part) or offer["letter_name"] or "an offer"
        lines.append(f"#{offer['id']}  {name}  ({offer['status']})")
        if offer["letter_path"]:
            lines.append(f"    letter       {offer['letter_path']}" + ("" if offer["read_at"] else "  (not read yet)"))
        for key in FIELDS:
            if offer[key] is None or key in ("company", "role", "level", "status", "currency"):
                continue
            shown = _amount(offer[key], offer["currency"]) if key in MONEY else offer[key]
            if key == "deadline" and offer["days_left"] is not None:
                shown = f"{shown}  ({offer['days_left']} days left)" if offer["days_left"] >= 0 else f"{shown}  (passed)"
            lines.append(f"    {key:<12} {shown}")
        if offer["first_year"]:
            lines.append(f"    {'first year':<12} about {_amount(offer['first_year'], offer['currency'])}, equity spread evenly")
    return "\n".join(lines)
