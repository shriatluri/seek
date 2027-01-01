"""`seek demo`: setup and a first day, played on the real page for an invented person.

The people, companies and addresses come from demo.json and are made up; the page says so while it
shows them. Everything else is the real thing: the same profile writer, scoring, picks, drafts and page.
It reads nothing from the network, sends nothing, and keeps its own folder under data/demo/, so a real
profile and database are never touched.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import company as company_mod
from . import config, db, facts, install, live, outreach, picks, pipeline, profile as profile_mod, profile_doc
from .people import rank_for_job
from .sources import contact, make_job
from .util import clip, now, now_iso, today

_LASTS = {"simplify": 2, "hn": 3, "yc": 10, "vc": 13, "boards": 14}     # how long reading each one takes, in beats
_COUNT = {"simplify": 1400, "hn": 380, "yc": 250, "vc": 70, "boards": 93}
_ASKS = {"engineering": "You will own features from the first sketch to production. New graduates are welcome.",
         "design": "You will own the product's design from research to shipped screens. 3+ years of experience in product design.",
         "marketing": "You will own how new customers find us, and the number that shows it. 4+ years of experience in marketing.",
         "success": "You will teach new customers the product and be the person they call. No experience in software needed."}
_SURE = {"published": "printed on the company's own site", "verified": "confirmed by their mail server",
         "accept_all": "the usual pattern, not confirmed", "guess": "a guess"}


def _data() -> Dict[str, Any]:
    return json.loads((config.PACKAGE_DIR / "demo.json").read_text(encoding="utf-8"))


def people() -> Dict[str, str]:
    return {key: f"{p['profile']['name']}: {p['title'][0].lower()}{p['title'][1:]}" for key, p in _data()["people"].items()}


def _home() -> Path:
    return config.PACKAGE_DIR.parent / "data" / "demo" if not os.environ.get("SEEK_DATA") else config.data_dir() / "demo"


def _enter(folder: Path) -> None:
    """Point this process, and the page it starts, at the demo's own folder, with every account left out."""
    os.environ.update(SEEK_DATA=str(folder), SEEK_PROFILE=str(folder / "profile.json"), HUNTER_API_KEY="", APOLLO_API_KEY="",
                      SEEK_GOOGLE_CLIENT_ID="", SEEK_GOOGLE_CLIENT_SECRET="")


def stop(home: Optional[Path] = None) -> int:
    """Stop the page of every demo that is running."""
    stopped = 0
    kept = {key: os.environ.get(key) for key in ("SEEK_DATA",)}
    for folder in sorted((home or _home()).glob("*")):
        if folder.is_dir():
            os.environ["SEEK_DATA"] = str(folder)
            stopped += live.stop()
    for key, value in kept.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    return stopped


class Player:
    """Says each line at a pace someone watching can read. With `step`, waits for Enter before each scene."""

    def __init__(self, step: bool = False, speed: float = 1.0):
        self.step, self.speed = step, speed
        self.color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")

    def wait(self, seconds: float) -> None:
        if self.speed:
            time.sleep(seconds / self.speed)

    def scene(self) -> None:
        if self.step:
            try:
                input()
            except EOFError:
                self.step = False

    def _name(self, who: str) -> str:
        return f"\033[1m{who}\033[0m" if self.color else who

    def you(self, text: str) -> None:
        sys.stdout.write(f"\n{self._name('You')}    ")
        for letter in text:
            sys.stdout.write(letter)
            sys.stdout.flush()
            self.wait(0.022)
        print()
        self.wait(0.7)

    def agent(self, *lines: str) -> None:
        for n, line in enumerate(lines):
            print((f"\n{self._name('Agent')}  " if n == 0 else "       ") + line, flush=True)
            self.wait(0.5)


