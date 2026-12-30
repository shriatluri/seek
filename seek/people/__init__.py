"""Who to contact about a posting: classify titles into roles and rank people for a given job."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

_RECRUITER = re.compile(
    r"(?i)recruit|talent|sourcer|\bpeople (ops|operations|partner|team|lead)\b|head of people|chief people|"
    r"human resources|\bhr\b|university programs|campus"
)
_FOUNDER = re.compile(r"(?i)\bfounder\b|co-?founder|\bceo\b|chief executive")
_TECH_LEADER = re.compile(
    r"(?i)\bcto\b|chief technology|chief technical|((head|vp|vice president|director|manager|lead)\b.*"
    r"(engineering|software|platform|infrastructure|machine learning|\bml\b|\bai\b|data|research|product|technology))|"
    r"engineering (manager|lead|director)|technical lead|tech lead"
)
_TECH_RECRUITER = re.compile(r"(?i)technical|engineering|university|campus|early career|new grad|r&d|\btech\b")
_OTHER_FUNCTION = re.compile(r"(?i)\b(gtm|sales|legal|finance|marketing|g&a|executive search|customer)\b")

PERSON_ROLE_HELP = "recruiter, hiring_manager, founder, team or generic (default: worked out from the title)"

# Titles sent to people-search providers.
RECRUITER_TITLES = ["recruiter", "technical recruiter", "talent acquisition", "talent partner", "university recruiter"]
FALLBACK_PEOPLE_TITLES = ["people operations", "human resources", "head of people", "talent"]
ENGINEERING_LEADER_TITLES = [
    "engineering manager", "head of engineering", "director of engineering", "vp of engineering", "cto",
    "founding engineer", "tech lead",
]


def classify_title(title: Optional[str]) -> str:
    """Role bucket for a job title: recruiter, founder, hiring_manager or team."""
    text = title or ""
    if _RECRUITER.search(text):
        return "recruiter"
    if _FOUNDER.search(text):
        return "founder"
    if _TECH_LEADER.search(text):
        return "hiring_manager"
    return "team"


def rank_for_job(person: Dict[str, Any], team_size: Optional[int] = None) -> int:
    """Lower is better. Encodes who is most worth writing to about an engineering role.

    At a small startup a founder does the hiring; at a larger one a technical recruiter
    or the engineering lead is the right door, and a founder is a long shot.
    """
    role = person.get("role") or "team"
    title = person.get("title") or ""
    source = person.get("source") or ""
    small = team_size is None or team_size <= 60
    if role == "hiring_manager":
        return 10 if source == "yc_job" else 18
    if role == "recruiter":
        if _TECH_RECRUITER.search(title):
            return 15
        if _OTHER_FUNCTION.search(title):
            return 45
        return 20
    if role == "founder":
        technical = bool(re.search(r"(?i)\bcto\b|technical|engineering|chief technology", title))
        if small:
            return 11 if technical else 12
        return 30 if technical else 38
    if role == "generic":
        return 60
    if person.get("email_status") == "published":
        return 14
    return 50


def pick_targets(people: List[Dict[str, Any]], count: int = 2) -> List[Dict[str, Any]]:
    """Choose who gets an email lookup: the best recruiter-side person and the best hiring-side person."""
    ordered = sorted(people, key=lambda p: (p.get("rank", 100), p.get("id", 0)))
    named = [p for p in ordered if p.get("role") != "generic"]
    picks: List[Dict[str, Any]] = []
    for group in (("recruiter",), ("hiring_manager", "founder")):
        for person in named:
            if person.get("role") in group and person not in picks:
                picks.append(person)
                break
    for person in named:
        if len(picks) >= count:
            break
        if person not in picks:
            picks.append(person)
    return sorted(picks[:count], key=lambda p: p.get("rank", 100))
