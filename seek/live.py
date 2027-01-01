"""The page as something that is simply there: started in the background, opened once, kept current.

`seek open` (or just `seek` in a terminal) finds the page's server or starts it, then shows it in the
browser. The server records where it listens in data/ui.json. A scan, which runs in another process,
leaves how far it has got in data/scan.json, and the page reads that while it is running.
"""
from __future__ import annotations

import http.client
import json
import os
import random
import signal
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from . import config
from .util import now_iso

CODE = config.PACKAGE_DIR.parent
COMMAND = CODE / "bin" / "seek"
PORTS = range(8765, 8785)
START_WAIT = 30         # seconds a new server gets to answer on a slow machine
SEEN_RECENTLY = 70      # seconds; a page in a background tab may ask only once a minute


def _write(path: Path, data: Dict[str, Any]) -> None:
    scratch = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    scratch.write_text(json.dumps(data), encoding="utf-8")
    os.replace(str(scratch), str(path))


def _read(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _alive(pid: Any) -> bool:
    try:
        os.kill(int(pid), 0)
    except PermissionError:
        return True
    except (OSError, TypeError, ValueError):
        return False
    return True


# --- a scan's progress -----------------------------------------------------------

def _scan_path() -> Path:
    return config.data_dir() / "scan.json"


class ScanProgress:
    """How far a scan has got with each of its sources, which are read at the same time. It writes a small
    file and not the database, because a page asks for this every few seconds."""

    def __init__(self, sources: Iterable[str]):
        self.state: Dict[str, Any] = {"pid": os.getpid(), "started": now_iso(), "sources": list(sources), "at": {}, "done": []}
        self._written = 0.0
        self._save()

    def _save(self) -> None:
        try:
            _write(_scan_path(), self.state)
        except OSError:
            pass        # progress is a courtesy; a scan does not fail over it
        self._written = time.monotonic()

    def update(self, source: str, done: int = 0, total: int = 0, over: bool = False) -> None:
        """`done` of `total` parts of this source are read; `over` when nothing of it is left to do."""
        self.state["at"][source] = [done, total]
        if over and source not in self.state["done"]:
            self.state["done"].append(source)
        if over or time.monotonic() - self._written > 1:
            self._save()

    def finish(self) -> None:
        if _read(_scan_path()).get("pid") == os.getpid():
            try:
                _scan_path().unlink()
            except OSError:
                pass


def scanning() -> Optional[Dict[str, Any]]:
    """What a running scan is doing, or None. One that was killed does not count."""
    data = _read(_scan_path())
    if not _alive(data.get("pid")):
        return None
    return {"started": data.get("started"), "sources": data.get("sources") or [], "at": data.get("at") or {},
            "done": data.get("done") or []}


# --- the page's server -----------------------------------------------------------

def _server_path() -> Path:
    return config.data_dir() / "ui.json"


def code_stamp() -> int:
    """Changes when the code or .env does, so `seek open` replaces a server still running on the old one."""
    files: List[Path] = [*config.PACKAGE_DIR.rglob("*.py"), config.PACKAGE_DIR / "ui.html", config.root() / ".env"]
    return max(path.stat().st_mtime_ns for path in files if path.exists())


def announce_server(port: int) -> None:
    _write(_server_path(), {"pid": os.getpid(), "port": port})


def running() -> Optional[Dict[str, Any]]:
    """The server this data folder's page is served by, if it answers and is the one recorded."""
    record = _read(_server_path())
    port, pid = record.get("port"), record.get("pid")
    if not isinstance(port, int) or not _alive(pid):
        return None
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        link.request("GET", "/api/ping")
        found = json.loads(link.getresponse().read().decode("utf-8"))
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        link.close()
    if not isinstance(found, dict) or found.get("app") != "seek" or found.get("pid") != pid:
        return None
    return dict(found, port=port, url=f"http://127.0.0.1:{port}/")


def stop() -> bool:
    found = running()
    if not found:
        return False
    os.kill(found["pid"], signal.SIGTERM)
    for _ in range(50):
        if not running():
            return True
        time.sleep(0.05)
    return False


def _free_port(usual: bool = True) -> int:
    """The port this page had before, if it is free, so an open tab keeps working; then the first free one."""
    before = [port for port in [_read(_server_path()).get("port")] if port in PORTS]
    for port in before + list(PORTS) if usual else random.sample(PORTS, len(PORTS)):
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)     # as the server does: one just closed is free
            try:
                probe.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise OSError(f"ports {PORTS[0]} to {PORTS[-1]} are all in use")


def start() -> Dict[str, Any]:
    """The running server, started first if need be."""
    found = running()
    if found and found.get("stamp") == code_stamp():
        return found
    if found:
        stop()
    log = config.data_dir() / "ui.log"
    env = dict(os.environ, SEEK_PYTHON=sys.executable, SEEK_HOME=str(config.root()))
    for attempt in range(4):      # something else may take the free port first
        with open(log, "wb") as out:
            child = subprocess.Popen([str(COMMAND), "ui", "--no-open", "--port", str(_free_port(attempt == 0))], env=env, cwd=str(CODE),
                                     stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
        deadline = time.monotonic() + START_WAIT
        while child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
            found = running()
            if found:
                return found
        if child.poll() is None:      # slow is no reason to start a second one: two would answer for one page
            child.terminate()
            child.wait()
            break
    raise OSError(f"the page did not start; see {log}")


def has_browser() -> bool:
    """False where opening one would fail or start a text browser in the terminal."""
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SEEK_NO_BROWSER"):
        return False
    return sys.platform == "darwin" or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def open_page(always: bool = True) -> Dict[str, Any]:
    """Show the page. Unless `always`, a page that is already open somewhere is left as the one."""
    found = start()
    seen = found.get("seen")
    result = {"url": found["url"], "opened": False, "already_open": seen is not None and seen < SEEN_RECENTLY}
    if has_browser() and (always or not result["already_open"]):
        try:
            result["opened"] = bool(webbrowser.open(found["url"]))
        except webbrowser.Error:
            pass
    return result


def open_text(result: Dict[str, Any]) -> str:
    url = result["url"]
    if result["opened"]:
        return f"Your page is open: {url}"
    if result["already_open"]:
        return f"Your page is already open: {url}"
    if os.environ.get("SSH_CONNECTION"):
        port = url.rstrip("/").rsplit(":", 1)[1]
        return f"Your page is at {url} on this machine. From yours: ssh -L {port}:127.0.0.1:{port} <this machine>, then open it."
    return f"Open your page: {url}"
