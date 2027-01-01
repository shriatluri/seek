"""Is this company worth joining? An investment memo in code.

An early employee and an early investor buy the same thing, so the six parts are the ones an
investment memo argues: who backs it, who builds it, whether customers want it, what the numbers
say, whether it is speeding up, and how much upside is left at today's price. Each part scores
0 to 100 from facts seek has stored (`facts.py`), or is unknown. Nobody types a score.

How one fact counts. It is turned into a signal: a score from the curves below, a `weight` (how far
one such fact settles its part) and a `strength` (how much to believe it: who says so, how old it is).

  a part's score    what its signals say, weighted by weight x strength
  a part's known    1 - product(1 - weight x strength): it nears 1 as independent facts pile up

How unknowns count. An unknown part is left out of the average; it is neither a zero nor a 50. The
company is ranked on what is known, and then pulled toward PRIOR in proportion to what is not:

  score = PRIOR + (average of the known parts - PRIOR) x trust(coverage)

PRIOR is the quality of a startup about which nothing is known, set below the middle because most
funded startups never reach their next round. So one famous investor lifts a company, but cannot
carry it past a company whose team, customers and revenue are known and good.

The upside part is also a ceiling. An average would let a superb late-stage company hide that there
is little left for someone joining now.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import db, facts as facts_mod, investors
from .facts import exit_of, stage_name, stage_rank
from .util import clip, company_key, today

PARTS = (  # key, label, weight. The order is part of the contract with the page.
    ("investors", "Investors", 22),
    ("talent", "Talent", 22),
    ("pmf", "Product-market fit", 18),
    ("numbers", "Numbers", 16),
    ("momentum", "Momentum", 8),
    ("upside", "Upside", 14),
)
PRIOR = 40
PRIOR_NO_SIGN = 25          # nothing even says it is a startup: new-grad lists name banks and airlines too
HALF_TRUST = 0.5            # the larger this is, the more coverage it takes to move a score off the prior
POINTS = 60                 # what the company is worth in a posting's score of 100
DEFAULT_STAGES = ("pre seed", "seed", "series a")

_BELIEF = {"reported": 1.0, "measured": 0.9, "claimed": 0.6}
_UNDATED = 0.7
# Days until a fact counts half. Revenue and headcount go stale fast; who founded it does not.
_HALF_LIFE = {"revenue": 365, "revenue_growth": 365, "headcount_growth": 365, "team_size": 365, "customers": 540,
              "users": 540, "retention": 365, "github_stars": 540, "named_customers": 730, "round": 540,
              "total_raised": 730, "valuation": 540, "stage": 540, "setback": 365, "open_roles": 90}

Curve = Tuple[Tuple[float, float], ...]
_TIER_SCORE = {"S": 92, "A": 78, "B": 62, "C": 46}      # an F investor says nothing, so it is not evidence
_FOUNDER_SCORE = {"renowned": 95, "exit": 90, "repeat": 74, "research": 74, "elite": 70, "domain": 62}
_TEAM_SCORE = {"renowned": 88, "elite": 74, "mixed": 50}
_CUSTOMERS: Curve = ((1, 30), (10, 48), (100, 64), (1000, 76), (10000, 86), (100000, 93))
_USERS: Curve = ((1e3, 35), (1e4, 48), (1e5, 62), (1e6, 76), (1e7, 88))
_NAMED: Curve = ((1, 55), (3, 68), (5, 74), (10, 82))
_RETENTION: Curve = ((80, 15), (100, 45), (120, 70), (150, 88), (200, 95))
_STARS: Curve = ((1e3, 42), (1e4, 62), (5e4, 78), (1e5, 86))
_REVENUE: Curve = ((1e5, 25), (1e6, 45), (5e6, 58), (1e7, 66), (3e7, 76), (1e8, 87), (3e8, 94), (1e9, 98))
_GROWTH: Curve = ((0.8, 10), (1, 20), (1.5, 42), (2, 56), (3, 72), (5, 84), (10, 94), (20, 99))
_ROUND_SIZE: Curve = ((0.5, 45), (1, 58), (2, 70), (5, 84), (10, 90))       # against the usual round of its stage
_USUAL_ROUND = {0: 1.5e6, 1: 4e6, 2: 16e6, 3: 35e6, 4: 60e6, 5: 120e6}
_ROUND_ALONE: Curve = ((2e6, 45), (1e7, 58), (5e7, 74), (2e8, 86))
_RAISED: Curve = ((1e6, 35), (1e7, 52), (5e7, 65), (2e8, 76))
_STEP_UP: Curve = ((0.7, 10), (1, 35), (2, 62), (4, 80), (10, 92))
_HEADCOUNT: Curve = ((0.7, 10), (1, 38), (1.5, 62), (2, 76), (3, 88), (5, 95))
_ROLES_PER_HEAD: Curve = ((0.01, 35), (0.05, 46), (0.1, 56), (0.25, 72), (0.5, 80), (1, 82))
_ROLES: Curve = ((1, 40), (5, 50), (10, 60), (30, 68))
_ROLES_TREND: Curve = ((0.5, 15), (0.8, 35), (1, 48), (1.3, 66), (2, 84))   # change over a quarter
# What is left for someone joining now.
_STAGE_LEFT = {0: 78, 1: 86, 2: 88, 3: 74, 4: 48, 5: 25}
_PRICE_LEFT: Curve = ((2e7, 92), (1e8, 88), (3e8, 80), (1e9, 64), (3e9, 42), (1e10, 18), (3e10, 4))
_TEAM_LEFT: Curve = ((1, 80), (20, 88), (50, 85), (150, 70), (300, 50), (600, 25), (1000, 5))
_RAISED_LEFT: Curve = ((5e6, 88), (3e7, 86), (1e8, 70), (3e8, 42), (1e9, 15), (3e9, 2))
_AGE_LEFT: Curve = ((1, 85), (3, 82), (5, 70), (8, 42), (12, 18), (16, 5))
_PRICE_FOR_GROWTH: Curve = ((2, 92), (5, 80), (10, 66), (25, 46), (60, 25))  # valuation / revenue / yearly growth


def _on(curve: Curve, value: float) -> float:
    """Read a curve, interpolating on a log scale: 10 to 100 customers is as far as 100 to 1,000."""
    if value <= curve[0][0]:
        return curve[0][1]
    for (x0, y0), (x1, y1) in zip(curve, curve[1:]):
        if value <= x1:
            return y0 + (y1 - y0) * (math.log(value) - math.log(x0)) / (math.log(x1) - math.log(x0))
    return curve[-1][1]


def _days(date: Optional[str], now: str) -> Optional[int]:
    if not date:
        return None
    try:
        return max(0, (datetime.strptime(now, "%Y-%m-%d") - datetime.strptime(date[:10], "%Y-%m-%d")).days)
    except ValueError:
        return None


def _money(value: float) -> str:
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if value >= size:
            return f"${value / size:.3g}{unit}"
    return f"${value:,.0f}"


class _Case:
    """Everything known about one company, sorted into signals per part."""

    def __init__(self, company: Dict[str, Any], found: List[Dict[str, Any]], history: List[Dict[str, Any]],
                 targets: Dict[str, Any], now: str):
        self.company, self.facts, self.history, self.targets, self.now = company, found, history, targets, now
        self.signals: Dict[str, List[Dict[str, Any]]] = {key: [] for key, _, _ in PARTS}
        self.reasons: List[str] = []
        self.open_roles: Optional[int] = None
        self.team: Optional[Dict[str, Any]] = None
        self.exit: Optional[Dict[str, Any]] = None
        self.rated: List[Dict[str, Any]] = []
        self.too_big = False
        self.rank: Optional[int] = None
        self.stage: str = ""

    # --- reading facts

    def strength(self, fact: Dict[str, Any], fades: bool = True) -> float:
        belief = _BELIEF.get(fact["kind"], 0.5)
        half = _HALF_LIFE.get(fact["metric"])
        if not half or not fades:
            return belief
        age = _days(fact.get("fact_date"), self.now)
        return belief * (_UNDATED if age is None else 0.5 ** (age / half))

    def of(self, metric: str) -> List[Dict[str, Any]]:
        return [f for f in self.facts if f["metric"] == metric]

    def latest(self, metric: str) -> Optional[Dict[str, Any]]:
        """The current value: the newest, unless a third party gave one within four months of it."""
        found = sorted(self.of(metric), key=lambda f: f.get("fact_date") or "")
        if not found:
            return None
        newest = found[-1]
        for fact in reversed(found):
            gap = _days(fact.get("fact_date"), (newest.get("fact_date") or self.now)[:10])
            if fact["kind"] == "reported" and gap is not None and gap <= 120:
                return fact
        return newest

    def add(self, part: str, score: float, weight: float, strength: float, text: str, fact: Optional[Dict[str, Any]] = None,
            kind: str = "measured", **marks: Any) -> None:
        fact = fact or {}
        self.signals[part].append(dict(
            marks, score=score, weight=weight, strength=strength,
            evidence={"text": clip(text, 300), "url": fact.get("url"), "date": fact.get("fact_date"),
                      "kind": fact.get("kind") or kind}))

    def say(self, part: str, score: float, weight: float, fact: Dict[str, Any], **marks: Any) -> None:
        self.add(part, score, weight, self.strength(fact), fact["text"], fact, **marks)

    # --- the parts

    def settle(self) -> None:
        """Facts other parts lean on: how many work there, how many roles are open, what stage, any exit."""
        company = self.company
        board = [h for h in self.history if h["metric"] == "open_roles"]
        self.open_roles = company.get("open_roles") if isinstance(company.get("open_roles"), int) else None
        if self.open_roles is None and board:
            self.open_roles = int(max(board, key=lambda h: h["seen_on"])["value"])
        listed = max(self.open_roles or 0, company.get("stored_roles") or 0)

        sizes: List[Dict[str, Any]] = [f for f in self.of("team_size")]
        last: Dict[str, Dict[str, Any]] = {}
        for reading in self.history:
            if reading["metric"] == "team_size":
                last[reading["source"]] = reading
        for source, reading in last.items():
            where = "the YC directory" if source == "yc" else "its investors' job boards"
            sizes.append({"metric": "team_size", "value": reading["value"], "kind": "measured", "url": None,
                          "fact_date": reading["seen_on"], "text": f"Team of {reading['value']:.0f} on {where}"})
        stored = company.get("team_size")
        if isinstance(stored, int) and stored > 0 and not last:
            sizes.append({"metric": "team_size", "value": stored, "kind": "measured", "url": None, "fact_date": None,
                          "text": f"Team of {stored} on the job boards"})
        # A company does not hire for more seats than it has people. Such a size is an old entry or
        # another company's, so the real one is unknown.
        sizes = [s for s in sizes if not (listed >= 3 and s["value"] <= 2 or listed >= 5 and s["value"] < listed)]
        self.facts = [f for f in self.facts if f["metric"] != "team_size"] + sizes
        self.team = self.latest("team_size")
        cap = int(self.targets.get("max_team_size") or 10 ** 9)
        self.too_big = bool(self.team and self.team["value"] > cap)

        ranks: List[Tuple[int, str, Optional[Dict[str, Any]]]] = []
        if stage_rank(company.get("stage")) is not None:
            ranks.append((stage_rank(company["stage"]), stage_name(company["stage"]), None))
        for fact in self.of("stage") + self.of("round"):
            rank = stage_rank(fact.get("label"))
            if rank is not None:
                ranks.append((rank, fact["label"], fact))
        if ranks:   # a company only moves forward, so the latest stage anyone gives is the current one
            self.rank, self.stage, self.stage_fact = max(
                ranks, key=lambda r: (r[0], r[1], r[2] is not None, (r[2] or {}).get("fact_date") or ""))
        gone = self.latest("exit")
        if gone:
            self.exit = gone
        elif exit_of(company.get("stage")):
            self.exit = {"metric": "exit", "label": exit_of(company["stage"]), "kind": "measured", "url": None,
                         "fact_date": None, "text": f"Listed as {exit_of(company['stage'])} on its investors' job boards"}

    def read_investors(self) -> None:
        overrides = self.targets.get("investor_tiers")
        listed = list(self.company.get("investors") or [])
        names = listed + (["Y Combinator"] if self.company.get("yc_batch") else []) + [
            f["label"] for f in self.of("investor")]
        self.rated = investors.rate(names, "", overrides)
        sources = investors.rate(listed, "", overrides)
        on_board = {row["name"] for row in sources}
        stated: Dict[str, List[Dict[str, Any]]] = {}
        for fact in self.of("investor"):
            for row in investors.rate([fact["label"]], "", overrides):
                stated.setdefault(row["name"], []).append(fact)
        for row in self.rated:
            if any(f.get("led") for f in stated.get(row["name"], [])):
                row["led"], row["counted"] = True, row["tier"]
        self.rated.sort(key=lambda r: (investors.TIERS.index(r["counted"]), investors.TIERS.index(r["tier"]), r["name"]))
        urls = self.company.get("investor_urls") or {}
        for row in self.rated:
            score = _TIER_SCORE.get(row["counted"])
            if score is None:
                continue
            label = f"{row['name']} ({row['tier']} tier" + (", led a round)" if row["led"] else ")")
            facts = sorted(stated.get(row["name"], []), key=lambda f: -self.strength(f))
            board_url = next((urls[n] for n in listed if n in urls and row["name"] in
                              [r["name"] for r in investors.rate([n], "", overrides)]), None)
            if facts:
                self.add("investors", score, 0.8, self.strength(facts[0]), f"{label}: {facts[0]['text']}", facts[0],
                         strong=row["counted"] in ("S", "A"), led=row["led"])
            if row["name"] in on_board:
                self.add("investors", score, 0.8, _BELIEF["measured"], f"{label} lists it in its portfolio",
                         {"url": board_url, "kind": "measured"}, strong=row["counted"] in ("S", "A"), led=row["led"])
            elif row["name"] == "Y Combinator" and self.company.get("yc_batch") and not facts:
                self.add("investors", score, 0.8, _BELIEF["measured"],
                         f"{label}: in the {self.company['yc_batch']} batch", {"kind": "measured"},
                         strong=row["counted"] in ("S", "A"), led=row["led"])

    def read_talent(self) -> None:
        for fact in self.of("founder"):
            self.say("talent", _FOUNDER_SCORE.get(fact["label"], 60), 0.6, fact, topic="founder " + fact["label"])
        for fact in self.of("team"):
            self.say("talent", _TEAM_SCORE.get(fact["label"], 50), 0.35, fact, topic="team " + fact["label"])

    def read_pmf(self) -> None:
        for metric, curve, weight in (("customers", _CUSTOMERS, 0.4), ("users", _USERS, 0.35),
                                      ("retention", _RETENTION, 0.6), ("github_stars", _STARS, 0.3)):
            fact = self.latest(metric)
            if fact:
                self.say("pmf", _on(curve, fact["value"]), weight, fact)
        named = self.of("named_customers")
        if named:
            best = max(named, key=lambda f: (self.strength(f), len(f["label"])))
            names = {company_key(n) for f in named for n in f["label"].split(",") if n.strip()}
            self.say("pmf", _on(_NAMED, max(1, len(names))), 0.4, best)

    def read_numbers(self) -> None:
        for metric, curve, weight in (("revenue", _REVENUE, 0.6), ("revenue_growth", _GROWTH, 0.65)):
            fact = self.latest(metric)
            if fact:
                self.say("numbers", _on(curve, fact["value"]), weight, fact)
        rounds = sorted(self.of("round"), key=lambda f: f.get("fact_date") or "")
        if rounds:
            last = rounds[-1]
            rank = stage_rank(last.get("label"))
            score = _on(_ROUND_ALONE, last["value"]) if rank is None else \
                _on(_ROUND_SIZE, last["value"] / _USUAL_ROUND[rank])
            self.say("numbers", score, 0.3, last)
        elif self.raised():
            self.say("numbers", _on(_RAISED, self.raised()["value"]), 0.2, self.raised())
        prices = sorted((f for f in self.of("valuation") if f.get("fact_date")), key=lambda f: f["fact_date"])
        if len(prices) > 1:
            last = prices[-1]
            before = next((f for f in reversed(prices[:-1]) if f["value"] != last["value"]
                           and 60 <= (_days(f["fact_date"], last["fact_date"]) or 0) <= 1100), None)
            if before:
                years = max(0.5, (_days(before["fact_date"], last["fact_date"]) or 1) / 365.0)
                step = (last["value"] / before["value"]) ** (1 / years)
                self.add("numbers", _on(_STEP_UP, step), 0.3, self.strength(last),
                         f"Valuation went from {_money(before['value'])} ({before['fact_date']}) to {_money(last['value'])}", last)

    def raised(self) -> Optional[Dict[str, Any]]:
        """The most it is known to have raised: a stated total, or the rounds added up."""
        best = max(self.of("total_raised"), key=lambda f: f["value"], default=None)
        rounds: Dict[str, Dict[str, Any]] = {}
        for fact in self.of("round"):
            key = fact.get("label") or "round"
            if key not in rounds or fact["value"] > rounds[key]["value"]:
                rounds[key] = fact
        total = sum(f["value"] for f in rounds.values())
        if total and total > (best["value"] if best else 0):
            last = max(rounds.values(), key=lambda f: f.get("fact_date") or "")
            text = last["text"] if len(rounds) == 1 else f"At least {_money(total)} raised over {len(rounds)} known rounds"
            best = dict(last, metric="total_raised", value=total, text=text)
        return best

    def read_momentum(self) -> None:
        for trend in trends(self.history):
            metric, change = trend["metric"], trend["change"]
            span = f"from {trend['first']:.0f} to {trend['last']:.0f} between {trend['since']} and {trend['until']}"
            fact = {"kind": "measured", "fact_date": trend["until"]}
            if metric == "team_size":
                self.add("momentum", _on(_HEADCOUNT, change), 0.6, _BELIEF["measured"], f"Team went {span}", fact)
            else:
                self.add("momentum", _on(_ROLES_TREND, change), 0.35, _BELIEF["measured"], f"Open roles went {span}", fact)
        fact = self.latest("headcount_growth")
        if fact:
            self.say("momentum", _on(_HEADCOUNT, fact["value"]), 0.6, fact)
        if self.open_roles:
            size = self.team["value"] if self.team else 0
            if size:
                share = self.open_roles / size
                self.add("momentum", _on(_ROLES_PER_HEAD, share), 0.35, _BELIEF["measured"],
                         f"{self.open_roles} open roles for a team of {size:.0f}", {"kind": "measured"})
                if self.open_roles >= 5 and share >= 0.25:
                    self.reasons.append(f"hiring fast: {self.open_roles} open roles for a team of {size:.0f}")
            else:
                self.add("momentum", _on(_ROLES, self.open_roles), 0.15, _BELIEF["measured"],
                         f"{self.open_roles} open roles, team size unknown", {"kind": "measured"})
            if self.open_roles >= 10 and not any(r.startswith("hiring") for r in self.reasons):
                self.reasons.append(f"hiring: {self.open_roles} open roles")

    def read_upside(self) -> None:
        """How early it still is. Signals marked `limit` can each show on their own that it is late."""
        def left(score: float, weight: float, fact: Dict[str, Any], text: Optional[str] = None, limit: bool = True) -> None:
            # A company that was worth $5B or had 900 people does not get early again, so a fact that
            # says "late" keeps its full force however old it is.
            self.add("upside", score, weight, self.strength(fact, fades=score >= 45), text or fact["text"], fact, limit=limit)

        if self.exit:
            self.add("upside", 0, 0.95, 1.0, self.exit["text"], self.exit, limit=True)
            return
        if self.rank is not None:
            wanted = {stage_rank(s) for s in self.targets.get("stages", DEFAULT_STAGES)}
            score = _STAGE_LEFT[self.rank]
            if self.rank in wanted and self.rank < 5:
                score = max(score, 72)
            fact = self.stage_fact or {"metric": "stage", "kind": "measured", "fact_date": None, "url": None,
                                       "text": f"Listed as {self.stage} on its investors' job boards"}
            left(score, 0.4 if self.rank < 5 else 0.6, dict(fact, metric="stage"))     # Series D or later settles it
        price = self.latest("valuation")
        if price:
            left(_on(_PRICE_LEFT, price["value"]), 0.6, price)
            revenue = self.latest("revenue")
            gap = _days(min(price.get("fact_date") or "", (revenue or {}).get("fact_date") or "") or None,
                        max(price.get("fact_date") or "", (revenue or {}).get("fact_date") or "") or self.now)
            if revenue and gap is not None and gap <= 300:
                growth = self.latest("revenue_growth")
                multiple = price["value"] / revenue["value"]
                pace = max(1.0, growth["value"]) if growth else 2.5
                left(_on(_PRICE_FOR_GROWTH, multiple / pace), 0.3, dict(price, metric="revenue"),
                     f"Priced at {multiple:.0f} times revenue" + (f", which grew {pace:g}x in a year" if growth else ""), limit=False)
        if self.team:
            left(_on(_TEAM_LEFT, self.team["value"]), 0.3, self.team)
        total = self.raised()
        if total:
            left(_on(_RAISED_LEFT, total["value"]), 0.35, total)
        founded = self.latest("founded")
        batch = re.search(r"\d{4}", str(self.company.get("yc_batch") or ""))
        if not founded and batch:
            founded = {"metric": "founded", "value": float(batch.group(0)), "kind": "measured", "fact_date": None, "url": None,
                       "text": f"Went through Y Combinator in {batch.group(0)}"}
        if founded:
            age = max(1.0, int(self.now[:4]) - founded["value"])
            # Ten years in, a company that has not exited is not early, whatever a board calls its stage.
            left(_on(_AGE_LEFT, age), 0.15, founded, limit=_on(_AGE_LEFT, age) < 40)

    def read_setbacks(self) -> None:
        for fact in self.of("setback"):
            part = facts_mod.SETBACKS.get(fact["label"])
            if part:
                self.say(part, 12, 0.5, fact, setback=True)

    # --- adding up

    def part(self, key: str) -> Tuple[Optional[float], float]:
        """(score, how much of the part is known)."""
        found = self.signals[key]
        mass = [s["weight"] * s["strength"] for s in found]
        if not found or sum(mass) < 0.02:
            return None, 0.0
        # Repeating a source does not add knowledge: for investors and talent each topic counts once.
        unknown = 1.0
        for share in sorted(mass, reverse=True)[:4]:
            unknown *= 1 - min(0.95, share)
        good = [(s, m) for s, m in zip(found, mass) if not s.get("setback")]
        mean = sum(s["score"] * m for s, m in zip(found, mass)) / sum(mass)
        score = mean
        if key in ("investors", "talent") and good:
            # The best of these decides; others confirm it. Ten ordinary angels do not dilute Benchmark.
            score = max(s["score"] for s, _ in good)
            if key == "investors":
                strong = len({s["evidence"]["text"].split(" (")[0] for s, _ in good if s.get("strong")})
                score += min(8, 4 * max(0, strong - 1)) + (3 if good[0][0].get("led") else 0)
            else:
                score += min(8, 4 * (len({s["topic"] for s, _ in good if s["score"] >= 60}) - 1 if score >= 60 else 0))
            score -= sum(30 * s["strength"] for s in found if s.get("setback"))
        elif key == "pmf" and good:
            score = 0.6 * max(s["score"] for s, _ in good) + 0.4 * mean
            score -= sum(20 * s["strength"] for s in found if s.get("setback"))
        elif key == "upside":
            limits = [s["score"] for s, m in zip(found, mass) if s.get("limit") and m >= 0.1]
            if limits:
                score = 0.5 * mean + 0.5 * min(limits)
        return max(0.0, min(100.0, score)), 1 - unknown


def trends(history: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Measured change, within one source only: two directories that disagree are not growth.

    Headcount is stated as a yearly multiple and needs 45 days of readings; open roles move faster,
    so they are stated per quarter and need 21.
    """
    series: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for reading in sorted(history, key=lambda h: h["seen_on"]):
        series.setdefault((reading["metric"], reading["source"]), []).append(reading)
    found: Dict[str, Dict[str, Any]] = {}
    for (metric, source), readings in series.items():
        need, period = (45, 365.0) if metric == "team_size" else (21, 91.0)
        last = readings[-1]
        window = [r for r in readings if (_days(r["seen_on"], last["seen_on"]) or 0) <= 400]
        first = window[0]
        span = _days(first["seen_on"], last["seen_on"]) or 0
        if span < need or max(first["value"], last["value"]) < 5 or min(first["value"], last["value"]) < 1:
            continue
        # A short window is not stretched into a wild yearly rate.
        change = (last["value"] / first["value"]) ** min(4.0, period / span)
        row = {"metric": metric, "source": source, "since": first["seen_on"], "until": last["seen_on"],
               "first": first["value"], "last": last["value"], "change": change, "days": span}
        if metric not in found or span > found[metric]["days"]:
            found[metric] = row
    return [found[key] for key in sorted(found)]


