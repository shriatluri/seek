"""Small HTTP client on urllib: polite per-host pacing, retries, and an on-disk cache.

No third-party dependencies, so the tool runs on any box with Python 3.9+.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from typing import Any, Dict, List, Optional, Set, Tuple

from . import config

USER_AGENT = "Mozilla/5.0 (compatible; seek/0.1; personal job search)"

_host_locks: Dict[str, threading.Lock] = {}
_host_last: Dict[str, float] = {}
_registry_lock = threading.Lock()

# Seconds to leave between two requests to the same host.
HOST_INTERVAL = {
    "www.ycombinator.com": 0.35,
    "api.hunter.io": 0.25,
    "api.apollo.io": 0.5,
}
DEFAULT_INTERVAL = 0.2

# Seconds to give one address of a host before trying its next one.
CONNECT_TIMEOUT = 4.0
_dead_families: Set[int] = set()  # address families that hung while another one connected


class NetError(Exception):
    """The request never produced an HTTP response (DNS, TLS, timeout, refused)."""


class Response:
    def __init__(self, status: int, text: str, url: str, headers: Optional[Dict[str, str]] = None, cached: bool = False,
                 cookies: Optional[List[str]] = None):
        self.status = status
        self.text = text
        self.url = url
        self.headers = headers or {}
        self.cached = cached
        self.cookies = cookies or []  # raw Set-Cookie values; empty for cached responses

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def json(self) -> Any:
        return json.loads(self.text)

    def json_or(self, default: Any = None) -> Any:
        try:
            return json.loads(self.text)
        except (ValueError, TypeError):
            return default


def set_interval(host: str, seconds: float) -> None:
    """Ask for at least this many seconds between requests to one host (a site's crawl delay)."""
    HOST_INTERVAL[host] = max(seconds, HOST_INTERVAL.get(host, 0.0))


def _pace(host: str) -> None:
    with _registry_lock:
        lock = _host_locks.setdefault(host, threading.Lock())
    with lock:
        gap = HOST_INTERVAL.get(host, DEFAULT_INTERVAL)
        wait = _host_last.get(host, 0.0) + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _host_last[host] = time.monotonic()


def _addresses(host: str, port: int) -> List[Tuple[Any, ...]]:
    """A host's addresses, taking IPv6 and IPv4 in turn, with a family known to hang on this network last."""
    groups: Dict[int, List[Tuple[Any, ...]]] = {}
    for info in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
        groups.setdefault(info[0], []).append(info)
    ranked = [(family in _dead_families, turn, place, info)
              for place, (family, infos) in enumerate(groups.items()) for turn, info in enumerate(infos)]
    return [row[3] for row in sorted(ranked, key=lambda row: row[:3])]


def _connect(address: Tuple[str, int], timeout: float, source_address: Any = None) -> socket.socket:
    """socket.create_connection, without spending the whole timeout on an address that never answers.

    On a network where IPv6 is advertised but broken, the standard version waits out the full
    timeout on every request before it tries IPv4. Each address gets CONNECT_TIMEOUT here; only
    if none of them connects do the silent ones get the full timeout, for a slow network.
    """
    last_error: Optional[OSError] = None
    pending = _addresses(*address)
    hung: Set[int] = set()
    for limit in (min(CONNECT_TIMEOUT, timeout), timeout):
        silent = []
        for info in pending:
            family, kind, proto, _, target = info
            sock = None
            try:
                sock = socket.socket(family, kind, proto)
                sock.settimeout(limit)
                if source_address:
                    sock.bind(source_address)
                sock.connect(target)
            except OSError as err:
                if sock is not None:
                    sock.close()
                last_error = err
                if isinstance(err, socket.timeout):
                    silent.append(info)
                    hung.add(family)
                continue
            _dead_families.update(hung - {family})
            _dead_families.discard(family)
            sock.settimeout(timeout)
            return sock
        pending = silent
        if limit >= timeout:
            break
    raise last_error or OSError(f"no address found for {address[0]}")


class _Connection(HTTPConnection):
    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect


class _SecureConnection(HTTPSConnection):
    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect


class _Handler(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_Connection, req)


class _SecureHandler(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_SecureConnection, req)


_opener = urllib.request.build_opener(_Handler, _SecureHandler)


DAY = 86400
LONGEST = 30 * DAY      # the longest any caller reuses an answer: a paid lookup's


def _cache_file(key: str, ttl: float):
    """Pages reused for a day at most are named apart, so that tidy_cache can tell them from answers worth keeping."""
    return config.cache_dir() / (hashlib.sha1(key.encode("utf-8")).hexdigest() + (".day.json" if ttl <= DAY else ".json"))


def tidy_cache() -> int:
    """Delete saved pages that are too old for anything to reuse. Returns how many."""
    gone = 0
    for path in config.cache_dir().glob("*.json"):
        try:
            if time.time() - path.stat().st_mtime > (DAY if path.name.endswith(".day.json") else LONGEST):
                path.unlink()
                gone += 1
        except OSError:
            pass        # another seek deleted it first
    return gone


def _cache_get(key: str, ttl: float) -> Optional[Response]:
    path = _cache_file(key, ttl)
    try:
        if time.time() - path.stat().st_mtime > ttl:
            return None
        blob = json.loads(path.read_text(encoding="utf-8"))
        return Response(blob["status"], blob["text"], blob["url"], blob.get("headers"), cached=True)
    except (OSError, ValueError, KeyError):
        return None


def _cache_put(key: str, resp: Response, ttl: float) -> None:
    try:
        _cache_file(key, ttl).write_text(
            json.dumps({"status": resp.status, "text": resp.text, "url": resp.url, "headers": resp.headers}),
            encoding="utf-8",
        )
    except OSError:
        pass


def _cache_key(method: str, url: str, body: Optional[bytes]) -> str:
    return method + " " + url + (" " + hashlib.sha1(body).hexdigest() if body else "")


def peek(url: str, method: str = "GET", params: Optional[Dict[str, Any]] = None, json_body: Any = None,
         cache_ttl: float = 0) -> Optional[Response]:
    """The cached response fetch() would reuse for this request, or None. Never touches the network."""
    if cache_ttl <= 0:
        return None
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
    body = json.dumps(json_body).encode("utf-8") if json_body is not None else None
    return _cache_get(_cache_key(method, url, body), cache_ttl)


def fetch(
    url: str,
    method: str = "GET",
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    json_body: Any = None,
    timeout: float = 25,
    cache_ttl: float = 0,
    retries: int = 2,
    form: Optional[Dict[str, str]] = None,
) -> Response:
    """Fetch a URL. HTTP error statuses come back as a Response; only transport failures raise NetError.

    cache_ttl > 0 reuses a stored 2xx response younger than that many seconds.
    form sends the fields as a URL-encoded body, the way a token endpoint expects them.
    Secrets belong in headers: the cache key covers the URL, params and body only.
    """
    if params:
        query = urllib.parse.urlencode(params, doseq=True)
        url = url + ("&" if "?" in url else "?") + query
    body = None
    send_headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip", "Accept": "*/*"}
    if json_body is not None:
        body = json.dumps(json_body).encode("utf-8")
        send_headers["Content-Type"] = "application/json"
    elif form is not None:
        body = urllib.parse.urlencode(form).encode("utf-8")
        send_headers["Content-Type"] = "application/x-www-form-urlencoded"
    send_headers.update(headers or {})

    cache_key = _cache_key(method, url, body)
    if cache_ttl > 0:
        hit = _cache_get(cache_key, cache_ttl)
        if hit is not None:
            return hit

    host = urllib.parse.urlsplit(url).netloc
    last_error: Optional[Exception] = None
    for attempt in range(retries + 1):
        _pace(host)
        req = urllib.request.Request(url, data=body, headers=send_headers, method=method)
        try:
            with _opener.open(req, timeout=timeout) as raw:
                resp = _read(raw, raw.status, raw.geturl())
        except urllib.error.HTTPError as err:
            resp = _read(err, err.code, url)
            if err.code in (429, 500, 502, 503, 504) and attempt < retries:
                retry_after = resp.headers.get("retry-after", "")
                delay = float(retry_after) if retry_after.isdigit() else 1.5 * (attempt + 1)
                time.sleep(min(delay, 20))
                continue
            return resp
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, HTTPException) as err:
            last_error = err
            if attempt < retries:
                time.sleep(1.0 * (attempt + 1))
                continue
            raise NetError(f"{method} {host}: {err}") from err
        if cache_ttl > 0 and resp.ok:
            _cache_put(cache_key, resp, cache_ttl)
        return resp
    raise NetError(f"{method} {host}: {last_error}")


def _read(raw: Any, status: int, url: str) -> Response:
    data = raw.read()
    headers = {k.lower(): v for k, v in raw.headers.items()} if raw.headers else {}
    cookies = (raw.headers.get_all("Set-Cookie") or []) if raw.headers else []
    if headers.get("content-encoding") == "gzip":
        try:
            data = gzip.decompress(data)
        except OSError:
            pass
    charset = "utf-8"
    ctype = headers.get("content-type", "")
    if "charset=" in ctype:
        charset = ctype.split("charset=")[-1].split(";")[0].strip() or "utf-8"
    try:
        text = data.decode(charset, errors="replace")
    except LookupError:
        text = data.decode("utf-8", errors="replace")
    return Response(status, text, url, headers, cookies=cookies)
