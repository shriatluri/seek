"""How far a running scan has got, for other processes to show.

The scan leaves its progress in data/scan.json while it runs.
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
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

from . import config
from .util import now_iso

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
    """Wraps the list of sources a scan goes through, noting which one it is on. It writes a small file
    and not the database, because a scan holds the database for long stretches."""

    def __init__(self, sources: Iterable[str]):
        self.state: Dict[str, Any] = {"pid": os.getpid(), "started": now_iso(), "sources": list(sources),
                                      "done": [], "now": None, "note": ""}
        self._written = 0.0
        self._lock = threading.Lock()

    def _save(self) -> None:
        try:
            _write(_scan_path(), self.state)
        except OSError:
            pass        # progress is a courtesy; a scan does not fail over it
        self._written = time.monotonic()

    def __iter__(self) -> Iterator[str]:
        for source in self.state["sources"]:
            with self._lock:
                self.state.update(now=source, note="")
                self._save()
            yield source
            with self._lock:
                self.state["done"].append(source)
                self._save()

    def note(self, message: str) -> None:
        with self._lock:
            self.state["note"] = message.strip()[:120]
            if time.monotonic() - self._written > 1:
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
    return {key: data.get(key) for key in ("started", "sources", "done", "now", "note")}


# --- the page's server -----------------------------------------------------------