def trust(coverage: float) -> float:
    return coverage * (1 + HALF_TRUST) / (coverage + HALF_TRUST)


def evaluate(company: Dict[str, Any], found: Iterable[Dict[str, Any]] = (), history: Iterable[Dict[str, Any]] = (),
             targets: Optional[Dict[str, Any]] = None, now: Optional[str] = None) -> Dict[str, Any]:
    """The assessment and the one-line reasons the lists show. `assess` returns the first alone."""
    now = now or today()
    case = _Case(company, [dict(f) for f in found], list(history), targets or {}, now)
    case.settle()
    for read in (case.read_investors, case.read_talent, case.read_pmf, case.read_numbers, case.read_momentum,
                 case.read_upside, case.read_setbacks):
        read()
    parts: List[Dict[str, Any]] = []
    known = total = 0.0
    scores: Dict[str, Optional[float]] = {}
    upside_known = 0.0
    for key, label, weight in PARTS:
        score, share = case.part(key)
        scores[key] = score
        if score is not None:
            known += weight * share
            total += weight * share * score
            if key == "upside":
                upside_known = share
        evidence: List[Dict[str, Any]] = []
        for signal in sorted(case.signals[key], key=lambda s: -s["weight"] * s["strength"] * (1 if score is not None else 0)):
            if signal["evidence"] not in evidence:
                evidence.append(signal["evidence"])
        parts.append({"key": key, "label": label, "score": None if score is None else int(round(score)), "weight": weight,
                      "evidence": evidence[:6] if score is not None else []})
    coverage = known / sum(weight for _, _, weight in PARTS)
    final: Optional[float] = None
    if known:
        prior = PRIOR if any(scores[key] is not None for key in scores if key != "momentum") else PRIOR_NO_SIGN
        final = prior + (total / known - prior) * trust(coverage)
        final = min(final, _ceiling(case, scores["upside"], upside_known))
    score = None if final is None else int(round(max(0, min(100, final))))
    assessment = {"score": score, "coverage": round(coverage, 2), "verdict": "", "assessed_on": now, "parts": parts}
    assessment["verdict"] = _verdict(case, assessment)
    return {"assessment": assessment, "reasons": _reasons(case, assessment)}


