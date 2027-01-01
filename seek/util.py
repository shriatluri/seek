"""Text, name, domain and date helpers shared across the package."""
from __future__ import annotations

import html
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Iterator, Optional, Tuple
from urllib.parse import urlsplit

_TAG_BREAK = re.compile(r"(?i)<\s*(br|/p|/div|/li|/h[1-6]|/tr|li)\b[^>]*>")
_TAG = re.compile(r"(?s)<[^>]+>")
_SCRIPT = re.compile(r"(?is)<(script|style)[^>]*>.*?</\1>")


def strip_html(value: Optional[str]) -> str:
    """HTML to readable plain text, keeping paragraph and list breaks."""
    if not value:
        return ""
    text = html.unescape(value) if "&lt;" in value else value
    text = _SCRIPT.sub("", text)
    text = _TAG_BREAK.sub("\n", text)
    text = _TAG.sub(" ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def fold(value: str) -> str:
    """Strip accents: 'José' -> 'Jose'."""
    return unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", fold(value).lower()).strip("-")


_COMPANY_SUFFIX = re.compile(
    r"(?i)[\s,]+(inc|incorporated|llc|l\.l\.c|ltd|limited|corp|corporation|co|company|gmbh|plc|pbc|s\.a|sas|bv|ag)\.?$"
)


def company_key(name: str) -> str:
    """Stable identity for a company name: 'Ramp, Inc.' and 'ramp' collapse to 'ramp'."""
    value = fold(name or "").strip()
    value = re.sub(r"\s*\(.*?\)\s*", " ", value).strip()
    for _ in range(2):
        value = _COMPANY_SUFFIX.sub("", value).strip()
    return re.sub(r"[^a-z0-9]+", "", value.lower())


_MULTI_TLD = {
    "co.uk", "org.uk", "ac.uk", "com.au", "net.au", "co.nz", "co.in", "co.jp", "com.br", "com.mx",
    "co.za", "com.sg", "co.il", "com.tr", "co.kr", "com.cn", "com.hk",
}


def host_of(url: str) -> str:
    if not url:
        return ""
    if "//" not in url:
        url = "https://" + url
    return urlsplit(url).netloc.lower().split("@")[-1].split(":")[0]


def domain_of(url: str) -> str:
    """Registrable domain of a URL or host: 'https://www.jobs.acme.co.uk/x' -> 'acme.co.uk'."""
    host = host_of(url)
    if not host or "." not in host:
        return ""
    parts = host.split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in _MULTI_TLD:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def now() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return now().strftime("%Y-%m-%dT%H:%M:%SZ")


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


_RELATIVE = re.compile(r"(?i)(?:about|over|almost|less than)?\s*(an?|\d+)\s*(minute|hour|day|week|month|year)s?")
_UNIT_DAYS = {"minute": 1 / 1440, "hour": 1 / 24, "day": 1, "week": 7, "month": 30, "year": 365}


def parse_date(value) -> Optional[str]:
    """Normalize many date shapes to an ISO-8601 UTC string. Returns None when unparseable.

    Accepts epoch seconds or milliseconds, ISO strings, YYYY-MM-DD, and relative
    ages such as '3 days' or 'about 7 hours' (as job boards print them).
    """
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
        number = float(value)
        if number > 1e12:
            number /= 1000.0
        if number < 1e8:
            return None
        return datetime.fromtimestamp(number, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    text = str(value).strip()
    match = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?", text)
    if match:
        try:
            iso = text.replace("Z", "+00:00")
            iso = re.sub(r"(\.\d{1,6})\d*", r"\1", iso)
            parsed = datetime.fromisoformat(iso)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
            try:
                return datetime(year, month, day, tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                return None
    match = _RELATIVE.search(text)
    if match:
        count = 1 if match.group(1).lower() in ("a", "an") else int(match.group(1))
        delta = timedelta(days=count * _UNIT_DAYS[match.group(2).lower()])
        return (now() - delta).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


def days_since(iso: Optional[str]) -> Optional[float]:
    if not iso:
        return None
    try:
        parsed = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return (now() - parsed).total_seconds() / 86400.0


def age_label(iso: Optional[str]) -> str:
    days = days_since(iso)
    if days is None:
        return "age unknown"
    if days < 1:
        return "today"
    if days < 2:
        return "yesterday"
    if days < 60:
        return f"{int(days)} days ago"
    return f"{int(days // 30)} months ago"


_NAME_JUNK = re.compile(r"(?i)\b(phd|ph\.d\.?|mba|md|jr\.?|sr\.?|ii|iii|iv|cpa|esq\.?|dr\.?|mr\.?|mrs\.?|ms\.?|prof\.?)(?=\s|$|,)")


def split_name(full_name: str) -> Tuple[str, str]:
    """Split a display name into (first, last). A last name can be empty or a single initial."""
    value = re.sub(r"\(.*?\)", " ", full_name or "")
    value = value.split(",")[0]
    value = _NAME_JUNK.sub(" ", value)
    parts = [p for p in re.split(r"\s+", value.strip()) if p and p not in (".", "-")]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], parts[-1].rstrip(".")


def clip(text: Optional[str], limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def as_done(work: Callable[[Any], Any], items: Iterable[Any], workers: int) -> Iterator[Tuple[Any, Any]]:
    """Run `work` on every item, a few at a time, and give (item, result) as each one finishes.

    Items are started in order, so put first what should be ready first. Whoever stops asking for more
    (or is stopped) drops the items not started yet.
    """
    pool = ThreadPoolExecutor(max_workers=max(1, workers))
    started = {pool.submit(work, item): item for item in items}
    try:
        for done in as_completed(started):
            yield started[done], done.result()
    finally:
        for future in started:
            future.cancel()
        pool.shutdown(wait=False)
