"""The profile as a document: what it holds, what is still missing, and how it is changed.

profile.json has two halves. One is the record of the person, filled from a resume, a
LinkedIn export and a conversation:

    name, email, location, graduation, start_date, work_authorization, headline, links
    education     [{school, degree, field, start, end, gpa, details: [..]}]
    experience    [{company, title, kind, start, end, location, summary,
                    highlights: [{text, skills: [..], tags: [..]}]}]
    projects      [{name, url, summary, highlights: [{text, skills, tags}]}]
    skills        {languages: [..], frameworks: [..], infrastructure: [..], ml: [..], tools: [..]}
    preferences   {summary, company_stage: [..], must_haves: [..], dealbreakers: [..], notes}
    answers       [{question, answer, on}]      things said in conversation, kept verbatim
    sources       [{kind, ref, read_on}]        where the facts came from

The other half is what the tool acts on, and is derived from the first with the person's say:

    targets       roles, levels (intern, new_grad, experienced), years (of experience, for experienced),
                  locations, remote_ok, us_only, interests, skills, stages, max_team_size, min_score,
                  companies: [..]              companies they named as ones they want
                  investor_tiers: {name: tier} their own ranking of an investor, S A B C or F
    exclude       title, companies, keywords     hard filters
    pitch         tagline, intro, proof: [{text, tags}], link, ask

`check` reads a profile and says what is missing or thin, each finding with the question
that would fill it. That list is what drives the intake conversation. `merge` and `set_path`
are the only ways the file is written: they validate first and keep the previous version.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from typing import Any, Dict, List, Optional, Tuple

from . import config, investors
from .util import now_iso, today

LEVELS = ("intern", "new_grad", "experienced")
EXPERIENCE_KINDS = ("internship", "full_time", "part_time", "founder", "research", "contract", "other")
SKILL_GROUPS = ("languages", "frameworks", "infrastructure", "ml", "tools")
APPEND_KEYS = ("answers", "sources")            # merge adds to these lists instead of replacing them
SCORING_KEYS = ("targets", "exclude")           # a change here means stored postings need a rescore
_STRING_LISTS = (
    ("targets", "roles"), ("targets", "levels"), ("targets", "locations"), ("targets", "interests"),
    ("targets", "skills"), ("targets", "stages"), ("targets", "companies"), ("exclude", "title"), ("exclude", "companies"), ("exclude", "keywords"),
    ("preferences", "company_stage"), ("preferences", "must_haves"), ("preferences", "dealbreakers"),
)
_HAS_NUMBER = re.compile(r"\d")


# --- reading and writing --------------------------------------------------------

def read_raw(path: Optional[str] = None) -> Dict[str, Any]:
    """profile.json exactly as written, without the defaults load() adds. Empty if there is none."""
    target = str(path or config.profile_path())
    try:
        with open(target, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{target} does not hold a JSON object")
    return data


def history_dir():
    path = config.data_dir() / "profile-history"
    path.mkdir(parents=True, exist_ok=True)
    return path


def write(profile: Dict[str, Any], path: Optional[str] = None) -> str:
    """Validate and save. The version being replaced is kept under data/profile-history/."""
    problems = validate(profile)
    if problems:
        raise ValueError("profile not saved: " + "; ".join(problems))
    target = str(path or config.profile_path())
    if os.path.isfile(target):
        stamp = now_iso().replace(":", "").replace("-", "")
        shutil.copyfile(target, str(history_dir() / f"profile-{stamp}.json"))
    profile = dict(profile, updated_at=now_iso())
    scratch = target + ".tmp"
    with open(scratch, "w", encoding="utf-8") as handle:
        json.dump(profile, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    os.replace(scratch, target)
    return target


# --- changing -------------------------------------------------------------------

def merge(base: Dict[str, Any], fragment: Dict[str, Any]) -> Dict[str, Any]:
    """Lay a fragment over a profile. Objects merge key by key; anything else replaces what was
    there, so send a list whole. `answers` and `sources` are logs: new entries are added."""
    result = json.loads(json.dumps(base))
    for key, value in fragment.items():
        if key in APPEND_KEYS and isinstance(value, list):
            kept = list(result.get(key) or [])
            for item in value:
                if item not in kept:
                    kept.append(item)
            result[key] = kept
        elif isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = value
    return result


def set_path(base: Dict[str, Any], dotted: str, value: Any) -> Dict[str, Any]:
    """Set one field by dotted path, for example targets.min_score."""
    parts = [p for p in dotted.split(".") if p]
    if not parts:
        raise ValueError("give a field such as targets.min_score")
    result = json.loads(json.dumps(base))
    node = result
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            if node.get(part) is not None:
                raise ValueError(f"{part} in {dotted} is not an object")
            node[part] = {}
        node = node[part]
    node[parts[-1]] = value
    return result


def changed_scoring(before: Dict[str, Any], after: Dict[str, Any]) -> bool:
    return any(before.get(key) != after.get(key) for key in SCORING_KEYS)


# --- validating -----------------------------------------------------------------

def validate(profile: Dict[str, Any]) -> List[str]:
    """Shape errors that would break the tool. An empty list means the profile can be saved."""
    problems: List[str] = []
    for section in ("links", "targets", "exclude", "pitch", "skills", "preferences"):
        if section in profile and not isinstance(profile[section], dict):
            problems.append(f"{section} must be an object")
    for section, key in _STRING_LISTS:
        value = (profile.get(section) or {}).get(key) if isinstance(profile.get(section), dict) else None
        if value is not None and not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
            problems.append(f"{section}.{key} must be a list of strings")
    targets = profile.get("targets") if isinstance(profile.get("targets"), dict) else {}
    levels = targets.get("levels")
    if isinstance(levels, list):
        unknown = [v for v in levels if v not in LEVELS]
        if unknown:
            problems.append(f"targets.levels has {unknown}; allowed values are {list(LEVELS)}")
    tiers = targets.get("investor_tiers")
    if tiers is not None and not (isinstance(tiers, dict) and all(
            isinstance(k, str) and str(v).upper() in investors.TIERS for k, v in tiers.items())):
        problems.append(f"targets.investor_tiers must map investor names to one of {list(investors.TIERS)}")
    for key in ("min_score", "max_team_size", "years"):
        if key in targets and not isinstance(targets[key], int):
            problems.append(f"targets.{key} must be a whole number")
    for section, needs in (("education", ("school",)), ("experience", ("company", "title")), ("projects", ("name",))):
        rows = profile.get(section)
        if rows is None:
            continue
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            problems.append(f"{section} must be a list of objects")
            continue
        for index, row in enumerate(rows):
            for field in needs:
                if not row.get(field):
                    problems.append(f"{section}[{index}] needs '{field}'")
            highlights = row.get("highlights")
            if highlights is not None and not (isinstance(highlights, list) and all(
                    isinstance(h, dict) and isinstance(h.get("text"), str) and h["text"].strip() for h in highlights)):
                problems.append(f"{section}[{index}].highlights must be a list of objects with 'text'")
            if section == "experience" and row.get("kind") and row["kind"] not in EXPERIENCE_KINDS:
                problems.append(f"experience[{index}].kind '{row['kind']}' is not one of {list(EXPERIENCE_KINDS)}")
    proof = (profile.get("pitch") or {}).get("proof") if isinstance(profile.get("pitch"), dict) else None
    if proof is not None and not (isinstance(proof, list) and all(isinstance(p, dict) and p.get("text") for p in proof)):
        problems.append("pitch.proof must be a list of objects with 'text'")
    for key in APPEND_KEYS:
        if key in profile and not isinstance(profile[key], list):
            problems.append(f"{key} must be a list")
    return problems


# --- checking -------------------------------------------------------------------

def _finding(section: str, level: str, message: str, ask: str = "") -> Dict[str, str]:
    return {"section": section, "level": level, "message": message, "ask": ask}


def _source_kinds(profile: Dict[str, Any]) -> set:
    return {str(s.get("kind", "")).lower() for s in profile.get("sources") or [] if isinstance(s, dict)}


def check(profile: Dict[str, Any]) -> Dict[str, Any]:
    """What a profile is missing. Each finding is 'missing' (the tool works worse without it)
    or 'thin' (present but weak), with the question to put to the person."""
    found: List[Dict[str, str]] = []
    targets = profile.get("targets") or {}
    pitch = profile.get("pitch") or {}
    prefs = profile.get("preferences") or {}
    experience = profile.get("experience") or []
    projects = profile.get("projects") or []
    kinds = _source_kinds(profile)

    # Where the facts came from
    if "resume" not in kinds:
        found.append(_finding("sources", "missing", "no resume has been read into the profile",
                              "Where is your current resume? A PDF path is enough."))
    if "linkedin" not in kinds:
        found.append(_finding("sources", "missing", "no LinkedIn profile has been read",
                              "Can you save your LinkedIn profile as a PDF (your profile page, More, Save to PDF) "
                              "and give me the path, or paste the text?"))

    # Who
    if not profile.get("name"):
        found.append(_finding("identity", "missing", "no name", "What name do you sign emails with?"))
    if not profile.get("graduation") and not any(e.get("kind") == "full_time" for e in experience):
        found.append(_finding("identity", "missing", "no graduation date and no full-time role",
                              "When do you graduate, or how many years have you worked full time?"))
    if not profile.get("start_date"):
        found.append(_finding("identity", "thin", "no earliest start date", "When could you start a full-time role?"))
    if not profile.get("work_authorization"):
        found.append(_finding("identity", "thin", "work authorization not recorded",
                              "What is your US work authorization? Recruiters ask, and some postings require it."))
    if not profile.get("location"):
        found.append(_finding("identity", "thin", "current location not recorded", "Where are you based now?"))
    if not any((profile.get("links") or {}).values()):
        found.append(_finding("identity", "missing", "no links", "Which link should people see: a site, GitHub, LinkedIn?"))

    # Record
    if not profile.get("education"):
        found.append(_finding("education", "missing", "no education entries", "Where did you study, what, and when do you finish?"))
    if not experience:
        found.append(_finding("experience", "missing", "no experience entries",
                              "Walk me through your roles, most recent first: company, title, dates, what you built."))
    for row in experience:
        label = f"{row.get('title', 'role')} at {row.get('company', '?')}"
        highlights = row.get("highlights") or []
        if not highlights:
            found.append(_finding("experience", "missing", f"{label}: nothing recorded about the work",
                                  f"What did you build as {label}, and what changed because of it?"))
        elif not any(_HAS_NUMBER.search(h.get("text", "")) for h in highlights):
            found.append(_finding("experience", "thin", f"{label}: no highlight has a number",
                                  f"For {label}: is there a number for the result? Scale, speed, money, users, time saved."))
        if not row.get("start"):
            found.append(_finding("experience", "thin", f"{label}: no dates", f"When were you {label}?"))
    if not projects and len(experience) < 2:
        found.append(_finding("projects", "thin", "no projects and fewer than two roles",
                              "What have you built outside of work or class that you would show someone?"))
    for row in projects:
        if not row.get("highlights") and not row.get("summary"):
            found.append(_finding("projects", "thin", f"{row.get('name', 'project')}: no description",
                                  f"What is {row.get('name', 'that project')}, and what is the hardest thing you solved in it?"))
    if not any((profile.get("skills") or {}).get(group) for group in SKILL_GROUPS):
        found.append(_finding("skills", "missing", "no skills grouped by kind",
                              "Which languages and tools would you be comfortable being interviewed in tomorrow?"))

    # What they want
    if not targets.get("roles"):
        found.append(_finding("targets", "missing", "no target roles", "Which job titles should I look for?"))
    if not targets.get("levels"):
        found.append(_finding("targets", "missing", "no level", "Internships, new-grad roles, or roles for people with experience? If experience, how many years do you have?"))
    if not targets.get("locations"):
        found.append(_finding("targets", "missing", "no locations", "Which cities, and is remote acceptable?"))
    if not targets.get("interests"):
        found.append(_finding("targets", "missing", "no interests", "What kind of product or problem do you want to work on?"))
    if not targets.get("skills"):
        found.append(_finding("targets", "thin", "no skills listed for matching against postings", ""))
    if not prefs.get("summary"):
        found.append(_finding("preferences", "missing", "no statement of what they are looking for",
                              "In two or three sentences: what would make a job the right one for you?"))
    if not prefs.get("company_stage"):
        found.append(_finding("preferences", "thin", "no preferred company stage or size",
                              "What size of company: a handful of people, 20 to 100, larger? Does funding stage matter?"))
    if "dealbreakers" not in prefs:
        found.append(_finding("preferences", "thin", "dealbreakers were never asked",
                              "Is there anything that rules a job out for you? Industries, locations, on-call, pay below a floor."))
    if "must_haves" not in prefs:
        found.append(_finding("preferences", "thin", "must-haves were never asked",
                              "What does a role need to have for you to take it seriously?"))

    # How they are introduced
    if not pitch.get("intro"):
        found.append(_finding("pitch", "missing", "no one-sentence introduction", "How would you introduce yourself in one sentence?"))
    proof = pitch.get("proof") or []
    if len(proof) < 3:
        found.append(_finding("pitch", "missing" if not proof else "thin", f"{len(proof)} proof line(s); drafts need three or more to choose from",
                              "Which three things you have built are you proudest of?"))
    if any(not p.get("tags") for p in proof):
        found.append(_finding("pitch", "thin", "a proof line has no tags, so drafts cannot match it to a posting", ""))
    if not pitch.get("tagline"):
        found.append(_finding("pitch", "thin", "no subject-line tagline", "What short line would make a recruiter open your email?"))
    if not pitch.get("ask"):
        found.append(_finding("pitch", "thin", "no closing question", "What do you want a first email to ask for?"))
    if not pitch.get("link"):
        found.append(_finding("pitch", "thin", "no link to show in drafts", ""))

    missing = [f for f in found if f["level"] == "missing"]
    thin = [f for f in found if f["level"] == "thin"]
    total = 30  # the number of things looked at above, give or take the per-role checks
    done = max(0, total - len(missing) * 2 - len(thin))
    return {
        "complete": round(100 * done / total),
        "missing": missing,
        "thin": thin,
        "questions": [f["ask"] for f in missing + thin if f["ask"]][:5],
        "counts": {"education": len(profile.get("education") or []), "experience": len(experience),
                   "projects": len(projects), "proof": len(proof), "answers": len(profile.get("answers") or []),
                   "sources": sorted(kinds)},
    }


def check_text(report: Dict[str, Any]) -> str:
    counts = report["counts"]
    lines = [f"Profile {report['complete']}% complete: {counts['experience']} role(s), {counts['projects']} project(s), "
             f"{counts['proof']} proof line(s), sources read: {', '.join(counts['sources']) or 'none'}"]
    for title, key in (("Missing", "missing"), ("Thin", "thin")):
        if report[key]:
            lines += ["", f"{title}:"] + [f"  [{f['section']}] {f['message']}" for f in report[key]]
    if report["questions"]:
        lines += ["", "Ask next:"] + [f"  - {q}" for q in report["questions"]]
    if not report["missing"] and not report["thin"]:
        lines.append("Nothing missing.")
    return "\n".join(lines)


def answer(question: str, text: str) -> Dict[str, Any]:
    """One exchange from the intake conversation, in the shape `answers` keeps."""
    return {"question": question.strip(), "answer": text.strip(), "on": today()}


def parse_value(text: str) -> Any:
    """A command-line value: JSON when it parses as JSON, otherwise the string itself."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def summary(profile: Dict[str, Any]) -> Tuple[str, List[str]]:
    """A one-screen view of the record half, for showing the person what was understood."""
    head = " · ".join(v for v in (profile.get("name"), profile.get("headline"), profile.get("location")) if v)
    lines: List[str] = []
    for row in profile.get("education") or []:
        lines.append("education: " + ", ".join(str(v) for v in (row.get("degree"), row.get("field"), row.get("school"), row.get("end")) if v))
    for row in profile.get("experience") or []:
        span = " to ".join(str(v) for v in (row.get("start"), row.get("end")) if v)
        lines.append(f"{row.get('title')} at {row.get('company')}" + (f" ({span})" if span else "")
                     + f": {len(row.get('highlights') or [])} highlight(s)")
    for row in profile.get("projects") or []:
        lines.append(f"project {row.get('name')}: {row.get('summary') or ''}".rstrip(": "))
    return head, lines
