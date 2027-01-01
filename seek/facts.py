"""What seek knows about a company, one sourced statement at a time.

A fact is a metric, its value, the sentence that states it, where it came from, the date it was
true and how it was obtained (`kind`):

  reported   a third party says so: press, a filing, an investor or a customer writing about it
  claimed    the company says so: its postings, its site, its own press release
  measured   seek read it from a directory or a job board itself

Facts arrive three ways. `from_text` reads them out of stored postings, `gather_directory` and
`record_history` read the YC directory and the job boards, and `add_researched` stores what an
agent found on the web after `validate` has checked it. Nothing here scores a company; that is
`quality.py`, and nobody types a score.
"""
from __future__ import annotations

import json
import re
import sqlite3
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

from . import company as company_mod
from . import db, investors
from .util import company_key, domain_of, now_iso, parse_date, today

KINDS = ("reported", "claimed", "measured")

FOUNDER_LEVELS = {
    "exit": "built a company before and sold it or took it public",
    "renowned": "created widely used technology, or led research or product at a leading company or lab",
    "repeat": "founded a company before",
    "elite": "worked as an engineer, researcher or product lead at a top technology company",
    "research": "doctorate or faculty work in the company's own field",
    "domain": "years of work in the industry the company sells to",
}
TEAM_LEVELS = {
    "renowned": "the early team includes people known for work the field uses",
    "elite": "the early team comes largely from top technology companies or labs",
    "mixed": "backgrounds are stated and ordinary",
}
SETBACKS = {
    "founder_left": "talent", "lost_traction": "pmf", "revenue_fell": "numbers", "down_round": "numbers",
    "layoffs": "momentum",
}
EXITS = ("acquired", "public", "shut_down")

# metric -> (lowest, highest) for a number, or the allowed labels (None: any text)
NUMBERS: Dict[str, Tuple[float, float]] = {
    "revenue": (1e4, 1e12),            # US dollars a year: ARR, run rate or booked revenue
    "revenue_growth": (0.05, 200),     # multiple over 12 months: 3 means it tripled
    "round": (5e4, 1e11),              # US dollars raised in one round; `label` holds its stage
    "total_raised": (5e4, 1e12),
    "valuation": (1e6, 1e13),          # post-money, US dollars
    "team_size": (1, 1e6),
    "headcount_growth": (0.05, 50),    # multiple over 12 months
    "founded": (1950, 2100),
    "customers": (1, 1e9),             # organisations that pay or have signed
    "users": (1, 1e11),                # people or developers using it
    "retention": (1, 1000),            # net revenue retention, percent
    "github_stars": (1, 1e7),
    "open_roles": (0, 1e5),
}
LABELS: Dict[str, Optional[Tuple[str, ...]]] = {
    "investor": None, "stage": None, "named_customers": None,
    "founder": tuple(FOUNDER_LEVELS), "team": tuple(TEAM_LEVELS),
    "setback": tuple(SETBACKS), "exit": EXITS,
}
METRICS = tuple(NUMBERS) + tuple(LABELS)
# True at a moment, so a date is part of the claim.
DATED = ("revenue", "revenue_growth", "round", "total_raised", "valuation", "team_size", "headcount_growth",
         "customers", "users", "retention", "github_stars", "open_roles", "stage", "setback", "exit")

_PRESS_WIRES = {"businesswire.com", "prnewswire.com", "globenewswire.com", "accesswire.com", "einpresswire.com"}
_NOT_SOURCES = {"linkedin.com", "localhost"}
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE = re.compile(r"\+?\d?[\s(.-]{0,2}\d{3}[\s).-]{1,2}\d{3}[\s.-]\d{4}\b")


# --- stages --------------------------------------------------------------------

STAGE_RANK = {"pre seed": 0, "seed": 1, "series a": 2, "series b": 3, "series c": 4, "series d": 5}
_EXIT_STAGES = {"ipo": "public", "public": "public", "post ipo": "public", "acquisition": "acquired", "acquired": "acquired"}


def stage_name(value: Any) -> str:
    """One spelling for a stage: 'Series-A' and 'series_a' -> 'series a'."""
    return " ".join(str(value or "").lower().replace("-", " ").replace("_", " ").split())