def _ceiling(case: _Case, upside: Optional[float], share: float) -> float:
    if case.exit:
        return 10
    if case.too_big:
        return 18
    # Investors backed the founder. Once the founder has gone, their names stop vouching for the company.
    left = max([case.strength(f) for f in case.of("setback") if f["label"] == "founder_left"], default=0.0)
    gone = 100 - 70 * left
    if upside is None:
        return gone
    limit = min(100.0, 15 + 1.5 * upside)
    return min(gone, 100 - (100 - limit) * min(1.0, share / 0.5))     # a thin hint of lateness is a thin limit


def assess(company: Dict[str, Any], found: Iterable[Dict[str, Any]] = (), history: Iterable[Dict[str, Any]] = (),
           targets: Optional[Dict[str, Any]] = None, now: Optional[str] = None) -> Dict[str, Any]:
    """Score one company from its stored facts. Pure: the same facts on the same day give the same answer.

    `company` needs name, investors (a list), yc_batch, stage, team_size, open_roles and stored_roles;
    any of them may be missing. Unknown parts come back with score None and no evidence.
    """
    return evaluate(company, found, history, targets, now)["assessment"]


def _listing(words: List[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


_SHORT = {"investors": "investors", "talent": "talent", "pmf": "product-market fit", "numbers": "numbers",
          "momentum": "momentum", "upside": "upside left"}


def _verdict(case: _Case, assessment: Dict[str, Any]) -> str:
    if case.exit:
        return {"public": "Already public, so the startup upside is gone.",
                "acquired": "Already acquired, so the startup upside is gone.",
                "shut_down": "Shut down."}.get(case.exit.get("label") or "", "Already exited.")
    if case.too_big:
        return f"Too big for startup upside: about {case.team['value']:,.0f} people."
    if assessment["score"] is None:
        return "Nothing is known about this company yet."
    parts = {p["key"]: p["score"] for p in assessment["parts"]}
    strong = [_SHORT[k] for k, v in parts.items() if v is not None and v >= 75 and k != "upside"]
    weak = [_SHORT[k] for k, v in parts.items() if v is not None and v < 45 and k != "upside"]
    missing = [_SHORT[k] for k, v in parts.items() if v is None]
    late = parts["upside"] is not None and parts["upside"] < 40
    if assessment["coverage"] < 0.35:
        text = f"Too little is known to judge; the {_listing(strong)} {'look' if len(strong) > 1 or strong[0][-1] == 's' else 'looks'} strong" \
            if strong else "Too little is known to judge, and nothing known stands out"
    elif strong:
        text = f"Strong {_listing(strong)}"
    else:
        text = "Nothing stands out"
    if weak:
        text += f"; weak {_listing(weak)}"
    if late:
        text += "; late for someone joining now"
    if missing and assessment["coverage"] >= 0.35:
        text += f"; {_listing(missing)} unknown"
    return text + "."


def _reasons(case: _Case, assessment: Dict[str, Any]) -> List[str]:
    """Company reasons for the lists. report.company_reasons recognises them by how they start."""
    reasons: List[str] = []
    if assessment["score"] is None:
        reasons.append("company: nothing known yet")
    else:
        reasons.append(f"company: {assessment['score']} of 100, {assessment['coverage']:.0%} known")
    if case.exit:
        return reasons + ["public or acquired company" if case.exit["label"] != "shut_down" else "company: shut down"]
    if case.too_big:
        return reasons + [f"team of {case.team['value']:.0f} is above the size cap"]
    reasons.append("investors: " + (investors.describe(case.rated) if case.rated else "none known"))
    if case.rank is not None:
        wanted = {stage_rank(s) for s in case.targets.get("stages", DEFAULT_STAGES)}
        last = max([r for r in wanted if r is not None], default=5)
        if case.rank in wanted:
            reasons.append(f"stage: {case.stage}")
        elif case.rank > last:
            reasons.append(f"stage: {case.stage} (later than you want)")
    return reasons + case.reasons


# --- from a posting, and from the database ----------------------------------------------------

def judge_posting(job: Dict[str, Any], targets: Dict[str, Any]) -> Dict[str, Any]:
    """Judge the company from one posting alone, before it has a row of its own."""
    name = job.get("company") or job.get("company_name") or ""
    found = facts_mod.from_text(name, job.get("description") or "", targets.get("investor_tiers"))
    if not found and job.get("description"):    # text that never names the company can still name its investors
        found = [{"metric": "investor", "value": None, "label": r["name"], "led": int(r["led"]), "kind": "claimed",
                  "text": f"The posting names {r['name']} as an investor"}
                 for r in investors.rate([], job["description"], targets.get("investor_tiers"))]
    return evaluate({key: job.get(key) for key in ("investors", "yc_batch", "stage", "team_size", "open_roles")},
                    found, (), targets)


def company_points(assessment: Optional[Dict[str, Any]]) -> int:
    """What the company adds to a posting's score. One with nothing known gets what PRIOR_NO_SIGN is worth."""
    score = (assessment or {}).get("score")
    return int(round(POINTS * (PRIOR_NO_SIGN if score is None else score) / 100.0))


class Stored:
    """The database's side of an assessment, read once and used for many companies."""

    def __init__(self, conn: sqlite3.Connection, company_id: Optional[int] = None):
        where, args = (" WHERE company_id = ?", [company_id]) if company_id else ("", [])
        self.rows = {row["id"]: row for row in db.rows(
            conn, "SELECT * FROM companies" + (" WHERE id = ?" if company_id else ""), args)}
        self.by_key = {row["key"]: cid for cid, row in self.rows.items()}
        self.facts: Dict[int, List[Dict[str, Any]]] = {}
        self.history: Dict[int, List[Dict[str, Any]]] = {}
        for table, into in (("company_facts", self.facts), ("company_history", self.history)):
            for row in db.rows(conn, f"SELECT * FROM {table}{where}", args):
                into.setdefault(row["company_id"], []).append(row)
        self.urls = {row["name"]: f"https://{row['host']}" for row in db.rows(conn, "SELECT name, host FROM vc_boards")}
        counts = {f"{b['ats']}:{b['token']}".lower(): int(b["last_count"])
                  for b in db.rows(conn, "SELECT ats, token, last_count FROM boards WHERE last_count IS NOT NULL")}
        self.open_roles: Dict[int, int] = {}
        for key, cid in facts_mod.board_companies(conn).items():
            if key in counts:
                self.open_roles[cid] = max(self.open_roles.get(cid, 0), counts[key])
        self.postings = {r["company_id"]: r["n"] for r in db.rows(
            conn, "SELECT company_id, COUNT(DISTINCT dedup_key) AS n FROM jobs WHERE active = 1 GROUP BY company_id")}

    def judge(self, company_id: int, targets: Dict[str, Any], hints: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Judge one company. `hints` is what a posting not stored yet adds: another investor, a stage."""
        company = dict(self.rows[company_id])
        company["investors"] = json.loads(company["investors"]) if company.get("investors") else []
        for name in (hints or {}).get("investors") or []:
            if name not in company["investors"]:
                company["investors"].append(name)
        for key in ("stage", "team_size", "yc_batch"):
            company[key] = company.get(key) or (hints or {}).get(key)
        company.update(open_roles=self.open_roles.get(company_id), stored_roles=self.postings.get(company_id, 0),
                       investor_urls=self.urls)
        return evaluate(company, self.facts.get(company_id, []), self.history.get(company_id, []), targets)


def refresh(conn: sqlite3.Connection, profile: Dict[str, Any], company_id: Optional[int] = None) -> Dict[int, Dict[str, Any]]:
    """Re-read stored postings for facts, judge the companies again and save each assessment. Offline."""
    targets = profile.get("targets") or {}
    facts_mod.gather_postings(conn, targets.get("investor_tiers"), company_id)
    stored = Stored(conn, company_id)
    judged = {cid: stored.judge(cid, targets) for cid in stored.rows}
    for cid, result in judged.items():
        conn.execute("UPDATE companies SET assessment = ? WHERE id = ?", (json.dumps(result["assessment"]), cid))
    conn.commit()
    return judged


def to_research(conn: sqlite3.Connection, profile: Dict[str, Any], limit: int = 20, fresh_days: int = 60) -> List[Dict[str, Any]]:
    """Companies where looking something up is most likely to change the list: blind spots.

    Each has an open posting that fits. `could_be` is that posting's score if the unknown parts turned
    out as good as the known ones; the gap to its score today is what ignorance may be hiding. Being
    small is not a sign of quality, so upside counts only as the limit it is. A company
    researched in the last `fresh_days` is left out unless it is still less than half known.
    """
    floor = int((profile.get("targets") or {}).get("min_score") or 55)
    named = {company_key(c) for c in (profile.get("targets") or {}).get("companies") or []}
    studied = {r["company_id"]: r["day"] for r in db.rows(
        conn, "SELECT company_id, MAX(substr(recorded_at, 1, 10)) AS day FROM company_facts WHERE origin = 'research' GROUP BY company_id")}
    found = []
    for row in db.rows(conn, "SELECT c.id, c.name, c.key, c.domain, c.assessment, MAX(j.score) AS best FROM companies c "
                             "JOIN jobs j ON j.company_id = c.id WHERE j.active = 1 AND j.score > 0 "
                             "AND j.status NOT IN ('skipped', 'rejected') GROUP BY c.id"):
        view = json.loads(row["assessment"]) if row.get("assessment") else {}
        parts = [p for p in view.get("parts") or [] if p["score"] is not None]
        upside = next((p["score"] for p in parts if p["key"] == "upside"), None)
        coverage = view.get("coverage") or 0.0
        since = _days(studied.get(row["id"]), today())
        if since is not None and since < fresh_days:
            continue
        signs = [p for p in parts if p["key"] != "upside"]
        known = sum(p["score"] * p["weight"] for p in signs) / sum(p["weight"] for p in signs) if signs else \
            (PRIOR if parts else PRIOR_NO_SIGN) + 10.0
        if row["key"] in named:
            known = max(known, 70.0)
        if upside is not None:
            known = min(known, 15 + 1.5 * upside)
        fit = row["best"] - company_points(view)
        could_be = int(round(min(100, fit + POINTS * known / 100.0)))
        if could_be < floor and row["key"] not in named:
            continue
        found.append({"id": row["id"], "company": row["name"], "domain": row.get("domain"), "score": view.get("score"),
                      "coverage": coverage, "best_posting": row["best"], "could_be": could_be,
                      "unknown": [p["label"] for p in view.get("parts") or [] if p["score"] is None],
                      "last_researched": studied.get(row["id"]),
                      "priority": round((could_be - 45) * (1 - coverage) + (25 if row["key"] in named else 0), 1)})
    found.sort(key=lambda r: (-r["priority"], r["company"]))
    return found[:limit]
