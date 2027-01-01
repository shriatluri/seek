"""Venture-capital portfolio job boards.

Most firms publish their portfolio companies' openings on a hosted board, and two platforms
run nearly all of them:

  Getro     jobs.accel.com, jobs.generalcatalyst.com, ...  A server-rendered page that takes a
            search and a filter in its URL and returns the 20 newest matches. The boards'
            robots.txt allows this with a one-second crawl delay. (Getro's separate API host
            disallows robots, so it is not used and there is no paging.)
  Consider  jobs.sequoiacap.com, portfoliojobs.a16z.com, ...  The board's own search endpoint,
            paged, newest first. It needs the anonymous session every visitor is given.

Each board is asked a few narrow questions built from the profile rather than read in full:
these boards hold tens of thousands of postings, mostly irrelevant.

A posting on a VC board is usually a link to the company's own Greenhouse, Lever, Ashby or
Workable page. Those get the same uid the board adapters in ats.py produce, so one opening
seen through three investors and the company's own board is stored once.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

from .. import fields, http
from ..util import parse_date
from . import looks_remote, make_job

PLATFORMS = ("getro", "consider")
LIST_TTL = 6 * 3600
GETRO_DELAY = 1.0          # the boards' robots.txt asks for a one-second crawl delay
CONSIDER_DELAY = 0.5
CONSIDER_PAGE = 200
CONSIDER_MAX_PAGES = 12    # per query: at most 2,400 postings
FIRST_SCAN_DAYS = 45
LATER_SCAN_DAYS = 14

_NEXT_DATA = re.compile(r'(?s)<script id="__NEXT_DATA__"[^>]*>(.*?)</script>')
_CONSIDER_DATA = re.compile(r"(?s)window\.serverInitialData\s*=\s*(\{.*?\});?\s*</script>")
_TRACKING = re.compile(r"^(utm_|gh_src|source$|ref$|lever-source|ashby_jid$)")
_FUNDING_STAGE = re.compile(r"(?i)^(pre[\s-]?seed|seed|series [a-z]\+?|growth|public|ipo|acquired)\b")
# Getro's seniority tag as a level hint the scorer understands. Tags it has no view on stay unset.
_GETRO_LEVEL = {"entry_level": "entry level", "senior": "5+ years", "manager": "5+ years",
                "director": "8+ years", "executive": "10+ years"}


class NotABoard(ValueError):
    """The host is not a job board on a platform this module reads."""


# --- shared -------------------------------------------------------------------

def canonical(url: Optional[str]) -> Optional[Tuple[str, str, str]]:
    """(ats, board token, job id) when the link points at a job board ats.py can read."""
    if not url:
        return None
    parts = urlsplit(url if "//" in url else "https://" + url)
    host = parts.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    path = [unquote(p) for p in parts.path.split("/") if p]
    if host.endswith("greenhouse.io"):
        if "jobs" in path:
            at = path.index("jobs")
            if at >= 1 and len(path) > at + 1 and path[at + 1].isdigit():
                return "greenhouse", path[at - 1].lower(), path[at + 1]
        query = parse_qs(parts.query)
        if query.get("for") and query.get("token"):
            return "greenhouse", query["for"][0].lower(), query["token"][0]
        return None
    if host == "jobs.lever.co" and len(path) >= 2:
        return "lever", path[0], path[1]
    if host == "jobs.ashbyhq.com" and len(path) >= 2:
        return "ashby", path[0], path[1]
    if host == "apply.workable.com" and len(path) >= 3 and path[1] == "j":
        return "workable", path[0], path[2]
    return None


def job_uid(url: str) -> Tuple[str, Dict[str, Any]]:
    """A uid that is the same whichever board listed the posting, plus the ATS facts if known."""
    found = canonical(url)
    if found:
        ats_name, token, job_id = found
        return f"{ats_name}:{token}:{job_id}", {"ats": ats_name, "token": token, "id": job_id}
    parts = urlsplit(url)
    kept = sorted(pair for pair in parts.query.split("&") if pair and not _TRACKING.match(pair.lower()))
    basis = parts.netloc.lower() + parts.path.rstrip("/") + "?" + "&".join(kept)
    return "vc:" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16], {}


def clean_company(name: Optional[str]) -> str:
    """'Nuitee | Enabling all companies to build travel' -> 'Nuitee'."""
    return re.split(r"\s+[|\u2013\u2014]\s+", (name or "").strip())[0].strip()


def _join_locations(values: Iterable[str]) -> Optional[str]:
    places = [v for v in values if v]
    if not places:
        return None
    return "; ".join(places[:3]) + (f" (+{len(places) - 3} more)" if len(places) > 3 else "")


def _levels(profile: Dict[str, Any]) -> set:
    return set((profile.get("targets") or {}).get("levels") or []) or {"new_grad"}


# --- Getro --------------------------------------------------------------------

def getro_queries(profile: Dict[str, Any]) -> List[Tuple[Dict[str, Any], str]]:
    """The (filter, search text) pairs asked of every Getro board. Each returns its 20 newest matches."""
    targets = profile.get("targets") or {}
    levels = _levels(profile)
    home = {"searchable_locations": ["United States"]} if targets.get("us_only", True) else {}
    eng = {"job_functions": ["Software Engineering"]}
    seniority = (["entry_level"] if "new_grad" in levels else []) + (["internship"] if "intern" in levels else [])
    queries: List[Tuple[Dict[str, Any], str]] = [(dict(home), role) for role in fields.other_roles(profile)[:4]]
    if not fields.wants_engineering(profile):
        return queries
    if seniority:
        queries.append(({**eng, "seniority": seniority, **home}, ""))
    queries.append(({**eng, "stage": ["pre_seed", "seed"]}, ""))
    queries.append(({**eng, "stage": ["series_a"], **home}, ""))
    if "new_grad" in levels:
        queries.append((dict(home), "new grad"))
        queries.append((dict(home), "founding engineer"))
    if "intern" in levels:
        queries.append((dict(home), "software engineer intern"))
    return queries


def _getro_state(page: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(network, jobs state) from a Getro board page."""
    match = _NEXT_DATA.search(page)
    if not match:
        raise NotABoard("no page data")
    try:
        props = json.loads(match.group(1))["props"]["pageProps"]
        return props["network"], (props.get("initialState") or {}).get("jobs") or {}
    except (ValueError, KeyError, TypeError) as err:
        raise NotABoard(f"page data in an unexpected shape ({err})") from err


