"""What kind of work someone wants: software, or design, marketing, sales, operations and the rest.

seek began with engineering roles, and some of its shortcuts are only right there: an unlisted title
with "engineer" in it is worth a look, "sales" in a title means another job, and investors' boards are
asked for engineering openings. This module decides from the target roles whether those apply.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

_TECHNICAL = re.compile(
    r"(?i)\b(engineer\w*|developer|programmer|swe|sde|sre|devops|technical staff|back[\s-]?end|front[\s-]?end|"
    r"full[\s-]?stack|infrastructure|infra|platform|machine learning|ml|ai|deep learning|distributed systems|"
    r"software|research scientist|data scien\w+|security|systems|forward deployed)\b")
_OTHER = re.compile(
    r"(?i)design|\bux\b|product (manag|market|lead|owner)|market|growth|brand|content|communicat|communit|writer|editor|"
    r"sales|account|business|partner|revenue|customer|success|support|operations|\bops\b|chief of staff|recruit|talent|"
    r"people|\bhr\b|finance|legal|strategy|program manag|project manag|founder'?s? associate|\bgtm\b|go[\s-]to[\s-]market")
# The same field as investors' boards on Consider name it.
_FUNCTIONS = (
    (re.compile(r"(?i)design|\bux\b|\bui\b"), "Design"),
    (re.compile(r"(?i)market|growth|brand|content|communications|community|social"), "Marketing"),
    (re.compile(r"(?i)sales|account executive|business development|\bsdr\b|\bbdr\b|partnerships|revenue"), "Sales"),
)


def roles(profile: Dict[str, Any]) -> List[str]:
    return [r for r in (profile.get("targets") or {}).get("roles") or [] if isinstance(r, str) and r.strip()]


def other_roles(profile: Dict[str, Any]) -> List[str]:
    """The target roles that are not software work. A word this module does not know ("inference") is taken
    for software when the person names a software role too."""
    named = [role for role in roles(profile) if not _TECHNICAL.search(role)]
    if len(named) < len(roles(profile)):
        return [role for role in named if _OTHER.search(role)]
    return named


def wants_engineering(profile: Dict[str, Any]) -> bool:
    """True when any target role is software work, and when no role is named at all."""
    named = roles(profile)
    return not named or len(other_roles(profile)) < len(named)


def board_functions(profile: Dict[str, Any]) -> List[str]:
    """What to ask a Consider board for. Empty when a target role has no name there that seek knows."""
    found = []
    for role in other_roles(profile):
        name = next((name for pattern, name in _FUNCTIONS if pattern.search(role)), None)
        if name is None:
            return []
        if name not in found:
            found.append(name)
    return found


def experienced(profile: Dict[str, Any]) -> bool:
    return "experienced" in ((profile.get("targets") or {}).get("levels") or [])


def default_title_exclusions(profile: Dict[str, Any], usual: List[str]) -> List[str]:
    """Title words skipped when the profile names none. They fit a new engineer; "manager" is an ordinary
    title in most other work, and someone with experience has not ruled out "senior"."""
    if experienced(profile):
        return []
    return usual if wants_engineering(profile) else [w for w in usual if w not in ("manager", "lead")]