def _posting(company: Dict[str, Any], field: str) -> Dict[str, Any]:
    title, place, pay, days = company["roles"][field]
    slug = company["name"].lower()
    site = f"https://{slug}.example"
    return make_job(
        f"demo:{slug}:{field}", company["source"], company["name"], title,
        company={"website": site, "domain": f"{slug}.example", "domain_source": "posting", "team_size": company["team_size"],
                 "one_liner": company["one_liner"], "tags": company["tags"], "stage": company["stage"], "investors": company["investors"]},
        url=f"{site}/jobs/{field}", apply_url=f"{site}/jobs/{field}", location=place, remote="Remote" in place, salary=pay,
        description=f"{company['name']}: {company['one_liner']}.\n\n{_ASKS[field]}\n\nWe are {company['team_size']} people. {place}. {pay}.",
        posted_at=(now() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"))


def _store(conn, companies: List[Dict[str, Any]], prof: Dict[str, Any]) -> None:
    pipeline.ingest(conn, [_posting(c, field) for c in companies for field in c["roles"]], prof)
    for company in companies:
        row = db.find_company(conn, company["name"])
        if row is None:
            continue
        raw = []
        for metric, value, text in company["facts"]:
            own = metric in ("customers", "users")      # the company says so itself; the rest is press
            site = f"https://{company['name'].lower()}.example" if own else f"https://startupnews.example/{company['name'].lower()}"
            raw.append({"metric": metric, "value": value, "text": text, "url": site, "date": today(),
                        "kind": "claimed" if own else "reported", **({"stage": company["stage"]} if metric == "round" else {})})
        clean, problems = facts.validate({"facts": raw}, row)
        if problems:
            raise ValueError(f"demo.json, {company['name']}: " + "; ".join(problems))
        facts.add_researched(conn, row["id"], clean)
    pipeline.rescore(conn, prof)


def _job_of(conn, company: str) -> Dict[str, Any]:
    found = db.one(conn, db.JOB_SELECT + " WHERE c.name = ? AND j.score > 0 ORDER BY j.score DESC LIMIT 1", (company,))
    if found is None:
        raise ValueError(f"demo.json picks {company}, which has no posting for this person")
    return found


def _contacts(conn, company: Dict[str, Any], job: Dict[str, Any], prof: Dict[str, Any]) -> List[str]:
    lines = []
    for name, title, role, status in company["people"]:
        address = f"{name.split()[0].lower()}@{company['name'].lower()}.example"
        fields = contact(name, role=role, source="company_site", title=title)
        fields.pop("full_name")
        person_id = db.upsert_person(conn, job["company_id"], name, **fields)
        db.set_person_email(conn, person_id, address, status, "site" if status == "published" else "pattern")
        db.link_person(conn, job["id"], person_id, rank_for_job({"role": role, "title": title}, company["team_size"]))
        person = db.one(conn, "SELECT * FROM people WHERE id = ?", (person_id,))
        text = outreach.draft(prof, job, person)
        outreach.save_draft(conn, job["id"], person_id, text["subject"], text["body"])
        lines.append(f"{name}, {title}: {address} ({_SURE[status]})")
    conn.commit()
    return lines


def play(who: str, step: bool = False, speed: float = 1.0, show: Optional[Callable[[], Dict[str, Any]]] = None) -> str:
    """Run the whole demo for one person. Returns the page's address."""
    data = _data()
    person = data["people"][who]
    home = _home()
    stop(home)
    folder = home / who
    if folder.is_dir():
        shutil.rmtree(str(folder))      # a demo starts from nothing each time; only demos live here
    folder.mkdir(parents=True)
    _enter(folder)
    lookup, company_mod.yc_lookup = company_mod.yc_lookup, lambda name: None     # the one thing in scoring that asks the network
    try:
        return _play(data, person, Player(step, speed), show or live.open_page)
    finally:
        company_mod.yc_lookup = lookup


def _play(data: Dict[str, Any], person: Dict[str, Any], player: Player, show: Callable[[], Dict[str, Any]]) -> str:
    def learn(fragment: Dict[str, Any]) -> None:
        profile_doc.write(profile_doc.merge(profile_doc.read_raw(), fragment))

    conn = db.connect()
    db.kv_set(conn, "demo", "1")
    conn.commit()
    url = show()["url"]
    print(f"Sample run for {person['profile']['name']}. The person, companies and addresses are invented.\nThe page: {url}")
    if player.step:
        print("Press Enter to start each scene.")
    player.scene()
    player.wait(3)

    player.you(install.START_PROMPT)
    player.agent("Your page is open and fills in as we go. To start I need two things: your resume, and what you",
                 "want: which roles, your level, which cities, and anything that rules a job out.")
    player.scene()
    player.you(person["asks"])
    learn(person["profile"])
    player.wait(3.5)
    learn({"targets": dict(person["targets"], investor_tiers=data["investor_tiers"]),
           "preferences": {"summary": person["wants"], "must_haves": [], "dealbreakers": person["exclude"].get("keywords", [])},
           **({"exclude": person["exclude"]} if person["exclude"] else {})})
    proof = [{"text": text, "tags": tags} for text, tags in person["proof"]]
    player.agent("Got it. These are the three lines I would lead with when we write to people:",
                 *[f"  - {line['text']}" for line in proof], "All true, and fine to use?")
    player.scene()
    player.you("Yes, all true.")
    learn({"pitch": {"intro": person["intro"], "proof": proof, "ask": "Would a 15-minute call next week make sense?"}})
    prof = profile_mod.load()

    player.agent("Thanks. I am reading the job boards now. Watch the page: matches appear as I find them.")
    player.wait(2)
    progress = live.ScanProgress(_LASTS)
    try:
        for beat in range(1, max(_LASTS.values()) + 1):      # all sources at once, each finding its companies as it goes
            player.wait(1.1)
            found = []
            for source, lasts in _LASTS.items():
                if beat <= lasts:
                    theirs = [c for c in data["companies"] if c["source"] == source]
                    found += theirs[len(theirs) * (beat - 1) // lasts:len(theirs) * beat // lasts]
                    progress.update(source, _COUNT[source] * beat // lasts, _COUNT[source], over=beat == lasts)
            if found:
                _store(conn, found, prof)
    finally:
        progress.finish()
    chosen = [{"job": _job_of(conn, name)["id"], "why": why, "doubt": doubt} for name, why, doubt in person["picks"]]
    clean, problems = picks.validate(conn, {"picks": chosen})
    if problems:
        raise ValueError("demo.json: " + "; ".join(problems))
    picks.save(conn, clean)
    db.kv_set(conn, "last_scan", now_iso())
    conn.commit()
    player.wait(2)

    first = _job_of(conn, person["picks"][0][0])
    player.agent("Done. My three favorites, with one honest doubt each:",
                 *[line for name, why, doubt in person["picks"]
                   for line in (f"  {name}, {_job_of(conn, name)['title']}", f"    {why}", f"    Doubt: {doubt}")])
    player.scene()
    player.wait(4)
    player.you(f"Who do I contact about {first['company']}?")
    company = next(c for c in data["companies"] if c["name"] == first["company"])
    found = _contacts(conn, company, first, prof)
    player.agent(*found, "Drafts to them are on your page, under Outreach. Read, change and send them yourself: I cannot.")
    conn.close()
    print(f"\nThat is the demo for {clip(person['profile']['name'], 40)}. The page stays open: {url}\nStop it with: seek demo --stop")
    return url