def stage_rank(value: Any) -> Optional[int]:
    """0 for pre-seed up to 5 for Series D and everything later. None for a label that does not say:
    the boards use 'growth', 'other' and 'series unknown' for a 9-person company and an 800-person one."""
    name = stage_name(value)
    if name == "private equity":
        return 5
    match = re.match(r"(pre seed|seed|series [a-z])\b", name)
    if not match:
        return None
    return STAGE_RANK.get(match.group(1), 5 if match.group(1) > "series d" else None)


def exit_of(stage: Any) -> Optional[str]:
    return _EXIT_STAGES.get(stage_name(stage))


# --- validation of researched facts ----------------------------------------------

_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mm": 1e6, "mn": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9,
          "billion": 1e9, "t": 1e12, "trillion": 1e12}
_FIGURE = re.compile(r"(?i)(\d[\d,]*(?:\.\d+)?)\s*(thousand|million|billion|trillion|mm|mn|bn|[kmbt])?(?![a-wyz])")   # the x in "grew 10x" is allowed


def figures(text: str) -> List[float]:
    """Every number in a sentence, scaled: '$1.5B from 3 funds' -> [1.5e9, 3]."""
    found = []
    for match in _FIGURE.finditer(text or ""):
        found.append(float(match.group(1).replace(",", "")) * _SCALE.get((match.group(2) or "").lower(), 1))
    return found


def _states(metric: str, value: float, text: str) -> bool:
    """Does the sentence itself give this figure? Catches a slipped zero before it is scored."""
    near = lambda a, b: abs(a - b) <= 0.03 * max(abs(a), abs(b))  # noqa: E731
    for number in figures(text):
        if near(number, value):
            return True
        # Growth is stored as a multiple; '150%' growth is 2.5 times.
        if metric in ("revenue_growth", "headcount_growth") and near(1 + number / 100.0, value):
            return True
    return False


