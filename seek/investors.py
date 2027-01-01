"""Who backs a company, and how much that says about it.

`investor_tiers.json` ranks investors from S to F as a signal for one thing: is a Seed to
Series B startup they backed likely to be a strong place to join. The ranking is opinion, so a
profile can override any entry (`targets.investor_tiers`, a name mapped to a tier).

A posting's investors come from two places: the venture boards that list the company (stored
on the company row), and the posting's own text ("backed by Sequoia and Founders Fund").
Names in text are only read next to funding wording, and a name that is also an ordinary word
(Benchmark, Thrive, Menlo) only inside a list of investors.

Some investors only mean something when they led the round. Seek rarely knows who led, so
such an investor counts one tier lower unless the posting says "led by <name>".
"""
from __future__ import annotations

import functools
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

TIERS = ("S", "A", "B", "C", "F")
POINTS = {"S": 30, "A": 22, "B": 12, "C": 5, "F": 0}
SECOND_STRONG_BACKER = 5     # a second investor that counts as S or A
_FILE = Path(__file__).with_name("investor_tiers.json")

_CUE = re.compile(
    r"(?i)\b(backed by|investors?|funded by|funding from|backing from|co-led by|led by|raised|"
    r"series [a-f]\b|seed round|angels?)"
)
_LED = re.compile(r"(?i)\b(?:co-)?led by\b([^.\n;]{0,160})")
# Where the names of those who led stop and the names of those who joined start:
# "led by Menlo Ventures, alongside TCV", "led by Accel, bringing our total from investors including GV".
_JOINED = re.compile(r"(?i)\b(?:alongside|with|backed|joined|participation|participating|bringing|including|following|after)\b")
_BEFORE, _AFTER = 80, 320    # characters of text read around a funding word


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


class _Table:
    def __init__(self, rows: List[Dict[str, Any]]):
        self.entries: Dict[str, Dict[str, Any]] = {}
        self.by_key: Dict[str, str] = {}
        plain: List[str] = []
        guarded: List[str] = []
        for row in rows:
            name = row["name"]
            self.entries[name] = row
            needs_context = set(row.get("needs_context") or [])
            for spelling in [name] + list(row.get("aliases") or []):
                self.by_key[_key(spelling)] = name
                (guarded if spelling in needs_context else plain).append(spelling)
        # Case matters here: "Benchmark led our seed" is an investor, "benchmark the model" is not.
        self.plain = re.compile(r"(?<![A-Za-z0-9])(" + _any_of(plain) + r")(?![A-Za-z0-9])")
        # A name that is also a word counts only where a list of investors would put it:
        # after "by", "from", "include", "and", a comma. "Thrive in ambiguity" opens a sentence.
        self.guarded = re.compile(
            r"(?:(?<![A-Za-z])(?:by|from|includes?|including|like|and|with|alongside)\s+|[,&:]\s*)"
            r"(" + _any_of(guarded) + r")(?![A-Za-z0-9])")

    def named_in(self, text: str) -> List[str]:
        found = [m.group(1) for m in self.plain.finditer(text)] + [m.group(1) for m in self.guarded.finditer(text)]
        return [self.by_key[_key(spelling)] for spelling in found]


def _any_of(spellings: List[str]) -> str:
    return "|".join(re.escape(s) for s in sorted(spellings, key=len, reverse=True)) or r"(?!x)x"


@functools.lru_cache(maxsize=8)
def _table(overrides_json: str) -> _Table:
    with open(_FILE, encoding="utf-8") as handle:
        rows = [dict(row) for row in json.load(handle)["investors"]]
    known = {_key(spelling): row for row in rows for spelling in [row["name"]] + list(row.get("aliases") or [])}
    for name, tier in json.loads(overrides_json).items():
        tier = str(tier).upper()
        if tier not in TIERS:
            continue
        row = known.get(_key(name))
        if row:
            row["tier"] = tier
        else:
            rows.append({"name": name, "kind": "firm", "tier": tier, "lead_only": False})
    return _Table(rows)


def known_names(overrides: Optional[Dict[str, str]] = None) -> List[str]:
    return sorted(_table(json.dumps(overrides or {}, sort_keys=True)).entries)


def _one_lower(tier: str) -> str:
    return TIERS[min(len(TIERS) - 1, TIERS.index(tier) + 1)]


def rate(names: List[str], text: str = "", overrides: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """The ranked investors behind a posting, strongest first.

    Each is {name, tier, counted, led}: `tier` is the investor's own, `counted` is what it is
    worth here (one lower when it only counts as a lead and no lead is stated).
    Investors that are not in the ranking are left out.
    """
    table = _table(json.dumps(overrides or {}, sort_keys=True))
    led: Dict[str, bool] = {}
    for name in names or []:
        found = table.by_key.get(_key(name))
        if found:
            led.setdefault(found, False)
    if text:
        for cue in _CUE.finditer(text):
            for found in table.named_in(text[max(0, cue.start() - _BEFORE): cue.end() + _AFTER]):
                led.setdefault(found, False)
        for claim in _LED.finditer(text):
            for found in table.named_in("led by " + _JOINED.split(claim.group(1), maxsplit=1)[0]):
                led[found] = True
    rated = []
    for name, is_lead in led.items():
        row = table.entries[name]
        counted = row["tier"] if (is_lead or not row.get("lead_only")) else _one_lower(row["tier"])
        rated.append({"name": name, "tier": row["tier"], "counted": counted, "led": is_lead})
    rated.sort(key=lambda r: (TIERS.index(r["counted"]), TIERS.index(r["tier"]), r["name"]))
    return rated


def points(rated: List[Dict[str, Any]]) -> int:
    if not rated:
        return 0
    total = POINTS[rated[0]["counted"]]
    if len(rated) > 1 and rated[1]["counted"] in ("S", "A"):
        total += SECOND_STRONG_BACKER
    return total


def describe(rated: List[Dict[str, Any]], limit: int = 3) -> str:
    """'Founders Fund (S), Kleiner Perkins (A, counts as B) +2' for the reasons list."""
    parts = []
    for row in rated[:limit]:
        note = row["tier"] if row["tier"] == row["counted"] else f"{row['tier']}, counts as {row['counted']}"
        parts.append(f"{row['name']} ({note})")
    more = len(rated) - limit
    return ", ".join(parts) + (f" +{more}" if more > 0 else "")
