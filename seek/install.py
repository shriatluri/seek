"""What is left to set up, and the starter lists a new checkout begins with."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from . import config, db, live, profile_doc

CODE = config.PACKAGE_DIR.parent          # where this checkout is, whatever SEEK_HOME says
COMMAND = CODE / "bin" / "seek"
PREFIX = "seek-"
MARK = "<!-- installed by seek -->"
START_PROMPT = "Set up seek for me"
RULES_HEADING = "## Rules that do not bend"


class Agent(NamedTuple):
    key: str
    label: str
    signs: Tuple[str, ...]      # folders under the home folder that show it is in use
    skills: str                 # its skills folder, under the home folder
    start: str = ""             # its command, when it takes a first message as an argument


SHARED = ".agents/skills"
AGENTS = (
    Agent("claude", "Claude Code", (".claude",), ".claude/skills", "claude"),
    Agent("codex", "Codex", (".codex",), SHARED, "codex"),
    Agent("cursor", "Cursor", (".cursor",), SHARED, "cursor-agent"),
    Agent("gemini", "Gemini CLI", (".gemini",), SHARED, "gemini -i"),
    Agent("copilot", "GitHub Copilot", (".copilot",), SHARED),
    Agent("opencode", "OpenCode", (".config/opencode", ".opencode"), SHARED),
    Agent("amp", "Amp", (".config/amp",), SHARED),
    Agent("goose", "Goose", (".config/goose",), SHARED),
    Agent("pi", "Pi", (".pi/agent",), SHARED),
    Agent("windsurf", "Windsurf", (".codeium/windsurf",), ".codeium/windsurf/skills"),
    Agent("antigravity", "Antigravity", (".gemini/antigravity", ".gemini/antigravity-ide", ".gemini/config"),
          ".gemini/config/skills"),
    Agent("openclaw", "OpenClaw", (".openclaw",), ".openclaw/skills"),
    Agent("shared", "any agent that reads ~/.agents/skills", (".agents",), SHARED),
)
BY_KEY = {agent.key: agent for agent in AGENTS}


def _claude_home(home: Path) -> Path:
    own = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(own).expanduser() if own else home / ".claude"


def skills_dir(agent: Agent, home: Path) -> Path:
    return _claude_home(home) / "skills" if agent.key == "claude" else home / agent.skills


def detected(home: Path) -> List[Agent]:
    """Agents that have left a folder behind. With none, the shared folder is the best bet."""
    found = [a for a in AGENTS if any((home / sign).is_dir() for sign in a.signs)
             or (a.key == "claude" and _claude_home(home).is_dir())]
    if any(a.skills == SHARED and a.key != "shared" for a in found):     # already covered by name
        found = [a for a in found if a.key != "shared"]
    return found or [BY_KEY["shared"]]


# --- the copies -----------------------------------------------------------------

def sources() -> Dict[str, Path]:
    return {path.parent.name: path for path in sorted((CODE / ".claude" / "skills").glob("*/SKILL.md"))}


def rules() -> str:
    """The section of CLAUDE.md that applies wherever seek is used."""
    text = (CODE / "CLAUDE.md").read_text(encoding="utf-8")
    _, found, rest = text.partition(RULES_HEADING + "\n")
    if not found:
        raise RuntimeError(f"CLAUDE.md has no section '{RULES_HEADING}'")
    return rest.split("\n## ", 1)[0].strip()


def render(name: str, text: str) -> str:
    """One skill as it reads outside the checkout."""
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not match:
        raise RuntimeError(f"the {name} skill has no frontmatter")
    head = re.sub(r"(?m)^name: .*$", lambda _: f"name: {PREFIX}{name}", match.group(1), count=1)
    command = shlex.quote(str(COMMAND))
    note = (
        f"{MARK}\n"
        f"> **seek is installed at `{CODE}`.** Wherever this file says `seek` or `bin/seek`, run\n"
        f"> `{command}`. Paths such as `data/` and `profile.json` are inside that folder. Other skills\n"
        f"> named here are installed with `{PREFIX}` in front: `reach` is `{PREFIX}reach`. \"The operator\" is\n"
        f"> the person you are working for. This file is replaced when seek is updated.\n"
    )
    return (f"---\n{head}\n---\n\n{note}\n{text[match.end():].strip()}\n\n"
            f"{RULES_HEADING}\n\n{rules()}\n")


def _ours(folder: Path) -> bool:
    try:
        return MARK in (folder / "SKILL.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False


def _drop(folder: Path) -> None:
    """Remove a copy of ours. Anything else someone put in the folder stays, and so does it."""
    (folder / "SKILL.md").unlink()
    try:
        folder.rmdir()
    except OSError:
        pass


def add_skills(target: Path) -> Dict[str, Any]:
    target.mkdir(parents=True, exist_ok=True)
    wanted = {PREFIX + name: render(name, path.read_text(encoding="utf-8")) for name, path in sources().items()}
    written, kept = [], []
    for name, text in wanted.items():
        folder = target / name
        if os.path.lexists(str(folder)) and not _ours(folder) and not _empty(folder):
            kept.append(name)
            continue
        folder.mkdir(exist_ok=True)
        (folder / "SKILL.md").write_text(text, encoding="utf-8")
        written.append(name)
    for folder in target.glob(PREFIX + "*"):        # a skill seek no longer has
        if folder.name not in wanted and _ours(folder):
            _drop(folder)
    return {"dir": str(target), "skills": written, "not_ours": kept}


def _empty(folder: Path) -> bool:
    return folder.is_dir() and not any(folder.iterdir())


def remove_skills(target: Path) -> int:
    ours = [folder for folder in target.glob(PREFIX + "*") if _ours(folder)]
    for folder in ours:
        _drop(folder)
    return len(ours)


# --- the command ----------------------------------------------------------------

def _is_seek(path: Path) -> bool:
    """Whether a link leads to the launcher of some seek checkout (this one or another)."""
    target = Path(os.path.realpath(str(path)))
    return target.name == "seek" and (target.parent.parent / "seek" / "cli.py").is_file()


def link_command(home: Path) -> Dict[str, Any]:
    link = home / ".local" / "bin" / "seek"
    if os.path.lexists(str(link)):
        if not link.is_symlink() or (link.exists() and not _is_seek(link)):
            return {"path": str(link), "linked": False, "on_path": False}
        link.unlink()
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(COMMAND)
    on_path = str(link.parent) in os.environ.get("PATH", "").split(os.pathsep)
    return {"path": str(link), "linked": True, "on_path": on_path}


def unlink_command(home: Path) -> bool:
    link = home / ".local" / "bin" / "seek"
    if link.is_symlink() and os.path.realpath(str(link)) == os.path.realpath(str(COMMAND)):
        link.unlink()
        return True
    return False


# --- the two entry points -------------------------------------------------------

def profile_lacks(prof: Dict[str, Any]) -> List[str]:
    """What a first scan and a first draft cannot do without. Takes the profile as written: the
    defaults `profile.load` fills in would hide what was never asked."""
    targets = prof.get("targets") or {}
    return [what for what, there in (
        ("your name", prof.get("name")), ("the roles you want", targets.get("roles")),
        ("your level", targets.get("levels")), ("where you want to work", targets.get("locations")),
        ("work you are proud of", (prof.get("pitch") or {}).get("proof")),
    ) if not there]


def setup_steps(conn) -> List[Dict[str, Any]]:
    """Where first-time setup stands: each step, whether it is done, and how to do it."""
    def count(sql: str) -> int:
        return conn.execute(sql).fetchone()[0]

    prof = profile_doc.read_raw()
    lacks = profile_lacks(prof)
    complete = profile_doc.check(prof)["complete"]
    boards, firms = count("SELECT COUNT(*) FROM boards"), count("SELECT COUNT(*) FROM vc_boards")
    scan = live.scanning()
    return [
        {"step": "sources", "done": bool(boards and firms), "how": "seek setup",
         "detail": f"{boards} company boards and {firms} venture firms watched"},
        {"step": "profile", "done": not lacks, "how": "the build-profile skill",
         "detail": f"{complete}% complete" + (f"; still needs {', '.join(lacks)}" if lacks else "")},
        {"step": "scan", "done": bool(db.kv_get(conn, "last_scan")),
         "how": "nothing: a scan is running now" if scan else "seek scan",
         "detail": f"{count('SELECT COUNT(*) FROM jobs')} postings stored"},
    ]


def seed(conn, table: str) -> Dict[str, int]:
    """Add the starter list of company boards or of venture firms."""
    if table == "boards":
        rows = json.loads((config.PACKAGE_DIR / "boards_seed.json").read_text(encoding="utf-8"))
        sql = "INSERT OR IGNORE INTO boards (ats, token, company_name, domain, origin) VALUES (?, ?, ?, ?, 'seed')"
        values = [(r["ats"], r["token"], r["company"], r.get("domain")) for r in rows]
    else:
        rows = json.loads((config.PACKAGE_DIR / "vc_seed.json").read_text(encoding="utf-8"))
        sql = "INSERT OR IGNORE INTO vc_boards (platform, host, board_id, name) VALUES (?, ?, ?, ?)"
        values = [(r["platform"], r["host"], r["board_id"], r["name"]) for r in rows]
    added = sum(conn.execute(sql, row).rowcount for row in values)
    conn.commit()
    return {"added": added, "total": len(rows)}


def first_seed(conn) -> None:
    """Fill a watchlist only while it is empty, so a board someone removed does not come back."""
    for table in ("boards", "vc_boards"):
        if not conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]:
            seed(conn, table)
