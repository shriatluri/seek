"""The page, there when the person logs in to their Mac.

`seek autostart on` leaves macOS a small file in ~/Library/LaunchAgents that runs `seek open` once at login,
without a browser. `off` takes it out again. The page itself is no different from one opened by hand.
"""
from __future__ import annotations

import os
import plistlib
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

from . import config, live

LABEL = "io.github.shriatluri.seek"
WAIT = 40       # seconds the page gets to answer when this is turned on


def _file(home: Optional[Path] = None) -> Path:
    return (home or Path.home()) / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _launchctl(*words: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *words], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30)


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _job() -> Dict[str, Any]:
    # The Python in use now first, then the system's, so an upgrade that moves the first does not end this.
    env = {"SEEK_NO_BROWSER": "1", "SEEK_HOME": str(config.root()),
           "PATH": os.pathsep.join([str(Path(sys.executable).parent), "/usr/local/bin", "/usr/bin", "/bin"])}
    for name, path in (("SEEK_DATA", config.data_dir()), ("SEEK_PROFILE", config.profile_path())):
        if os.environ.get(name):
            env[name] = str(path)
    log = str(config.data_dir() / "autostart.log")
    return {"Label": LABEL, "ProgramArguments": [str(live.COMMAND), "open"], "EnvironmentVariables": env,
            "RunAtLoad": True, "AbandonProcessGroup": True,     # the page outlives the command that starts it
            "StandardOutPath": log, "StandardErrorPath": log}


def works_here() -> bool:
    return sys.platform == "darwin"


def status(home: Optional[Path] = None) -> Dict[str, Any]:
    """Whether it is on, and which copy of seek it opens. Turned off in System Settings counts as off."""
    try:
        command = plistlib.loads(_file(home).read_bytes())["ProgramArguments"][0]
    except (OSError, ValueError, KeyError, IndexError, TypeError, plistlib.InvalidFileException):
        return {"on": False, "command": None, "blocked": False}
    try:
        said = _launchctl("print-disabled", _domain()).stdout
    except (OSError, subprocess.SubprocessError):
        said = ""       # the page asks this often and must not fail over it
    blocked = any(LABEL in line and ("=> disabled" in line or "=> true" in line) for line in said.splitlines())
    return {"on": not blocked, "command": command, "blocked": blocked}


def turn_on(home: Optional[Path] = None) -> Dict[str, Any]:
    """Set it up and run it once now, so what does not work shows today and not at the next login."""
    if not works_here():
        raise ValueError("this works on a Mac only. Elsewhere, have your login run: seek open")
    path = _file(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(_job()))
    _launchctl("enable", f"{_domain()}/{LABEL}")
    _launchctl("bootout", f"{_domain()}/{LABEL}")
    for _ in range(10):      # macOS may still be letting go of the one before
        said = _launchctl("bootstrap", _domain(), str(path))
        if said.returncode == 0:
            break
        time.sleep(0.3)
    else:
        path.unlink()
        raise OSError(f"macOS did not take it: {said.stdout.strip()}")
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        ended = re.search(r"last exit code = (\d+)", _launchctl("print", f"{_domain()}/{LABEL}").stdout)
        if ended and ended.group(1) != "0":
            break
        found = live.running() if ended else None       # a page that was already up says nothing about this way in
        if found:
            return {"on": True, "url": found["url"]}
        time.sleep(0.2)
    turn_off(home)
    raise OSError(f"the page did not start that way; see {config.data_dir() / 'autostart.log'}")


def turn_off(home: Optional[Path] = None) -> bool:
    """Take it out. A page that is running stays. False when there was nothing to take out."""
    path = _file(home)
    if not path.exists():
        return False
    path.unlink()
    _launchctl("bootout", f"{_domain()}/{LABEL}")
    return True