def getro_page(host: str, flt: Optional[Dict[str, Any]] = None, query: str = "") -> Tuple[int, List[Dict[str, Any]]]:
    """One search on a Getro board: (total matches, the newest 20 rows)."""
    params: Dict[str, str] = {}
    if flt:
        params["filter"] = base64.b64encode(json.dumps(flt, separators=(",", ":")).encode("utf-8")).decode("ascii")
    if query:
        params["q"] = query
    http.set_interval(host, GETRO_DELAY)
    resp = http.fetch(f"https://{host}/jobs", params=params or None, cache_ttl=LIST_TTL, timeout=45)
    if not resp.ok:
        raise http.NetError(f"{host} returned HTTP {resp.status}")
    _, state = _getro_state(resp.text)
    return int(state.get("total") or 0), list(state.get("found") or [])


def _getro_salary(row: Dict[str, Any]) -> Optional[str]:
    low, high = row.get("compensationAmountMinCents"), row.get("compensationAmountMaxCents")
    if not low or not high or not row.get("compensationPublic", True):
        return None
    period = (row.get("compensationPeriod") or "").replace("period_not_defined", "")
    text = f"{row.get('compensationCurrency') or ''} {low / 100:,.0f} to {high / 100:,.0f}".strip()
    return text + (f" per {period}" if period else "")


