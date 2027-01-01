"""Add seek to the coding agents on this machine, and say what is left to set up.

Agents read a skill from a folder with a SKILL.md in it, kept under their own home folder. Most
share ~/.agents/skills; a few have their own. `seek install` writes a copy of each skill in
.claude/skills/ into the folders of the agents it finds, and links the `seek` command.

A copy differs from the original in three ways, because it is read far from this checkout:
its name starts with `seek-` (so `track` or `reach` cannot collide with someone else's skill),
it gives the full path of the command, and it carries the rules from CLAUDE.md, which an agent
working in another folder would never see.

Every copy holds MARK. Only a file that holds it is ever replaced or removed.
"""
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

def _plan(keys: List[str], folder: Optional[str], home: Path) -> List[Tuple[Path, List[str]]]:
    """Folders to write to, each with the agents it serves. Several agents share one folder."""
    unknown = [key for key in keys if key not in BY_KEY]
    if unknown:
        raise ValueError(f"no agent called {', '.join(unknown)}. Known: {', '.join(BY_KEY)}. "
                         "For any other, give its skills folder with --dir")
    plan: Dict[Path, List[str]] = {}
    for agent in ([BY_KEY[key] for key in keys] if keys or folder else detected(home)):
        plan.setdefault(skills_dir(agent, home), []).append(agent.label)
    if folder:
        plan.setdefault(Path(folder).expanduser().resolve(), []).append("your folder")
    return list(plan.items())


def install(keys: List[str], folder: Optional[str] = None, home: Optional[Path] = None) -> Dict[str, Any]:
    home = home or Path.home()
    plan = _plan(keys, folder, home)
    command = link_command(home)
    places = [dict(add_skills(target), agents=labels) for target, labels in plan]
    guide = next((str(Path(p["dir"]) / f"{PREFIX}setup" / "SKILL.md") for p in places
                  if f"{PREFIX}setup" in p["skills"]), None)
    return {"home": str(CODE), "command": command, "places": places, "setup_skill": guide}


def install_text(result: Dict[str, Any], by_hand: bool = False) -> str:
    """What happened. A person gets the short version; an agent is told where to carry on."""
    command = result["command"]
    agents = [label for place in result["places"] for label in place["agents"]]
    lines = [f"seek is installed in {result['home']}", f"Added to {', '.join(agents)}"]
    for place in result["places"]:
        if place["not_ours"]:
            lines.append(f"Left alone in {place['dir']}, seek did not write them: {', '.join(place['not_ours'])}")
    if not command["linked"]:
        lines.append(f"{command['path']} is something else, so the command was not linked. Use {COMMAND}")
    lines.append("Open your page any time with: " + (
        "seek" if command["linked"] and command["on_path"] else command["path"] if command["linked"] else str(COMMAND)))
    if not by_hand:
        lines += ["", f'Next: say "{START_PROMPT}" to your agent.']
        if result["setup_skill"]:
            lines.append(f"An agent that ran this for someone carries on with {result['setup_skill']}")
    return "\n".join(lines)


def _ready_agents(result: Dict[str, Any]) -> List[Agent]:
    """Agents that got the skills and can be started from a terminal with a first message."""
    served = {label for place in result["places"] for label in place["agents"]}
    return [a for a in AGENTS if a.start and a.label in served and shutil.which(a.start.split()[0])]


def carry_on(result: Dict[str, Any]) -> int:
    """After a person ran the installer: show the page and, the first time, start their agent on the setup."""
    conn = db.connect()
    first_seed(conn)
    try:
        print(live.open_text(live.open_page()))
    except OSError as err:
        print(f"The page did not open: {err}")
    ready = _ready_agents(result)
    if db.kv_get(conn, "last_scan"):
        return 0                # an update, not a first install
    conn.close()
    if not ready:
        print(f'\nNext: open your agent and say "{START_PROMPT}".')
        return 0
    try:
        keys = open("/dev/tty", "r+b", buffering=0)     # in `curl | sh` standard input is the script
    except OSError:
        print(f'\nNext: {ready[0].start} "{START_PROMPT}"')
        return 0
    chosen = _choose(ready, keys)
    if chosen is None:
        print(f'\nWhen you are ready: open your agent and say "{START_PROMPT}".')
        return 0
    os.dup2(keys.fileno(), 0)
    os.chdir(str(CODE))         # so the agent may write the profile without asking about each file
    words = chosen.start.split() + [START_PROMPT]
    os.execvp(words[0], words)
    return 1                    # not reached


def _choose(ready: List[Agent], keys: Any) -> Optional[Agent]:
    if len(ready) == 1:
        asked = f"\nPress Enter to set it up with {ready[0].label} (Ctrl-C for later) "
    else:
        names = "   ".join(f"{i} {agent.label}" for i, agent in enumerate(ready, 1))
        asked = f"\n{names}\nPress Enter to set it up with {ready[0].label}, or type a number (Ctrl-C for later) "
    try:
        while True:
            keys.write(asked.encode("utf-8"))
            line = keys.readline()
            reply = line.decode("utf-8", "replace").strip()
            if not line:
                return None
            if not reply:
                return ready[0]
            if reply.isdigit() and 1 <= int(reply) <= len(ready):
                return ready[int(reply) - 1]
    except KeyboardInterrupt:
        keys.write(b"\n")
        return None


def remove(keys: List[str], folder: Optional[str] = None, home: Optional[Path] = None) -> Dict[str, Any]:
    """Take the skills back out. The checkout, the profile and the data are never touched."""
    home = home or Path.home()
    if keys or folder:
        targets = [target for target, _ in _plan(keys, folder, home)]
    else:
        targets = sorted({skills_dir(agent, home) for agent in AGENTS})
    gone = {str(target): remove_skills(target) for target in targets}
    unlinked = unlink_command(home) if not (keys or folder) else False
    return {"removed": {k: v for k, v in gone.items() if v}, "command_unlinked": unlinked, "home": str(CODE)}


def status(home: Optional[Path] = None) -> List[Dict[str, Any]]:
    home = home or Path.home()
    found = {a.key for a in detected(home)}
    return [{"key": a.key, "agent": a.label, "found": a.key in found or (a.key == "shared" and (home / SHARED).is_dir()), "dir": str(skills_dir(a, home)),
             "installed": _ours(skills_dir(a, home) / f"{PREFIX}setup")} for a in AGENTS]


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
