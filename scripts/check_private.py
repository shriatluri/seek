#!/usr/bin/env python3
"""Look for personal details in what git would publish. Run it before pushing; it prints nothing secret.

It reads your own profile.json and offers, if this checkout has them, and looks for your name, email, links and the
sentences about you in every tracked file and in the commits that are not on a remote yet, what they added and took out again
included. It also refuses tracked files that must stay local, home-folder paths, sign-in keys, phone numbers, and commits that
carry a real email address. Exit code 1 if it finds any.

It cannot see everything: not what is in a picture, not a sentence you reworded, and not the names of your schools and
employers, which ordinary text has too. Read your change yourself as well.
"""
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
LOCAL_ONLY = re.compile(r"^(profile\.json|\.env|data/.*|MEMORY\.md|.*\.db)$")
HOME = re.compile(r"(?<![\w.:/-])/(?:Users|home)/(?!you\b|me\b|runner\b)[A-Za-z0-9._-]+")
KEY = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{30,}|sk-[A-Za-z0-9_-]{24,}|xox[abprs]-[\w-]{20,}|AKIA[A-Z0-9]{16}|"
                 r"GOCSPX-[\w-]{20,}|ya29\.[\w-]{20,})|-----BEGIN [A-Z ]*PRIVATE KEY")
PHONE = re.compile(r"(?<![\w.-])(?:\+1[ .-]?)?(?:\(\d{3}\) ?|\d{3}[.-])(?!555)\d{3}[.-]\d{4}(?![\w-])")
NOREPLY = ("@users.noreply.github.com", "noreply@github.com")
ANYONES = ("title", "question", "degree", "field", "kind")      # seek's own words, or ones many people share
LONG = 25        # a sentence this long is yours; a shorter one may be anybody's


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=str(ROOT), capture_output=True, text=True, errors="replace").stdout


def strings(value: Any, where: str = "") -> Iterator[Tuple[str, str]]:
    if isinstance(value, dict):
        for key, inner in value.items():
            yield from strings(inner, f"{where}.{key}" if where else key)
    elif isinstance(value, list):
        for inner in value:
            yield from strings(inner, where)
    elif isinstance(value, str):
        yield where, value.strip()


def private(root: Path) -> Dict[str, str]:
    """What is personal in this checkout: {text: where it comes from}."""
    found: Dict[str, str] = {}
    try:
        profile = json.loads((root / "profile.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        profile = {}
    for where, text in strings({k: v for k, v in profile.items() if k not in ("targets", "exclude", "updated_at")}):
        if where.split(".")[-1] in ANYONES:
            continue
        if where in ("name", "email") or where.startswith("links.") or len(text) >= LONG:
            text = re.sub(r"^https?://(www\.)?|/$", "", text)
            if len(text) >= 6 and not text.startswith("github.com/"):      # a public repo already names its owner
                found[text.lower()] = f"your profile, {where}"
    store = root / "data" / "seek.db"
    if store.is_file():
        try:
            with sqlite3.connect(f"file:{store}?mode=ro", uri=True) as conn:
                conn.row_factory = sqlite3.Row
                for row in conn.execute("SELECT * FROM offers"):
                    found.update({str(v).lower(): f"an offer, {k}" for k, v in dict(row).items()
                                  if isinstance(v, str) and len(v) >= LONG})
        except sqlite3.Error:
            pass        # no offers table yet
    return found


def added() -> Dict[str, str]:
    """What the commits not pushed yet added, by file, even if a later one took it out: a push publishes each of them."""
    lines: Dict[str, List[str]] = {}
    name = ""
    for line in git("log", "HEAD", "--not", "--remotes", "-p", "--no-color", "--no-ext-diff", "--format=").splitlines():
        if line.startswith("+++ "):
            name = "unpushed change to " + line[6:]
        elif line.startswith("+"):
            lines.setdefault(name, []).append(line[1:])
    return {name: "\n".join(text) for name, text in lines.items()}


def ignored(root: Path) -> List[str]:
    """Files git tracks although .gitignore says they are private: someone added them by force."""
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--ignored", "--exclude-per-directory=.gitignore"],
                         cwd=str(root), stdout=subprocess.PIPE, universal_newlines=True).stdout
    return [f"{name}: .gitignore says this is private, but git has it. Take it out: git rm --cached <file>"
            for name in out.split("\0") if name]


def check(files: Dict[str, str], commits: List[Tuple[str, str, str]], known: Dict[str, str]) -> List[str]:
    """Problems, each naming the place and the kind of detail but never the detail. Commits are (id, email, message)."""
    problems = []
    for name, text in files.items():
        if LOCAL_ONLY.match(name):
            problems.append(f"{name}: this file must stay on your computer")
        for number, line in enumerate(text.splitlines(), 1):
            low = line.lower()
            problems += [f"{name}:{number}: has {where}" for text_, where in known.items() if text_ in low]
            if HOME.search(line):
                problems.append(f"{name}:{number}: has a path in someone's home folder")
            if KEY.search(line):
                problems.append(f"{name}:{number}: has what looks like a sign-in key")
            if PHONE.search(line):
                problems.append(f"{name}:{number}: has what looks like a phone number")
    for commit, email, message in commits:
        if not all(one.endswith(NOREPLY) for one in email.split()):
            problems.append(f"commit {commit[:8]}: carries a real email address. Use the no-reply one from "
                            "https://github.com/settings/emails: git config user.email <it>")
        problems += [f"commit {commit[:8]}: its message has {where}" for text_, where in known.items() if text_ in message.lower()]
    return problems


def main() -> int:
    files = {}
    for name in git("ls-files", "-z").split("\0"):
        path = ROOT / name
        if name and path.is_file() and not path.is_symlink():
            files[name] = path.read_bytes().decode("utf-8", errors="ignore")
    log = git("log", "HEAD", "--not", "--remotes", "--format=%H%x1f%ae %ce%x1f%B%x1e")
    commits = [tuple(part.strip().split("\x1f", 2)) for part in log.split("\x1e") if part.strip()]
    count = len(files)
    files.update(added())
    known = private(ROOT)
    problems = ignored(ROOT) + check(files, commits, known)
    print("\n".join(problems) if problems else
          f"Nothing personal found in {count} files and {len(commits)} new commits" +
          (f" ({len(known)} details of yours looked for)." if known else ". There is no profile here to compare with."))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
