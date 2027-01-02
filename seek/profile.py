"""The search profile and the scoring that ranks postings against it.

Scoring is deterministic keyword matching on purpose: it is cheap, explainable and
repeatable. The agent reading the shortlist makes the final judgment call.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from . import config, fields, quality
from .util import company_key, days_since

STILL_LISTED_DAYS = 14   # a posting its source showed this recently counts as open

DEFAULT_STAGES = quality.DEFAULT_STAGES     # the stages wanted when the profile names none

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
        "stages": list(DEFAULT_STAGES),
        "companies": [],
        "investor_tiers": {},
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
    r"(?i)\b(india|canada|europe|emea|apac|latam|latin america|south america|central america|uk|united kingdom|london|berlin|germany|france|paris|"
    r"amsterdam|netherlands|munich|hamburg|barcelona|madrid|lisbon|milan|italy|vienna|austria|prague|warsaw|krakow|"
    r"copenhagen|denmark|oslo|norway|helsinki|finland|bucharest|romania|tallinn|estonia|istanbul|turkey|taipei|taiwan|"
    r"shanghai|beijing|shenzhen|hong kong|bangkok|thailand|vietnam|jakarta|indonesia|manila|philippines|mumbai|delhi|"
    r"pune|chennai|gurgaon|gurugram|noida|buenos aires|argentina|bogota|colombia|chile|lagos|nigeria|nairobi|kenya|"
    r"spain|portugal|poland|ireland|dublin|israel|tel aviv|singapore|japan|tokyo|"
    r"australia|sydney|brazil|mexico|toronto|vancouver|montreal|bangalore|bengaluru|hyderabad|cet|gmt|"
    r"switzerland|zurich|sweden|stockholm|china|korea|seoul|dubai|uae|africa|asia)\b")
_HOME = re.compile(
    r"(?i)\b(us|usa|u\.s\.|united states|(?<!latin )(?<!south )(?<!central )americas?|amer|north america|worldwide|global|anywhere|"
    r"san francisco|sf|bay area|new york|nyc|seattle|boston|austin|los angeles|chicago|denver|"
    r"[a-z .]+, (?:ca|ny|wa|tx|ma|co|il))\b")
# Two-letter country codes, in capitals and standing alone between separators: "Remote - MX", "Lisbon, PT". Codes that
# are a US state's too (CA, CO, IN, DE ...) are left out, because "Remote, CO" is Colorado.
_COUNTRY = re.compile(
    r"(?:^|[(,;/|–-]\s*|(?i:\bremote)\s+)"
    r"(?:AE|AT|AU|BE|BG|BO|BR|CH|CL|CN|CR|CZ|DK|EC|EE|EG|ES|EU|FI|FR|GB|GR|GT|HK|HN|HR|HU|IE|JP|KE|KR|LT|LU|LV|MX|"
    r"NG|NI|NL|NO|NZ|PE|PH|PK|PL|PT|PY|RO|RS|SE|SG|SI|SK|SV|TH|TR|TW|UA|UK|UY|VE|VN|ZA)(?=\s*(?:$|[),;/|–-]))")
# Y Combinator writes countries this way, and there the shared codes are countries too: "IN / Remote (IN)" is India.
_YC_REMOTE = re.compile(r"(?:^|/ )([A-Z]{2}) / (?:.* / )?Remote \((?:[A-Z]{2}; )*\1\b")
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
    if (data.get("exclude") or {}).get("title") is None:
        merged["exclude"]["title"] = fields.default_title_exclusions(merged, merged["exclude"]["title"])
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


def _is_abroad(location: str) -> bool:
    """True when every place named is outside the US, as far as its words and country codes say."""
    return not _HOME.search(location) and bool(_ABROAD.search(location) or _COUNTRY.search(location) or _YC_REMOTE.search(location))


def score_job(job: Dict[str, Any], profile: Dict[str, Any]) -> Tuple[int, List[str]]:
    """Score one posting from 0 to 100 and say why. A score of 0 means a hard exclusion.

    The points, at most: the company 60 (`quality.py` scores it from 0 to 100), role 10, level 12,
    location 8, interests and skills 5, how recent 5, and 10 more for a company the person named.
    The company carries the most because a matching title at a weak company is not a good job. A wrong
    level or place costs more than any company can make up: a great company that wants five years of
    experience is still not hiring this person.

    `job["judge"]` is a function that returns the company's assessment and reasons, for a company seek
    has stored. Without it the company is judged from this posting alone.
    """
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
    strong = next((r for r in targets.get("roles", []) if _word_in(r, title_l)), None)
    for word in exclude.get("title", []):
        if _word_in(word, title_l) and not (strong and _word_in(word, strong.lower())):   # "product manager" was asked for
            return 0, [f"title contains '{word}'"]
    blob = " ".join([title_l, description.lower(), (job.get("one_liner") or "").lower(),
                     " ".join(job.get("tags") or []).lower()])
    for word in exclude.get("keywords", []):
        if _word_in(word, blob):
            return 0, [f"mentions excluded keyword '{word}'"]

    # Role
    score = 0
    engineering = fields.wants_engineering(profile)
    asked_for = bool(strong) and (strong in fields.other_roles(profile) or not _OFF_DISCIPLINE.search(title))
    if asked_for:
        score += 10
        reasons.append(f"role: {strong}")
    elif engineering and _ENGINEERISH.search(title) and not _OFF_DISCIPLINE.search(title):
        score += 5
        reasons.append("role: engineering, not a listed title")
    else:
        return 0, ["title is not a target role"]

    # Level
    is_intern = bool(_INTERN.search(title_l)) or (job.get("employment_type") or "").lower().startswith("intern")
    if is_intern:
        if "intern" not in levels:
            return 0, ["internship, and the profile does not target internships"]
        score += 12
        reasons.append("level: internship")
    elif _NEW_GRAD.search(title_l) or _NEW_GRAD.search(level_hint):
        if "new_grad" in levels:
            score += 12
            reasons.append("level: new grad or early career")
        else:
            score += 2
    else:
        years = min_years_required(level_hint, need_context=False) if level_hint else None
        if years is None:
            years = min_years_required(description)
        if years is None:
            score += 8 if "experienced" in levels else 4
            reasons.append("level: not stated")
        elif years == 0:
            score += 10
            reasons.append("level: no experience required")
        elif "experienced" in levels:
            have = targets.get("years")
            if not isinstance(have, int) or years <= have + 1:
                score += 12 if isinstance(have, int) and years >= have - 3 else 8
                reasons.append(f"level: asks {years}+ years" + (f", you have {have}" if isinstance(have, int) else ""))
            else:
                score -= 30
                reasons.append(f"level: asks {years}+ years, you have {have}")
        elif years <= 2:
            # The profile's levels are new grad and intern: no full-time years. Startups hire
            # new grads into roles that ask for one or two; three or more is a different hire.
            score += 6 if years == 1 else 4
            reasons.append(f"level: asks {years}+ years")
        elif years <= 4:
            score -= 30
            reasons.append(f"level: asks {years}+ years")
        else:
            score -= 45
            reasons.append(f"level: asks {years}+ years")
        if levels == {"intern"}:
            score -= 20

    # Location
    location = (job.get("location") or "").lower()
    remote = bool(job.get("remote")) or "remote" in location
    matched = next((loc for loc in targets.get("locations", []) if _word_in(loc, location)), None)
    abroad = _is_abroad(job.get("location") or "")
    if abroad and targets.get("us_only", True) and (matched is None or matched.lower() == "remote"):
        score -= 30
        reasons.append(f"location: {job.get('location')} (outside the US)")
    elif matched:
        score += 8
        reasons.append(f"location: {matched}")
    elif remote and targets.get("remote_ok", True):
        score += 6
        reasons.append("location: remote")
    elif not location:
        score += 2
    else:
        score -= 20
        reasons.append(f"location: {job.get('location')} (not a target)")

    # Interests and skills
    interest_hits = [w for w in targets.get("interests", []) if _word_in(w, blob)]
    skill_hits = [w for w in targets.get("skills", []) if _word_in(w, blob)]
    bonus = min(4, 2 * len(interest_hits)) + min(2, len(skill_hits))
    if bonus:
        score += min(5, bonus)
        shown = (interest_hits + skill_hits)[:4]
        reasons.append("matches: " + ", ".join(shown))

    # The company
    judged = job["judge"]() if job.get("judge") else quality.judge_posting(job, targets)
    score += quality.company_points(judged["assessment"])
    reasons += judged["reasons"]
    if company_key(company) in {company_key(c) for c in targets.get("companies") or []}:
        score += 10
        reasons.append("a company you named")

    # How recent. A new posting is a seat being filled now. An old one that its source still
    # lists is a standing opening (one posting, many hires), so its age costs nothing; an old one
    # that has not been seen lately is probably gone.
    age = days_since(job.get("posted_at"))
    unseen = days_since(job.get("last_seen")) if job.get("last_seen") else 0
    listed = job.get("active", 1) not in (0, False) and (unseen or 0) <= STILL_LISTED_DAYS
    if age is None:
        score += 2
    elif age <= 3:
        score += 5
        reasons.append("posted in the last 3 days")
    elif age <= 7:
        score += 4
    elif age <= 14:
        score += 3
    elif age <= 30:
        score += 2
    elif age <= 60:
        score += 1
    elif age > 90 and listed:
        reasons.append(f"open for {int(age // 30)} months and still listed")
    elif age > 365:
        score -= 20
        reasons.append("posted over a year ago and no longer listed")
    elif age > 180:
        score -= 10
        reasons.append("posted over 6 months ago and no longer listed")
    elif age > 90:
        score -= 5
        reasons.append("posted over 3 months ago and no longer listed")

    return max(1, min(100, score)), reasons
