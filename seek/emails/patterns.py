"""Work-address patterns: generate candidates for a name and recognize the pattern behind a known address."""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from ..util import fold

# name -> format. {first} {last} are full names, {f} {l} are initials.
PATTERNS = {
    "first": "{first}",
    "first.last": "{first}.{last}",
    "flast": "{f}{last}",
    "firstlast": "{first}{last}",
    "firstl": "{first}{l}",
    "first_last": "{first}_{last}",
    "f.last": "{f}.{last}",
    "last": "{last}",
    "first.l": "{first}.{l}",
    "first-last": "{first}-{last}",
    "lastf": "{last}{f}",
    "last.first": "{last}.{first}",
}

# Order to try when nothing is known about the domain. Small startups mostly use first@.
SMALL_TEAM_ORDER = ["first", "first.last", "flast", "firstl", "firstlast", "first_last", "last", "f.last"]
LARGE_TEAM_ORDER = ["first.last", "flast", "first", "firstlast", "first_last", "firstl", "f.last", "last"]

# Hunter writes patterns as '{first}.{last}', '{f}{last}' and so on.
_HUNTER_TO_NAME = {fmt: name for name, fmt in PATTERNS.items()}


def clean_part(value: str) -> str:
    return re.sub(r"[^a-z]", "", fold(value or "").lower())


def from_hunter(pattern: Optional[str]) -> Optional[str]:
    return _HUNTER_TO_NAME.get((pattern or "").strip())


def render(pattern: str, first: str, last: str) -> Optional[str]:
    """Local part for a pattern, or None when the name lacks what the pattern needs."""
    first, last = clean_part(first), clean_part(last)
    fmt = PATTERNS.get(pattern)
    if not fmt or not first:
        return None
    needs_full_last = "{last}" in fmt
    needs_initial = "{l}" in fmt
    if needs_full_last and len(last) < 2:
        return None
    if needs_initial and not last:
        return None
    return fmt.format(first=first, last=last, f=first[0], l=last[0] if last else "")


def candidates(first: str, last: str, domain: str, known_pattern: Optional[str] = None,
               team_size: Optional[int] = None, limit: int = 6) -> List[Tuple[str, str]]:
    """Likely addresses for a person, best guess first, as (email, pattern_name)."""
    order = SMALL_TEAM_ORDER if (team_size is None or team_size <= 150) else LARGE_TEAM_ORDER
    if known_pattern in PATTERNS:
        order = [known_pattern] + [p for p in order if p != known_pattern]
    out: List[Tuple[str, str]] = []
    seen = set()
    for pattern in order:
        local = render(pattern, first, last)
        if not local or local in seen:
            continue
        seen.add(local)
        out.append((f"{local}@{domain}", pattern))
        if len(out) >= limit:
            break
    return out


def infer(email: str, first: str, last: str) -> Optional[str]:
    """Which pattern produced this address for this name, if any."""
    local = email.split("@")[0].lower()
    for pattern in PATTERNS:
        if render(pattern, first, last) == local:
            return pattern
    return None
