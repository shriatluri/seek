#!/usr/bin/env python3
"""Try the whole of seek for real, as a new person would, in about a minute and a half. Sends nothing and leaves nothing behind.

    python3 scripts/smoke.py              this checkout
    python3 scripts/smoke.py --public     what the install command gives a stranger right now

It works in a temporary folder with an invented person's profile, so your own data is never opened: install, a real
scan of a few live sources, the people and drafts for one real posting, then the page and its locks. It needs the
internet. Exit code 1 if anything fails. The unit tests cover the details and are run alongside.
"""
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List

ROOT = Path(__file__).resolve().parent.parent
INSTALLER = "https://raw.githubusercontent.com/shriatluri/seek/main/install.sh"
SALARY = 187654      # an offer nobody has, looked for where it must not appear


class Smoke:
    def __init__(self, home: Path, public: bool):
        self.home, self.public, self.failed = home, public, 0
        self.code = home / ".seek" if public else ROOT
        kept = {key: value for key, value in os.environ.items() if not key.startswith(("SEEK_", "HUNTER_", "APOLLO_"))}
        # Empty keys win over a .env in the checkout, so no paid lookup can happen.
        self.env = dict(kept, HOME=str(home), SEEK_DATA=str(home / "data"), SEEK_PROFILE=str(home / "profile.json"),
                        SEEK_NO_BROWSER="1", SEEK_AUTO_WATCH="0", HUNTER_API_KEY="", APOLLO_API_KEY="",
                        SEEK_GOOGLE_CLIENT_ID="", SEEK_GOOGLE_CLIENT_SECRET="", SEEK_PYTHON=sys.executable)

    def seek(self, *args: str, text: str = "", timeout: int = 180) -> str:
        done = subprocess.run([str(self.code / "bin" / "seek"), *args], env=self.env, cwd=str(self.home), input=text,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=timeout)
        if done.returncode:
            raise AssertionError((done.stderr or done.stdout).strip()[-400:] or f"exit code {done.returncode}")
        return done.stdout

    def step(self, name: str, work: Callable[[], str]) -> bool:
        began = time.monotonic()
        try:
            said, ok = work(), True
        except Exception as err:      # one broken step must not hide the others
            said, ok = str(err) or type(err).__name__, False
            self.failed += 1
        print(f"{'ok  ' if ok else 'FAIL'}  {name:<9} {said}  ({time.monotonic() - began:.0f}s)", flush=True)
        return ok

    # --- the steps, in order

    def install(self) -> str:
        if self.public:
            env = dict(self.env)
            env.pop("SEEK_DATA"), env.pop("SEEK_PROFILE")
            done = subprocess.run(["sh", "-c", f"curl -fsSL {INSTALLER} | sh"], env=env, cwd=str(self.home), timeout=120,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            assert done.returncode == 0, done.stdout.decode("utf-8", "replace")[-400:]
        shutil.copy(str(self.code / "personas" / "maya-new-grad-engineer" / "profile.json"), str(self.home / "profile.json"))
        self.seek("profile", "check")
        return "the public install command works" if self.public else "this checkout, with an invented person's profile"

    def scan(self) -> str:
        found = json.loads(self.seek("scan", "--sources", "yc,hn,simplify", "--yc-limit", "40", "--quiet", "--json"))["sources"]
        broken = [name for name, stats in found.items() if "error" in stats]
        assert not broken, f"could not read {', '.join(broken)}: {found[broken[0]]['error']}"
        assert sum(stats["kept"] for stats in found.values()), "nothing matched"
        return f"{sum(s['seen'] for s in found.values()):,} real postings read, {sum(s['kept'] for s in found.values())} match"

    def reach(self) -> str:
        roles = [role for company in json.loads(self.seek("jobs", "--json")) for role in company["roles"] if role["source"] == "yc"]
        assert roles, "no YC posting to try"
        found = json.loads(self.seek("reach", str(roles[0]["id"]), "--free", "--count", "1", "--no-files", "--json"))
        assert found["people"], "no one found for a posting that names its founders"
        assert found["drafts"], "no draft written"
        status = {row["status"] for row in json.loads(self.seek("outreach", "--json"))}
        assert status == {"drafted"}, f"every message must wait for you, but some are {status}"
        return f"{len(found['people'])} contacts and {len(found['drafts'])} drafts for one posting; nothing sent"

    def offer(self) -> str:
        self.seek("offer", "save", "new", "-", text=json.dumps({"company": "Invented Co", "base": SALARY}))
        self.seek("ui", "--export", str(self.home / "page.html"))
        shown = (self.home / "page.html").read_text(encoding="utf-8")
        assert str(SALARY) not in shown and f"{SALARY:,}" not in shown, "the exported page shows an offer's amount"
        return "an offer is kept and its amount stays out of what you export"

    def page(self) -> str:
        self.seek("open")
        record = json.loads((self.home / "data" / "ui.json").read_text(encoding="utf-8"))

        def ask(method: str, path: str, body: Any = None, **headers: str) -> Any:
            link = http.client.HTTPConnection("127.0.0.1", record["port"], timeout=20)
            try:
                link.request(method, path, None if body is None else json.dumps(body), {k.replace("_", "-"): v for k, v in headers.items()})
                reply = link.getresponse()
                return reply.status, reply.read().decode("utf-8")
            finally:
                link.close()
        status, shown = ask("GET", "/")
        assert status == 200 and '"token"' in shown, f"the page answered {status}"
        assert str(SALARY) not in shown, "the page shows an offer's amount before you open it"
        assert ask("GET", "/api/state")[0] == 200, "the page cannot load its data"
        job = json.loads(self.seek("jobs", "--json"))[0]["roles"][0]["id"]
        act: Dict[str, Any] = {"kind": "status", "job": job, "status": "shortlisted"}
        token = re.search(r'"token": ?"([^"]+)"', shown).group(1)      # type: ignore[union-attr]
        assert ask("POST", "/api/action", act)[0] == 403, "a change without the page's token was accepted"
        status, said = ask("POST", "/api/action", act, X_Seek_Token=token)
        assert status == 200, f"shortlisting a job failed: {said[:200]}"
        assert json.loads(self.seek("show", str(job), "--json"))["job"]["status"] == "shortlisted", "the change was not kept"
        assert ask("GET", "/", Host="evil.example")[0] == 403, "another site's name was answered"
        return "opens, keeps a change you make, and refuses everyone else"

    def close(self) -> None:
        if (self.code / "bin" / "seek").exists():
            subprocess.run([str(self.code / "bin" / "seek"), "open", "--stop"], env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main(args: List[str]) -> int:
    if [arg for arg in args if arg != "--public"]:
        print(__doc__)
        return 2
    began = time.monotonic()
    units = subprocess.Popen([sys.executable, "-W", "ignore", "-m", "unittest", "discover", "-s", "tests", "-t", "."], cwd=str(ROOT),
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)

    def tests() -> str:
        said = units.communicate(timeout=180)[0]
        assert units.returncode == 0, said.strip()[-600:]
        return re.search(r"Ran \d+ tests", said).group(0).replace("Ran ", "") + " pass"      # type: ignore[union-attr]
    with tempfile.TemporaryDirectory(prefix="seek-smoke-") as folder:
        smoke = Smoke(Path(folder).resolve(), "--public" in args)
        try:
            if smoke.step("install", smoke.install) and smoke.step("scan", smoke.scan):
                smoke.step("contacts", smoke.reach)
                smoke.step("offers", smoke.offer)
                smoke.step("page", smoke.page)
        finally:
            smoke.close()
            smoke.step("tests", tests)
    print(f"\n{'All of it works' if not smoke.failed else str(smoke.failed) + ' failed'}, in {time.monotonic() - began:.0f} seconds.")
    return 1 if smoke.failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