def validate(raw: Any, company: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Check researched facts before any is stored. Returns (clean facts, problems); store only if no problems."""
    items = raw.get("facts") if isinstance(raw, dict) else raw
    if not isinstance(items, list) or not items:
        return [], ['the file must hold {"facts": [ ... ]} with at least one fact']
    clean: List[Dict[str, Any]] = []
    problems: List[str] = []
    for index, item in enumerate(items, 1):
        found, errors = _validate_one(item, company)
        problems += [f"fact {index}: {error}" for error in errors]
        if found:
            clean.append(found)
    return clean, problems


def _validate_one(item: Any, company: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    if not isinstance(item, dict):
        return None, ["is not an object"]
    errors: List[str] = []
    allowed = {"metric", "value", "stage", "led", "text", "url", "date", "kind"}
    extra = sorted(set(item) - allowed)
    if extra:
        errors.append(f"unknown field(s) {', '.join(extra)}"
                      + ("; facts are scored by seek, never by hand" if "score" in extra else ""))
    metric = item.get("metric")
    if metric not in METRICS or metric == "open_roles":
        return None, errors + [f"metric {metric!r} is not one of: " + ", ".join(m for m in METRICS if m != "open_roles")]
    text = " ".join(str(item.get("text") or "").split())
    if not 12 <= len(text) <= 400:
        errors.append("text must be one sentence (12 to 400 characters) saying what the source says")
    if _EMAIL.search(text) or _PHONE.search(text):
        errors.append("text holds an email address or a phone number; company facts never do")
    url = str(item.get("url") or "").strip()
    parts = urlsplit(url)
    host = domain_of(url)
    if parts.scheme not in ("http", "https") or not host:
        errors.append("url must be the http(s) page that states it")
    elif host in _NOT_SOURCES:
        errors.append(f"{host} is not a source seek accepts")
    kind = item.get("kind")
    if kind not in ("reported", "claimed"):
        errors.append("kind must be 'reported' (a third party says so) or 'claimed' (the company says so)")
    elif kind == "reported" and host and (host == (company.get("domain") or "") or host in _PRESS_WIRES):
        errors.append(f"{host} is the company speaking, so kind must be 'claimed'")
    date = item.get("date")
    if date in (None, ""):
        date = None
        if metric in DATED:
            errors.append(f"'{metric}' needs a date (YYYY-MM-DD): when it was true, or the source's publication date")
    elif not re.match(r"^\d{4}-\d{2}-\d{2}$", str(date)) or not parse_date(date):
        errors.append(f"date {date!r} is not YYYY-MM-DD")
    elif str(date) > today():
        errors.append(f"date {date} is in the future")
    value = item.get("value")
    number: Optional[float] = None
    label: Optional[str] = None
    if metric in NUMBERS:
        low, high = NUMBERS[metric]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append(f"'{metric}' needs a number in value")
        elif not low <= value <= high:
            errors.append(f"'{metric}' of {value:g} is outside {low:g} to {high:g}")
        elif not _states(metric, float(value), text):
            errors.append(f"text does not state the figure {value:g}")
        else:
            number = float(value)
        if metric == "round" and item.get("stage"):
            label = stage_name(item["stage"])
            if stage_rank(label) is None:
                errors.append(f"stage {item['stage']!r} is not a round: use pre seed, seed, series a, series b ...")
    else:
        label = " ".join(str(value or "").split())
        choices = LABELS[metric]
        if choices:
            label = label.lower()
            if label not in choices:
                errors.append(f"'{metric}' must be one of: " + ", ".join(choices))
        elif not label:
            errors.append(f"'{metric}' needs a name in value")
        elif metric == "stage":
            label = stage_name(label)
            if stage_rank(label) is None:
                errors.append(f"stage {value!r} does not say how early the company is")
        elif metric == "investor" and company_key(label) not in company_key(text):
            errors.append(f"text does not name the investor {label}")
    if item.get("led") and metric != "investor":
        errors.append("'led' belongs to an investor fact")
    if errors:
        return None, errors
    return {"metric": metric, "value": number, "label": label, "led": 1 if item.get("led") else 0, "text": text,
            "url": url, "fact_date": date, "kind": kind}, []


# --- storage -----------------------------------------------------------------------

def _insert(conn: sqlite3.Connection, company_id: int, origin: str, fact: Dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO company_facts (company_id, metric, value, label, led, text, url, job_id, fact_date, kind, origin, "
        "recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (company_id, fact["metric"], fact.get("value"), fact.get("label"), int(fact.get("led") or 0), fact["text"],
         fact.get("url"), fact.get("job_id"), fact.get("fact_date"), fact["kind"], origin, now_iso()))


def add_researched(conn: sqlite3.Connection, company_id: int, found: List[Dict[str, Any]]) -> int:
    """Store validated facts. The same metric from the same page replaces what that page said before."""
    for fact in found:
        sql = "DELETE FROM company_facts WHERE company_id = ? AND origin = 'research' AND metric = ? AND url = ?"
        args: List[Any] = [company_id, fact["metric"], fact["url"]]
        if fact["metric"] in LABELS or fact["metric"] == "round":
            sql += " AND COALESCE(label, '') = ?"
            args.append(fact.get("label") or "")
        elif fact.get("fact_date"):   # one article can give two dated readings of a figure
            sql += " AND fact_date = ?"
            args.append(fact["fact_date"])
        conn.execute(sql, args)
        _insert(conn, company_id, "research", fact)
    conn.commit()
    return len(found)


def remove(conn: sqlite3.Connection, company_id: int, fact_id: int) -> bool:
    cur = conn.execute("DELETE FROM company_facts WHERE id = ? AND company_id = ? AND origin = 'research'",
                       (fact_id, company_id))
    conn.commit()
    return cur.rowcount > 0


def for_company(conn: sqlite3.Connection, company_id: int) -> List[Dict[str, Any]]:
    return db.rows(conn, "SELECT * FROM company_facts WHERE company_id = ? ORDER BY id", (company_id,))


# --- facts stated in postings ---------------------------------------------------------

_MONEY = r"\$\s?(?P<{0}>\d[\d,]*(?:\.\d+)?)\s?\+?\s?(?P<{0}_unit>thousand|million|billion|[kmb]n?)\b\s?\+?"
_AMOUNT = _MONEY.format("amount")
_ROUND_NAME = r"(?P<stage>pre-?\s?seed|seed|series\s+[a-h])\b"
_RAISE_TOTAL = re.compile(
    r"(?i)(?:raised|total (?:funding|raised) (?:to|of)|funding to|have raised|backed by|with)\s+(?:a total of\s+)?"
    r"(?:over|more than|nearly|about|approximately|around|~|\+)*\s*" + _AMOUNT
    + r"(?=(?P<after>[^.;\n]{0,60}))")
_ROUND_A = re.compile(r"(?i)" + _AMOUNT + r"\s*(?:\(?usd\)?\s*)?(?:in\s+)?(?:our\s+|a\s+)?" + _ROUND_NAME)
_ROUND_B = re.compile(r"(?i)" + _ROUND_NAME + r"\s*(?:round|financing|funding)?\s*(?:\(|of|:|,|[-–—])\s*" + _AMOUNT + r"(?!\s*(?:post[- ]money\s+)?valuation)")
_VALUATION = re.compile(r"(?i)(?:valued at|valuation (?:of|was|at|to)|valuing (?:us|the company|it) at)\s+(?:over|more than|about|~)?\s*"
                        + _AMOUNT + r"|" + _MONEY.format("before") + r"\s+(?:post[- ]money\s+)?valuation\b")
_REVENUE = re.compile(
    r"(?i)" + _AMOUNT + r"\s*(?:in\s+|of\s+)?(?:annual(?:ized|ised)?\s+)?(?:recurring\s+revenue|arr\b|(?:annual(?:ized|ised)?\s+)?"
    r"(?:revenue\s+)?run[- ]?rate|(?:annual(?:ized|ised)?\s+)?revenue\b)")
_GROWTH = re.compile(
    r"(?i)(?:revenue|arr|run rate|business|we(?:'ve|’ve| have)?|company)\b[^.;\n$]{0,40}?\b(?:grow(?:n|ing|th)?|grew|up|increas\w+|scal\w+|expand\w+)\b"
    r"[^.;\n$]{0,30}?(?P<times>\d+(?:\.\d+)?)\s?x(?P<after>[^.;\n]{0,50})|"
    r"(?P<times2>\d+(?:\.\d+)?)\s?x\s+(?:revenue\s+)?(?:growth|year[- ]over[- ]year|yoy)(?P<after2>[^.;\n]{0,40})")
_A_YEAR = re.compile(r"(?i)\b(year|yoy|12 months|twelve months|annual)")
_NOT_YET = re.compile(r"(?i)\b(help (?:us )?|on track|path to|goal|target|aim|next|will|plan to|going to|scale (?:us )?to|from \$?\d+\S* to|"
                      r"want to|if you|you(?:'ve|’ve| have)|experience|companies with|customers with|startups (?:with|that)|potential)\b")
_COUNT = (r"(?P<count>\d[\d,]*(?:\.\d+)?)\s?(?P<count_unit>k|m|million|thousand|billion)?\s?\+?\s+"
          r"(?:of the |paying |active |enterprise |global |leading |happy |monthly |weekly |daily )*")
_CUSTOMERS = re.compile(r"(?i)(?:trusted by|used by|customer base of|serv(?:e|es|ing)|work(?:s|ing)? with|includes|chosen by|choice for|"
                        r"more than|over|for|with|by)\s+(?:more than |over |nearly |about |~)?" + _COUNT
                        + r"(?P<who>customers|companies|businesses|organi[sz]ations|enterprises|teams|brands)\b"
                        r"(?P<tail>[^.;\n]{0,60})")
_USERS = re.compile(r"(?i)(?:trusted by|used by|more than|over|with|by|reach(?:es|ed)?|have|are)\s+(?:now\s+)?(?:more than |over |nearly |about |~)?"
                    + _COUNT + r"(?:users|developers|people use)\b")
_RETENTION = re.compile(r"(?i)(?P<pct>\d{2,3})\s?%\s*\+?\s*(?:net (?:revenue |dollar )?retention|nrr|ndr)\b")
_NAMED = re.compile(
    r"(?:[Cc]ustomers|[Cc]lients|[Tt]rusted by|[Uu]sed by|[Cc]ompanies|[Tt]eams|[Ee]nterprises|[Oo]rganizations|[Bb]rands)"
    r"(?:\s+(?:[a-z]+\s+){0,5}?)?(?:like|such as|including|include|—including|–including|by|at)\s+"
    r"(?P<names>[A-Z][\w.&'’-]*(?:\s+[A-Z][\w.&'’-]*){0,3}(?:\s?(?:,|and|&)\s?(?:and\s+)?[A-Z][\w.&'’-]*(?:\s+[A-Z][\w.&'’-]*){0,3}){1,12})")
_FOUNDED = re.compile(r"(?i)\b(?:founded|started|established|launched)\s+in\s+(?P<year>20\d\d|19[89]\d)\b")
_PEOPLE = re.compile(r"(?i)\b(?:we(?:'re|’re| are)|now|currently|company of|team of|startup of|~)\s*(?:a\s+)?(?:team of\s+)?(?:about |around |over |~)?"
                     r"(?P<size>\d{1,4})[+]?[- ]?(?:people|person(?: team| company| startup)?|employees)\b")
_TEAM = re.compile(r"(?i)\b(?:our (?:early |founding )?team|the team|team|founders?|founded by|co-?founders?|we(?:'re|’re| are) a team)\b"
                   r"[^.\n]{0,60}?\b(?:from|includes?|ex-|alumni|alums|previously|formerly|behind|veterans of|engineers? at)\b[^.\n]{0,200}")
_PEDIGREE = re.compile(
    r"\b(OpenAI|Anthropic|DeepMind|Google Brain|FAIR|Meta AI|Stripe|Palantir|Jane Street|Citadel(?: Securities)?|"
    r"Two Sigma|Hudson River Trading|SpaceX|Tesla|Databricks|Snowflake|Scale AI|Ramp|Figma|Notion|Cognition|Cursor|NVIDIA|Nvidia|"
    r"Waymo|Airbnb|Uber|Dropbox|Vercel|Datadog|Cloudflare|Plaid|Coinbase|Rippling|Brex|Snorkel|Perplexity|Mercor|Apple|Google|Meta|"
    r"Facebook|Microsoft|Amazon|AWS|Netflix|Stanford|MIT|Berkeley|Harvard|Princeton|Carnegie Mellon|CMU|Caltech|Oxford|Cambridge)\b")
_STAGE_SAID = re.compile(r"(?i)\b(?:we(?:'re|’re| are)|is|as|our)\s+(?:now\s+)?an?\s+(?:[\w-]+,?\s+){0,4}?" + _ROUND_NAME
                         + r"\s*(?:-?stage\s*)?(?:startup|company|business|team)")
_LISTED = re.compile(r"\((?:NASDAQ|Nasdaq|NYSE)\s*:\s*[A-Z]{1,5}\)|\bpublicly traded company\b")
_REPEAT = re.compile(r"(?i)\b(?:(?:second|third|two|three|2nd|3rd|2x|3x)[- ]time|repeat|serial|\dx(?: YC)?)\s+(?:founders?|entrepreneurs?)\b")
_SOLD = re.compile(r"(?i)\b(?:successful exits?|prior exits?|previous exits?|\dx (?:[\w-]+ ){0,2}exits?|sold (?:their|his|her) (?:last|previous|first))")
_MADE = re.compile(r"(?i)\b(?:founded by|our (?:early |founding )?team|founders?|our ceo|our cto)\b[^.\n]{0,60}"
                   r"\b(?:team behind|creators? of|original authors? of|co-?creators? of|inventors? of)\b")
_ORDINARY_WORDS = {"the", "our", "we", "ai", "series", "fortune", "top", "new", "and"}
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)|https?://\S+")
_GENERIC_NAME = {"ai", "labs", "lab", "inc", "systems", "web", "technologies", "technology", "hq", "health", "security",
                 "software", "io", "app", "company", "robotics", "data", "the"}


def _usd(match: "re.Match[str]", group: str = "amount") -> float:
    unit = (match.group(group + "_unit") or "").lower()
    return float(match.group(group).replace(",", "")) * _SCALE.get(unit, _SCALE.get(unit[:1], 1))


def _count(match: "re.Match[str]") -> float:
    return float(match.group("count").replace(",", "")) * _SCALE.get((match.group("count_unit") or "").lower(), 1)


def names_the_company(name: str, text: str) -> bool:
    """Is this posting about this company? Board names collide, and a figure from another company's
    posting is worse than none."""
    words = re.findall(r"[a-z0-9]+", (name or "").lower())
    flat = re.sub(r"[^a-z0-9]+", " ", (text or "").lower())
    while words:
        if re.search(r"\b" + r"\s?".join(re.escape(w) for w in words) + r"\b", flat):
            return True
        if len(words) == 1 or words[-1] not in _GENERIC_NAME:
            return False
        words = words[:-1]
    return False


def _sentences(text: str) -> Iterable[str]:
    for line in _LINK.sub(lambda m: m.group(1) or "", text or "").split("\n"):
        line = " ".join(line.replace("**", "").replace("\\~", "~").split()).strip(" -*•/")
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", line):
            if 12 <= len(sentence) <= 1200:
                yield sentence


def _quote(sentence: str, start: int, end: int, limit: int = 240) -> str:
    """The part of a sentence around a match, cut at word boundaries."""
    if len(sentence) <= limit:
        return sentence
    left = max(0, min(start - 60, len(sentence) - limit))
    piece = sentence[left: max(left + limit, end)]
    if left:
        piece = "… " + piece.split(" ", 1)[-1]
    if left + limit < len(sentence):
        piece = piece.rsplit(" ", 1)[0] + " …"
    return piece


def from_text(name: str, text: str, overrides: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """Facts a posting states about its own company. Patterns are narrow: a missed fact costs a
    little coverage, a wrong one costs trust."""
    if not text or not names_the_company(name, text):
        return []
    found: List[Dict[str, Any]] = []

    def add(metric: str, sentence: str, match: "re.Match[str]", value: Optional[float] = None,
            label: Optional[str] = None) -> None:
        low, high = NUMBERS.get(metric, (None, None))
        if value is not None and not (low <= value <= high):
            return
        found.append({"metric": metric, "value": value, "label": label, "led": 0, "kind": "claimed",
                      "text": _quote(sentence, match.start(), match.end())})

    for sentence in _sentences(text):
        if _EMAIL.search(sentence):
            continue
        if "$" in sentence:
            for pattern in (_ROUND_A, _ROUND_B):
                for m in pattern.finditer(sentence):
                    add("round", sentence, m, _usd(m), stage_name(m.group("stage")).replace("preseed", "pre seed"))
            for m in _RAISE_TOTAL.finditer(sentence):
                after = m.group("after").lower()
                if re.match(r"\s*(?:\(?usd\)?\s*)?(?:in\s+)?(?:our\s+|a\s+)?(?:pre-?\s?seed|seed|series\s+[a-h])\b", after):
                    continue    # that is one round, read above
                if re.match(r"\s*(?:at|on) an? \$", after):
                    add("round", sentence, m, _usd(m))
                    continue
                if re.search(r"(?i)\b(raised|funding)\b", m.group(0)) or re.search(r"\b(funding|investors|raised|vcs)\b", after):
                    if not _NOT_YET.search(sentence[max(0, m.start() - 40): m.start()]):
                        add("total_raised", sentence, m, _usd(m))
            for m in _VALUATION.finditer(sentence):
                if not re.search(r"(?i)co-?founder|prior|previous company", sentence[:m.start()]):
                    add("valuation", sentence, m, _usd(m, "amount" if m.group("amount") else "before"))
            for m in _REVENUE.finditer(sentence):
                lead = sentence[max(0, m.start() - 45): m.start()]
                if not _NOT_YET.search(lead) and "(" not in lead[-12:] and not re.search(r"(?i)in new|for (?:our |a )?(?:single )?customer", sentence):
                    add("revenue", sentence, m, _usd(m))
        for m in _GROWTH.finditer(sentence):
            after = m.group("after") or m.group("after2") or ""
            if (_A_YEAR.search(after) or _A_YEAR.search(m.group(0))) and not _NOT_YET.search(sentence[max(0, m.start() - 30): m.end()]):
                add("revenue_growth", sentence, m, float(m.group("times") or m.group("times2")))
        for m in _CUSTOMERS.finditer(sentence):
            lead = sentence[max(0, m.start() - 30): m.start() + 12]
            if not _NOT_YET.search(lead) and not re.match(r"(?i)\s*fortune", m.group("tail")) and _count(m) >= 5 \
                    and "fortune" not in sentence[max(0, m.start() - 12): m.end()].lower():
                if m.group("who").lower() != "teams" or "trusted" in m.group(0).lower() or "used by" in m.group(0).lower():
                    add("customers", sentence, m, _count(m))
        for m in _USERS.finditer(sentence):
            if _count(m) >= 1000 and not _NOT_YET.search(sentence[max(0, m.start() - 30): m.start()]):
                add("users", sentence, m, _count(m))
        for m in _RETENTION.finditer(sentence):
            add("retention", sentence, m, float(m.group("pct")))
        for m in _NAMED.finditer(sentence):
            names = [n.strip(" .") for n in re.split(r",|\band\b|&", m.group("names"))]
            names = [n for n in names if len(n) > 1 and n.split()[0].lower() not in _ORDINARY_WORDS
                     and company_key(n) != company_key(name)]
            if len(names) >= 2 and re.search(r"(?i)customer|client|trusted|used by|build on|rely on|love|\buse\b|work with|serve|partner", sentence) \
                    and not re.search(r"(?i)experience|familiar|background|backed|investor|ex-|alumni|came from|team from|\bwas an?\b|previous", sentence):
                add("named_customers", sentence, m, label=", ".join(names[:12]))
        m = _STAGE_SAID.search(sentence)
        if m:
            add("stage", sentence, m, label=stage_name(m.group("stage")))
        m = _LISTED.search(sentence)
        if m and names_the_company(name, sentence[:m.start()]) and not re.search(r"(?i)customer|acquired|sold to|such as", sentence):
            add("exit", sentence, m, label="public")
        m = _REPEAT.search(sentence)
        if m and not re.search(r"(?i)\b(you|bonus|ideal|experience working)\b", sentence):
            add("founder", sentence, m, label="exit" if _SOLD.search(sentence) else "repeat")
        m = _MADE.search(sentence)
        if m:
            add("founder" if re.match(r"(?i)found", m.group(0)) else "team", sentence, m, label="renowned")
        for m in _FOUNDED.finditer(sentence):
            if not re.search(r"(?i)customer|acquired|parent", sentence[:m.start()]):
                add("founded", sentence, m, float(m.group("year")))
        for m in _PEOPLE.finditer(sentence):
            if int(m.group("size")) >= 2 and not re.search(r"(?i)\b(you|lead|manage|report|engineering|department)\b", sentence[max(0, m.start() - 40): m.end() + 20]):
                add("team_size", sentence, m, float(m.group("size")))
        for m in _TEAM.finditer(sentence):
            places = sorted(set(_PEDIGREE.findall(m.group(0))))
            if len(places) >= 2 and not re.search(r"(?i)customers|backed|investors|you(?:'ll|’ll| will)|experience with", m.group(0)):
                add("team", sentence, m, label="elite")
                break
    rated = investors.rate([], text, overrides)
    for row in rated:
        quote = f"The posting names {row['name']} as an investor"
        for sentence in _sentences(text):
            if row["name"] in [r["name"] for r in investors.rate([], sentence, overrides)]:
                at = max(0, sentence.find(row["name"].split()[0]))
                quote = _quote(sentence, at, at + 20)
                break
        found.append({"metric": "investor", "value": None, "label": row["name"], "led": int(row["led"]),
                      "kind": "claimed", "text": quote})
    return found


def gather_postings(conn: sqlite3.Connection, overrides: Optional[Dict[str, str]] = None,
                    company_id: Optional[int] = None) -> int:
    """Re-read every stored posting for facts. Replaces what an earlier reading found. Offline."""
    where, args = (" AND c.id = ?", [company_id]) if company_id else ("", [])
    jobs = db.rows(conn, "SELECT j.id, j.company_id, j.url, j.description, j.posted_at, j.first_seen, c.name "
                         "FROM jobs j JOIN companies c ON c.id = j.company_id "
                         "WHERE length(j.description) > 200" + where + " ORDER BY COALESCE(j.posted_at, j.first_seen)", args)
    best: Dict[int, Dict[Tuple[Any, ...], Dict[str, Any]]] = {}
    seen: Dict[Tuple[int, str], List[Dict[str, Any]]] = {}
    for job in jobs:
        for fact in seen.setdefault((job["company_id"], job["description"]), from_text(job["name"], job["description"], overrides)):
            # Oldest first, so the newest posting that repeats a claim dates it.
            key = (fact["metric"], fact.get("value"), fact.get("label"))
            stamp = (job["posted_at"] or job["first_seen"])[:10]
            led = fact["led"] or best.get(job["company_id"], {}).get(key, {}).get("led", 0)
            best.setdefault(job["company_id"], {})[key] = dict(
                fact, led=led, job_id=job["id"], url=job["url"], fact_date=min(stamp, today()))
    conn.execute("DELETE FROM company_facts WHERE origin = 'posting'" + (" AND company_id = ?" if company_id else ""), args)
    stored = 0
    for cid, found in best.items():
        for fact in found.values():
            _insert(conn, cid, "posting", fact)
            stored += 1
    conn.commit()
    return stored


# --- the YC directory and the trend --------------------------------------------------------

def gather_directory(conn: sqlite3.Connection) -> Dict[str, int]:
    """Check every company matched to the YC directory, and record what the directory says now.

    A company that is hiring cannot be one the directory lists as inactive, so such a match was a
    shared name: the details copied from it are cleared.
    """
    result = {"read": 0, "unmatched": 0}
    for row in db.rows(conn, "SELECT * FROM companies WHERE yc_batch IS NOT NULL OR yc_slug IS NOT NULL"):
        entry = company_mod.yc_lookup(row["name"])
        if not entry:
            continue
        same_site = bool(row.get("domain")) and domain_of(entry.get("website") or "") == row["domain"]
        if row.get("yc_slug") and entry.get("slug") != row["yc_slug"] and not same_site:
            continue
        if entry.get("status") == "Inactive" or (entry.get("status") in ("Acquired", "Public") and not same_site):
            cleared = ["yc_batch", "yc_slug"]
            cleared += [f for f in ("team_size", "one_liner", "website") if row.get(f) and row[f] == entry.get(f)]
            conn.execute("UPDATE companies SET " + ", ".join(f"{f} = NULL" for f in cleared) + " WHERE id = ?", (row["id"],))
            conn.execute("DELETE FROM company_history WHERE company_id = ? AND source = 'yc'", (row["id"],))
            conn.execute("DELETE FROM company_facts WHERE company_id = ? AND origin = 'directory'", (row["id"],))
            result["unmatched"] += 1
            continue
        result["read"] += 1
        url = f"https://www.ycombinator.com/companies/{entry.get('slug')}"
        conn.execute("DELETE FROM company_facts WHERE company_id = ? AND origin = 'directory'", (row["id"],))
        status = {"Acquired": "acquired", "Public": "public"}.get(entry.get("status") or "")
        if status:
            _insert(conn, row["id"], "directory", {"metric": "exit", "label": status, "url": url, "kind": "measured",
                                                   "text": f"The YC directory lists it as {status}"})
        if isinstance(entry.get("team_size"), int) and entry["team_size"] > 0:
            add_history(conn, row["id"], "team_size", entry["team_size"], "yc")
    conn.commit()
    return result


def add_history(conn: sqlite3.Connection, company_id: int, metric: str, value: float, source: str,
                seen_on: Optional[str] = None) -> None:
    """One dated reading. An unchanged value is written once a week at most, so the table stays small."""
    seen_on = seen_on or today()
    last = db.one(conn, "SELECT seen_on, value FROM company_history WHERE company_id = ? AND metric = ? AND source = ? "
                        "AND seen_on < ? ORDER BY seen_on DESC LIMIT 1", (company_id, metric, source, seen_on))
    if last and last["value"] == value and (parse_date(seen_on) or "")[:10] < _plus_days(last["seen_on"], 7):
        return
    conn.execute("INSERT INTO company_history (company_id, metric, source, seen_on, value) VALUES (?, ?, ?, ?, ?) "
                 "ON CONFLICT(company_id, metric, source, seen_on) DO UPDATE SET value = excluded.value",
                 (company_id, metric, source, seen_on, value))


def _plus_days(date: str, days: int) -> str:
    from datetime import datetime, timedelta
    return (datetime.strptime(date, "%Y-%m-%d") + timedelta(days=days)).strftime("%Y-%m-%d")


def record_boards(conn: sqlite3.Connection) -> int:
    """Write down how many roles each watched board lists, dated by when the board was read."""
    written = 0
    links = board_companies(conn)
    for board in db.rows(conn, "SELECT * FROM boards WHERE last_count IS NOT NULL AND last_scan IS NOT NULL"):
        company_id = links.get(f"{board['ats']}:{board['token']}".lower())
        if company_id:
            add_history(conn, company_id, "open_roles", board["last_count"], f"{board['ats']}:{board['token']}".lower(),
                        board["last_scan"][:10])
            written += 1
    conn.commit()
    return written


def board_companies(conn: sqlite3.Connection) -> Dict[str, int]:
    """Which company each watched board belongs to. The board's own name decides, then its postings."""
    links: Dict[str, int] = {}
    for row in db.rows(conn, "SELECT DISTINCT uid, company_id FROM jobs WHERE uid LIKE '%:%:%'"):
        links.setdefault(":".join(row["uid"].split(":")[:2]).lower(), row["company_id"])
    for row in db.rows(conn, "SELECT b.ats, b.token, b.company_name FROM boards b"):
        found = db.one(conn, "SELECT id FROM companies WHERE key = ?", (company_key(row["company_name"]),))
        if found:
            links[f"{row['ats']}:{row['token']}".lower()] = found["id"]
    return links


def history_for(conn: sqlite3.Connection, company_id: int) -> List[Dict[str, Any]]:
    return db.rows(conn, "SELECT metric, source, seen_on, value FROM company_history WHERE company_id = ? "
                         "ORDER BY metric, source, seen_on", (company_id,))


def parse_file(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError as err:
        raise ValueError(f"that is not JSON: {err}") from None
