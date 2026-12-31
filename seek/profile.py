"""The search profile and the scoring that ranks postings against it.

Scoring is deterministic keyword matching on purpose: it is cheap, explainable and
repeatable. The agent reading the shortlist makes the final judgment call.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from . import config
from .util import company_key, days_since

DEFAULT_PROFILE: Dict[str, Any] = {
    "name": "",
    "email": "",
    "links": {},
    "graduation": "",
    "targets": {
        "roles": [
            "software engineer", "software developer", "swe", "sde", "backend", "full stack", "fullstack",
            "infrastructure", "platform engineer", "ml engineer", "machine learning engineer", "ai engineer",
            "research engineer", "founding engineer", "product engineer", "forward deployed",
            "member of technical staff", "systems engineer", "data engineer",
        ],
        "levels": ["new_grad"],
        "locations": ["San Francisco", "SF", "Bay Area", "New York", "NYC", "Remote"],
        "remote_ok": True,
        "interests": [],
        "skills": [],
        "max_team_size": 1000,
        "min_score": 55,
    },
    "exclude": {
        "title": ["senior", "sr", "staff", "principal", "lead", "manager", "director", "head", "vp", "phd"],
        "companies": [],
        "keywords": [],
    },
    "pitch": {"intro": "", "proof": [], "link": "", "ask": ""},
}

# Titles that contain "engineer" but are a different job.
_OFF_DISCIPLINE = re.compile(
    r"(?i)\b(sales|mechanical|electrical|civil|hardware|support|customer success|field|manufacturing|"
    r"process|quality|test technician|rf|optical|structural|chemical|industrial|thermal|propulsion|"
    r"firmware technician|recruit\w*|account|marketing)\b"
)
_ENGINEERISH = re.compile(r"(?i)\b(engineer|engineering|developer|programmer|swe|sde|technical staff)\b")
_NEW_GRAD = re.compile(
    r"(?i)(new[\s-]?grad|new college grad|university grad|recent grad|early[\s-]career|entry[\s-]level|"
    r"\bjunior\b|\bjr\b|\bgraduate\b|\bcampus\b|(?:engineer|developer) (?:i|1)(?![\w+])|\bl3\b|\bnew grads ok\b|"
    r"\b202[6-8] (start|grad)|class of 202[6-8])"
)
_INTERN = re.compile(r"(?i)\b(intern|interns|internship|co-?op|apprentice\w*|working student)\b")
_ABROAD = re.compile(
    r"(?i)\b(india|canada|europe|emea|apac|latam|uk|united kingdom|london|berlin|germany|france|paris|"
    r"amsterdam|netherlands|spain|portugal|poland|ireland|dublin|israel|tel aviv|singapore|japan|tokyo|"
    r"australia|sydney|brazil|mexico|toronto|vancouver|montreal|bangalore|bengaluru|hyderabad|cet|gmt|"
    r"switzerland|zurich|sweden|stockholm|china|korea|seoul|dubai|uae|africa|asia)\b")
_HOME = re.compile(
    r"(?i)\b(us|usa|u\.s\.|united states|americas?|amer|north america|worldwide|global|anywhere|"
    r"san francisco|sf|bay area|new york|nyc|seattle|boston|austin|los angeles|chicago|denver|"
    r"[a-z .]+, (?:ca|ny|wa|tx|ma|co|il))\b")
_YEARS = re.compile(r"(?i)(\d{1,2})\s*\+?\s*(?:-|to|–)?\s*(?:\d{1,2})?\s*\+?\s*(?:years|yrs)")


def load(path: Optional[str] = None) -> Dict[str, Any]:
    """Read profile.json and fill any missing section from the defaults."""
    target = config.profile_path() if path is None else path
    try:
        with open(target, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        data = {}
    merged = json.loads(json.dumps(DEFAULT_PROFILE))
    for key, value in data.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value
    return merged


def _word_in(needle: str, haystack: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(needle.lower()) + r"(?![a-z0-9])", haystack) is not None


def min_years_required(text: str, need_context: bool = True) -> Optional[int]:
    """Smallest 'N years' figure found in a posting, or None.

    With need_context, a figure only counts when experience-style wording sits near it,
    so '10 years of company history' is ignored. Short level hints pass need_context=False.
    """
    found = []
    for match in _YEARS.finditer(text or ""):
        years = int(match.group(1))
        if years > 20:
            continue
        window = (text[max(0, match.start() - 80): match.end() + 80]).lower()
        if not need_context or re.search(r"experience|professional|industry|building|working|background", window):
            found.append(years)
    return min(found) if found else None


def dedup_key(company: str, title: str) -> str:
    """Same role posted through two channels should collapse to one key."""
    cleaned = re.sub(r"\(.*?\)|\[.*?\]", " ", (title or "").lower())
    cleaned = re.sub(r"[^a-z0-9+#]+", " ", cleaned)
    cleaned = re.sub(r"\b(remote|hybrid|onsite|on site|usa|us|sf|nyc|new york|san francisco|bay area)\b", " ", cleaned)
    return company_key(company) + "|" + " ".join(cleaned.split())


def score_job(job: Dict[str, Any], profile: Dict[str, Any]) -> Tuple[int, List[str]]:
    """Score one posting from 0 to 100 and say why. A score of 0 means a hard exclusion."""
    targets = profile.get("targets", {})
    exclude = profile.get("exclude", {})
    levels = set(targets.get("levels") or [])
    title = (job.get("title") or "").strip()
    title_l = title.lower()
    description = job.get("description") or ""
    level_hint = (job.get("level_hint") or "").lower()
    company = job.get("company") or job.get("company_name") or ""
    reasons: List[str] = []

    if company_key(company) in {company_key(c) for c in exclude.get("companies", [])}:
        return 0, ["company is on the exclude list"]
    for word in exclude.get("title", []):
        if _word_in(word, title_l):
            return 0, [f"title contains '{word}'"]
    blob = " ".join([title_l, description.lower(), (job.get("one_liner") or "").lower(),
                     " ".join(job.get("tags") or []).lower()])
    for word in exclude.get("keywords", []):
        if _word_in(word, blob):
            return 0, [f"mentions excluded keyword '{word}'"]

    # Role
    score = 0
    strong = next((r for r in targets.get("roles", []) if _word_in(r, title_l)), None)
    if strong and not _OFF_DISCIPLINE.search(title):
        score += 25
        reasons.append(f"role: {strong}")
    elif _ENGINEERISH.search(title) and not _OFF_DISCIPLINE.search(title):
        score += 12
        reasons.append("role: engineering, not a listed title")
    else:
        return 0, ["title is not a target role"]

    # Level
    is_intern = bool(_INTERN.search(title_l)) or (job.get("employment_type") or "").lower().startswith("intern")
    if is_intern:
        if "intern" not in levels:
            return 0, ["internship, and the profile does not target internships"]
        score += 30
        reasons.append("level: internship")
    elif _NEW_GRAD.search(title_l) or _NEW_GRAD.search(level_hint):
        if "new_grad" in levels:
            score += 30
            reasons.append("level: new grad or early career")
        else:
            score += 5
    else:
        years = min_years_required(level_hint, need_context=False) if level_hint else None
        if years is None:
            years = min_years_required(description)
        if years is None:
            score += 8
            reasons.append("level: not stated")
        elif years <= 1:
            score += 22
            reasons.append(f"level: {years}+ years")
        elif years == 2:
            score += 12
            reasons.append("level: 2+ years")
        elif years <= 4:
            score -= 15
            reasons.append(f"level: asks {years}+ years")
        else:
            score -= 40
            reasons.append(f"level: asks {years}+ years")
        if levels == {"intern"}:
            score -= 20

    # Location
    location = (job.get("location") or "").lower()
    remote = bool(job.get("remote")) or "remote" in location
    matched = next((loc for loc in targets.get("locations", []) if _word_in(loc, location)), None)
    abroad = bool(_ABROAD.search(location)) and not _HOME.search(location)
    if abroad and targets.get("us_only", True) and (matched is None or matched.lower() == "remote"):
        score -= 15
        reasons.append(f"location: {job.get('location')} (outside the US)")
    elif matched:
        score += 15
        reasons.append(f"location: {matched}")
    elif remote and targets.get("remote_ok", True):
        score += 12
        reasons.append("location: remote")
    elif not location:
        score += 5
    else:
        score -= 10
        reasons.append(f"location: {job.get('location')} (not a target)")

    # Interests and skills
    interest_hits = [w for w in targets.get("interests", []) if _word_in(w, blob)]
    skill_hits = [w for w in targets.get("skills", []) if _word_in(w, blob)]
    bonus = min(12, 4 * len(interest_hits)) + min(5, len(skill_hits))
    if bonus:
        score += min(15, bonus)
        shown = (interest_hits + skill_hits)[:4]
        reasons.append("matches: " + ", ".join(shown))

    # Startup signal
    team_size = job.get("team_size")
    startup = 0
    if job.get("yc_batch"):
        startup += 6
        reasons.append(f"YC {job['yc_batch']}")
    if job.get("source") == "hn":
        startup += 5
    elif job.get("source") in ("greenhouse", "lever", "ashby", "workable") and not job.get("yc_batch"):
        startup += 4
        reasons.append("on your watchlist")
    investors = job.get("investors") or []
    if investors:
        if not job.get("yc_batch"):
            startup += 3
        reasons.append("backed by " + ", ".join(investors[:2]) + (f" +{len(investors) - 2}" if len(investors) > 2 else ""))
    stage = (job.get("stage") or "").lower().replace("-", " ").replace("_", " ")
    if stage.startswith(("pre seed", "seed", "series a")):
        startup += 3
        reasons.append(f"stage: {stage}")
    elif stage in ("ipo", "public", "acquisition", "acquired"):
        startup -= 6
        reasons.append("public or acquired company")
    if isinstance(team_size, int) and team_size > 0:
        if team_size <= 50:
            startup += 4
        elif team_size <= 200:
            startup += 2
        if team_size > int(targets.get("max_team_size") or 10**9):
            startup -= 10
            reasons.append(f"team of {team_size} is above the size cap")
    score += min(10, startup)

    # Recency
    age = days_since(job.get("posted_at"))
    if age is None:
        score += 3
    elif age <= 3:
        score += 10
        reasons.append("posted in the last 3 days")
    elif age <= 7:
        score += 8
    elif age <= 14:
        score += 6
    elif age <= 30:
        score += 4
    elif age <= 60:
        score += 2

    return max(1, min(100, score)), reasons