def _getro_job(row: Dict[str, Any], board: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    org = row.get("organization") or {}
    name = clean_company(org.get("name"))
    url = row.get("url")
    if not name or not url or not row.get("title"):
        return None
    uid, facts = job_uid(url)
    location = _join_locations(row.get("locations") or [])
    hints: Dict[str, Any] = {"investors": [board["name"]]}
    if org.get("stage"):
        hints["stage"] = str(org["stage"]).replace("_", " ")
    if org.get("industryTags"):
        hints["tags"] = list(org["industryTags"])[:8]
    return make_job(
        uid, "vc", name, row["title"], company=hints, url=url, apply_url=url,
        location=location, remote=row.get("workMode") == "remote" or looks_remote(location),
        level_hint=_GETRO_LEVEL.get(row.get("seniority") or ""),
        salary=_getro_salary(row), posted_at=parse_date(row.get("createdAt")),
        extra={**facts, "platform": "getro", "vc_boards": [board["name"]], "skills": row.get("skills") or []},
    )


def getro_scan(board: Dict[str, Any], profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: Dict[Any, Dict[str, Any]] = {}
    for flt, query in getro_queries(profile):
        _, found = getro_page(board["host"], flt, query)
        for row in found:
            rows.setdefault(row.get("id") or row.get("url"), row)
    return [job for job in (_getro_job(row, board) for row in rows.values()) if job]


# --- Consider -----------------------------------------------------------------

def consider_queries(profile: Dict[str, Any], first_scan: bool) -> List[Dict[str, Any]]:
    """Search bodies asked of every Consider board, each paged newest first."""
    days = FIRST_SCAN_DAYS if first_scan else LATER_SCAN_DAYS
    eng = {"jobFunctions": ["Engineering"]}
    queries: List[Dict[str, Any]] = []
    if fields.other_roles(profile):
        named = fields.board_functions(profile)
        wanted: Dict[str, Any] = {"jobFunctions": named} if named else {"staffCountRanges": [{"min": 1, "max": 200}]}
        queries.append({**wanted, "postedSince": f"P{days}D"})
    if not fields.wants_engineering(profile):
        return queries
    queries += [
        {**eng, "postedSince": f"P{days}D"},                              # everything recent
        {**eng, "staffCountRanges": [{"min": 1, "max": 200}]},            # small companies, any age
    ]
    if "intern" in _levels(profile):
        queries.append({**eng, "internshipOnly": True})
    return queries


def _consider_state(page: str) -> Dict[str, Any]:
    match = _CONSIDER_DATA.search(page)
    if not match:
        raise NotABoard("no page data")
    try:
        data = json.loads(match.group(1))
    except ValueError as err:
        raise NotABoard(f"page data did not parse ({err})") from err
    if not (data.get("board") or {}).get("id"):
        raise NotABoard("page data names no board")
    return data


class ConsiderSession:
    """One anonymous visit to a Consider board. The page hands every visitor a session cookie
    and a request token; the search endpoint wants both back."""

    def __init__(self, host: str):
        self.host = host
        self.board: Optional[Dict[str, Any]] = None
        self._headers: Dict[str, str] = {}

    def _open(self) -> None:
        resp = http.fetch(f"https://{self.host}/jobs", timeout=45)
        if not resp.ok:
            raise http.NetError(f"{self.host} returned HTTP {resp.status}")
        if "/login" in resp.url:
            raise NotABoard("this board is only open to signed-in members")
        data = _consider_state(resp.text)
        self.board = data["board"]
        cookie = "; ".join(c.split(";", 1)[0] for c in resp.cookies if "_remove_" not in c)
        self._headers = {"Accept": "application/json", "x-csrf-token": data.get("csrfToken") or "", "Cookie": cookie}

    def search(self, board: Dict[str, Any], query: Dict[str, Any], sequence: Optional[str] = None) -> Dict[str, Any]:
        meta: Dict[str, Any] = {"size": CONSIDER_PAGE}
        if sequence:
            meta["sequence"] = sequence
        url = f"https://{self.host}/api-boards/search-jobs"
        body = {"meta": meta, "board": board, "query": query}
        resp = http.peek(url, method="POST", json_body=body, cache_ttl=LIST_TTL)
        if resp is None:
            if not self._headers:
                self._open()
            http.set_interval(self.host, CONSIDER_DELAY)
            resp = http.fetch(url, method="POST", json_body=body, headers=self._headers, cache_ttl=LIST_TTL, timeout=45)
        if not resp.ok:
            raise http.NetError(f"{self.host} search returned HTTP {resp.status}")
        return resp.json()


def _consider_salary(value: Any) -> Optional[str]:
    if not isinstance(value, dict) or not value.get("minValue") or not value.get("maxValue"):
        return None
    currency = (value.get("currency") or {}).get("value") or ""
    period = ((value.get("period") or {}).get("label") or "").lower()
    text = f"{currency} {value['minValue']:,.0f} to {value['maxValue']:,.0f}".strip()
    return text + (f" per {period}" if period else "")


def _labels(values: Any) -> List[str]:
    return [v.get("label") for v in values or [] if isinstance(v, dict) and v.get("label")]


def _consider_job(row: Dict[str, Any], board: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    name = clean_company(row.get("companyName"))
    url = row.get("url") or row.get("applyUrl")
    if not name or not url or not row.get("title"):
        return None
    uid, facts = job_uid(url)
    location = _join_locations(row.get("locations") or [])
    hints: Dict[str, Any] = {"investors": [board["name"]]}
    if row.get("companyDomain"):
        hints["domain"] = str(row["companyDomain"]).lower()
        hints["domain_source"] = "vc_board"
    if isinstance(row.get("companyStaffCount"), int) and row["companyStaffCount"] > 0:
        hints["team_size"] = row["companyStaffCount"]
    stage = next((label for label in _labels(row.get("stages")) if _FUNDING_STAGE.match(label)), None)
    if stage:
        hints["stage"] = stage.lower()
    markets = _labels(row.get("markets"))
    if markets:
        hints["tags"] = markets[:8]
    years = row.get("minYearsExp")
    return make_job(
        uid, "vc", name, row["title"], company=hints, url=url, apply_url=row.get("applyUrl") or url,
        location=location, remote=bool(row.get("remote")) or looks_remote(location),
        level_hint=f"{years}+ years" if isinstance(years, int) and years >= 0 else None,
        salary=_consider_salary(row.get("salary")), posted_at=parse_date(row.get("timeStamp")),
        extra={**facts, "platform": "consider", "vc_boards": [board["name"]], "skills": _labels(row.get("skills"))[:12]},
    )


def consider_scan(board: Dict[str, Any], profile: Dict[str, Any], first_scan: bool = True) -> List[Dict[str, Any]]:
    session = ConsiderSession(board["host"])
    target = {"id": board["board_id"], "isParent": True}
    rows: Dict[str, Dict[str, Any]] = {}
    for query in consider_queries(profile, first_scan):
        sequence = None
        for _ in range(CONSIDER_MAX_PAGES):
            data = session.search(target, query, sequence)
            found = data.get("jobs") or []
            for row in found:
                rows.setdefault(row.get("url") or row.get("jobId") or "", row)
            sequence = (data.get("meta") or {}).get("sequence")
            if not sequence or len(found) < CONSIDER_PAGE:
                break
    return [job for job in (_consider_job(row, board) for row in rows.values()) if job]


# --- dispatch -----------------------------------------------------------------

def scan_board(board: Dict[str, Any], profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every posting one board returns for this profile's questions."""
    if board["platform"] == "getro":
        return getro_scan(board, profile)
    if board["platform"] == "consider":
        return consider_scan(board, profile, first_scan=not board.get("last_scan"))
    raise ValueError(f"unknown platform '{board['platform']}', expected one of {', '.join(PLATFORMS)}")


def scan(boards: List[Dict[str, Any]], profile: Dict[str, Any], workers: int = 6,
         progress: Optional[Callable[[int, int], None]] = None) -> Tuple[List[Dict[str, Any]], Dict[int, int], List[str]]:
    """Read every board, a few at a time. Returns (postings, {board id: count}, failures).

    A posting listed by several boards comes back once, carrying every investor that listed it.
    """
    def one(board: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Optional[str]]:
        try:
            return board, scan_board(board, profile), None
        except (http.NetError, ValueError, KeyError, TypeError) as err:
            return board, [], str(err)

    merged: Dict[str, Dict[str, Any]] = {}
    counts: Dict[int, int] = {}
    failed: List[str] = []
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for board, jobs, error in pool.map(one, boards):
            done += 1
            if progress:
                progress(done, len(boards))
            if error:
                failed.append(f"{board['name']} ({board['host']}): {error}")
                continue
            counts[board["id"]] = len(jobs)
            for job in jobs:
                kept = merged.setdefault(job["uid"], job)
                if kept is not job:
                    for key, target in (("investors", kept["company"]), ("vc_boards", kept["extra"])):
                        source = job["company"] if key == "investors" else job["extra"]
                        for name in source.get(key) or []:
                            if name not in target.setdefault(key, []):
                                target[key].append(name)
                    for key in ("domain", "domain_source", "team_size", "stage", "tags"):
                        if job["company"].get(key) and not kept["company"].get(key):
                            kept["company"][key] = job["company"][key]
                    for key in ("level_hint", "salary", "location", "posted_at"):
                        if job.get(key) and not kept.get(key):
                            kept[key] = job[key]
    return list(merged.values()), counts, failed


def detect(host_or_url: str) -> Dict[str, Any]:
    """Work out which platform a VC job board runs on. Raises NotABoard when it is neither."""
    value = host_or_url.strip()
    host = urlsplit(value if "//" in value else "https://" + value).netloc.lower()
    if not host:
        raise NotABoard(f"'{host_or_url}' is not a host name")
    resp = http.fetch(f"https://{host}/jobs", timeout=45)
    if not resp.ok:
        raise NotABoard(f"{host} returned HTTP {resp.status}")
    final = urlsplit(resp.url).netloc.lower() or host
    try:
        network, state = _getro_state(resp.text)
        return {"platform": "getro", "host": network.get("url") or final, "board_id": str(network["id"]),
                "name": network.get("name") or final, "postings": int(state.get("total") or 0)}
    except (NotABoard, KeyError):
        pass
    try:
        data = _consider_state(resp.text)
    except NotABoard:
        raise NotABoard(f"{host} is not a Getro or Consider board. If it links to company job pages, "
                        f"watch those companies with: seek boards add \"<company>\"") from None
    if "/login" in resp.url:
        raise NotABoard(f"{host} is only open to signed-in members")
    board_id = data["board"]["id"]
    return {"platform": "consider", "host": data.get("hostname") or final, "board_id": board_id,
            "name": board_id.replace("-", " ").title(), "postings": None}
