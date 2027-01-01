"""Reading every job source at once, and showing what is found as it is found.

Each source is read on a thread of its own, which only fetches. One thread, the caller's, scores and stores
what they bring, so the database has a single writer. A posting is stored as soon as it is seen; where
its source lists it without the text, the text is fetched afterwards and the posting scored again. How
often any one site is asked is decided in `http`, which spaces requests per host however many threads ask.
"""
from __future__ import annotations

import queue
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple

from . import company as company_mod
from . import config, db, facts, fields, http, pipeline
from .sources import ats, hn, simplify, vc, yc
from .util import as_done, now_iso

# Quick ones first: they are started in this order and shown in it.
ALL_SOURCES = ("simplify", "hn", "yc", "vc", "boards")
TEXT_WORKERS = 8         # postings whose text is fetched at the same time, over all sources
BOARD_WORKERS = 6        # company boards read at the same time
LOOK_AGAIN = 15          # seconds after which companies stored meanwhile are taken into account in scoring

Job = Dict[str, Any]
Part = Tuple[int, int, Any]      # parts of the source read so far, parts in all, and what this one held


class Source:
    """One source during one scan. `read` runs on the source's own thread and must leave the database alone;
    everything else runs on the scan's thread."""

    name = ""
    texts = 80           # postings per scan whose text is fetched when the source lists them without it

    def __init__(self, scan: "Scan"):
        self.scan = scan
        self.seen: Set[str] = set()
        self.kept: Dict[str, int] = {}       # uid: score, for what was worth storing
        self.near: Dict[str, Job] = {}       # fits, but not at a company known to be worth storing yet
        self.new_ids: List[int] = []
        self.extra: Dict[str, Any] = {}      # what this source adds to its result
        self.error: Optional[str] = None
        self.reading = self.fetching = 0
        self.done = self.total = 0

    def read(self) -> Iterator[Part]:
        raise NotImplementedError

    def take(self, found: Any) -> None:
        """Store what one part held."""
        self.store(found)

    def read_all(self) -> None:
        """Every part has been read; texts may still be on their way."""

    def finish(self) -> None:
        """Everything is stored, texts included."""

    def waiting(self) -> bool:
        return bool(self.reading or self.fetching)

    def store(self, jobs: Iterable[Job], texts_now: bool = True) -> None:
        for job in jobs:
            if not job.get("company_name") or not job.get("title"):
                self.seen.add(job["uid"])
                continue
            if not job.get("description"):      # read on an earlier scan, so there is no need to ask again
                stored = db.one(self.scan.conn, "SELECT description FROM jobs WHERE uid = ?", (job["uid"],))
                job["description"] = (stored or {}).get("description") or ""
            self.seen.add(job["uid"])
            if self._save(job) and texts_now:
                self.fetch_text(job)

    def _save(self, job: Job) -> bool:
        points, reasons = self.scan.judge(job)
        if points < pipeline.STORE_MIN and job["uid"] not in self.kept:
            if points > 0:
                self.near[job["uid"]] = job
            return False
        try:
            saved = pipeline.store_job(self.scan.conn, job, points, reasons)
        except ValueError:
            return False
        self.kept[job["uid"]] = points
        self.near.pop(job["uid"], None)
        if saved["created"]:
            self.new_ids.append(saved["id"])
        return True

    def second_look(self) -> None:
        """Judge the near misses again. With every source read at once, a company's own board may be read
        before the venture boards say who backs it."""
        self.scan.judge.look_again()
        for job in list(self.near.values()):
            self._save(job)

    def fetch_text(self, job: Job) -> None:
        if self.texts > 0 and pipeline._can_hydrate(job):
            self.texts -= 1
            self.fetching += 1
            self.scan.fetch_text(self, job)

    def take_text(self, job: Job) -> None:
        self.fetching -= 1
        if job.get("description"):
            self._save(job)

    def result(self) -> Dict[str, Any]:
        out = {"seen": len(self.seen), "kept": len(self.kept), "new": len(self.new_ids), "new_ids": self.new_ids, **self.extra}
        return dict(out, error=self.error) if self.error else out


class Simplify(Source):
    name = "simplify"

    def read(self) -> Iterator[Part]:
        levels = set((self.scan.profile.get("targets") or {}).get("levels") or [])
        lists = (["new_grad"] if "new_grad" in levels or not levels else []) + (["intern"] if "intern" in levels else [])
        for done, kind in enumerate(lists, 1):
            jobs = simplify.scan(kind, self.scan.max_age_days)
            self.scan.say(f"Simplify, {kind.replace('_', ' ')}: {len(jobs)} recent listings")
            yield done, len(lists), jobs


class HackerNews(Source):
    name = "hn"

    def read(self) -> Iterator[Part]:
        thread = hn.latest_thread()
        self.scan.say(f"HN: {thread['title'] if thread else 'no thread found'}")
        if thread:
            yield 1, 1, hn.scan(thread["id"], fields.other_roles(self.scan.profile))


class YCombinator(Source):
    name = "yc"

    def __init__(self, scan: "Scan"):
        super().__init__(scan)
        self.companies: Set[str] = set()

    def read(self) -> Iterator[Part]:
        self.scan.say(f"YC: reading up to {self.scan.yc_limit or 'all'} hiring companies")
        for done, total, jobs in yc.read(self.scan.profile, limit=self.scan.yc_limit):
            if done % 25 == 0:
                self.scan.say(f"  YC {done}/{total} companies")
            yield done, total, jobs

    def take(self, found: List[Job]) -> None:
        self.companies.update(job["company_name"] for job in found)
        self.store(found)

    def read_all(self) -> None:
        if not self.error:
            self.extra["closed"] = pipeline.mark_closed(self.scan.conn, "yc:", self.seen, self.companies)


class Ventures(Source):
    """The watched venture firms' portfolio boards; then the company boards their matches live on are watched."""

    name = "vc"
    texts = 120

    def __init__(self, scan: "Scan"):
        super().__init__(scan)
        self.boards = db.rows(scan.conn, "SELECT * FROM vc_boards WHERE enabled = 1 ORDER BY name")
        self.known: Dict[str, Job] = {}
        self.extra = {"failed": [], "watched": []}

    def read(self) -> Iterator[Part]:
        if not self.boards:
            self.scan.say("vc: no VC boards watched. Add the starter list with: seek vcs seed")
            return
        self.scan.say(f"VC boards: reading {len(self.boards)}")
        for done, found in enumerate(vc.read(self.boards, self.scan.profile), 1):
            if done % 10 == 0 or done == len(self.boards):
                self.scan.say(f"  VC boards {done}/{len(self.boards)}")
            yield done, len(self.boards), found

    def take(self, found: Any) -> None:
        board, jobs, error = found
        if error:
            self.extra["failed"].append(error)
            return
        self.store(vc.merge(self.known, jobs), texts_now=False)
        self.scan.conn.execute("UPDATE vc_boards SET last_scan = ?, last_count = ? WHERE id = ?",
                               (now_iso(), len(jobs), board["id"]))

    def read_all(self) -> None:
        # These boards never give the text. Best first, so the requests go to the likeliest matches.
        for uid in sorted(self.kept, key=lambda uid: -self.kept[uid]):
            self.fetch_text(self.known[uid])

    def finish(self) -> None:
        if self.extra["failed"]:
            self.scan.say(f"vc: {len(self.extra['failed'])} board(s) failed: " + "; ".join(self.extra["failed"][:3]))
        if not self.boards or not config.get_bool("SEEK_AUTO_WATCH", True):
            return
        self.second_look()
        pipeline.rescore(self.scan.conn, self.scan.profile)      # so the boards chosen are those of the best companies
        watched = self.extra["watched"] = pipeline.auto_watch(self.scan.conn, self.scan.profile)
        if watched:
            self.scan.say(f"vc: now watching {len(watched)} more company board(s): " + ", ".join(watched[:8])
                          + (" ..." if len(watched) > 8 else ""))


class CompanyBoards(Source):
    """The watched company boards, and once the venture boards are done, the ones those added."""

    name = "boards"
    texts = 25           # for each board

    def __init__(self, scan: "Scan"):
        super().__init__(scan)
        self.extra = {"closed": 0, "failed": []}
        self.asked: Set[int] = set()
        self.batch = self._unread()

    def _unread(self) -> List[Dict[str, Any]]:
        # Longest unread first, so a scan that gets stopped leaves different boards for the next one.
        rows = [row for row in db.rows(self.scan.conn, "SELECT * FROM boards WHERE enabled = 1 "
                                       "ORDER BY last_scan IS NOT NULL, last_scan, company_name") if row["id"] not in self.asked]
        self.asked.update(row["id"] for row in rows)
        return rows

    def read(self) -> Iterator[Part]:
        batch, before = self.batch, len(self.asked) - len(self.batch)

        def one(board: Dict[str, Any]) -> Tuple[List[Job], Optional[str]]:
            try:
                return ats.list_jobs(board["ats"], board["token"], board["company_name"]), None
            except ats.BoardNotFound:
                return [], f"{board['company_name']} ({board['ats']}:{board['token']}) not found"
            except (http.NetError, ValueError, KeyError) as err:
                return [], f"{board['company_name']}: {err}"
        for done, (board, (jobs, error)) in enumerate(as_done(one, batch, BOARD_WORKERS), before + 1):
            yield done, before + len(batch), (board, jobs, error)

    def take(self, found: Any) -> None:
        board, jobs, error = found
        if error:
            self.extra["failed"].append(error)
            return
        if board.get("domain"):
            for job in jobs:
                job["company"].setdefault("domain", board["domain"])
                job["company"].setdefault("domain_source", "board")
        self.texts = CompanyBoards.texts
        self.store(jobs)
        conn = self.scan.conn
        self.extra["closed"] += pipeline.mark_closed(conn, f"{board['ats']}:{board['token']}:", [job["uid"] for job in jobs])
        conn.execute("UPDATE boards SET last_scan = ?, last_count = ? WHERE id = ?", (now_iso(), len(jobs), board["id"]))

    def waiting(self) -> bool:
        return super().waiting() or "vc" in self.scan.active

    def more(self) -> bool:
        self.batch = self._unread()
        return bool(self.batch)

    def finish(self) -> None:
        failed = len(self.extra["failed"])
        self.scan.say(f"boards: {len(self.asked)} watched" + (f", {failed} failed" if failed else ""))


READERS = {kind.name: kind for kind in (Simplify, HackerNews, YCombinator, Ventures, CompanyBoards)}


class Scan:
    def __init__(self, conn: sqlite3.Connection, profile: Dict[str, Any], yc_limit: int, max_age_days: int,
                 say: Callable[[str], None], tell: Callable[..., None]):
        self.conn, self.profile, self.yc_limit, self.max_age_days = conn, profile, yc_limit, max_age_days
        self.say, self.tell = say, tell
        self.judge = pipeline.Judge(conn, profile)
        self.active: Dict[str, Source] = {}
        self.events: "queue.Queue[Tuple[Source, str, Any]]" = queue.Queue()
        self.stopped = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=TEXT_WORKERS)

    def start(self, source: Source) -> None:
        source.reading += 1
        threading.Thread(target=self._read, args=(source,), daemon=True).start()

    def _read(self, source: Source) -> None:
        try:
            for part in source.read():
                if self.stopped.is_set():
                    return
                self.events.put((source, "part", part))
            self.events.put((source, "read", None))
        except (http.NetError, ValueError) as err:
            self.events.put((source, "read", str(err)))
        except BaseException as err:        # a fault in seek: raised where the scan was called
            self.events.put((source, "broken", err))

    def fetch_text(self, source: Source, job: Job) -> None:
        copy = dict(job, contacts=list(job.get("contacts") or []), company=dict(job.get("company") or {}))

        def work() -> None:
            if self.stopped.is_set():
                return
            try:
                self.events.put((source, "text", pipeline._hydrate(copy)))
            except BaseException as err:
                self.events.put((source, "broken", err))
        self.pool.submit(work)

    def run(self, names: Iterable[str]) -> Dict[str, Dict[str, Any]]:
        results: Dict[str, Dict[str, Any]] = {}
        for name in names:
            if name in READERS:
                self.active[name] = READERS[name](self)
                results[name] = {}
            else:
                results[name] = {"error": f"unknown source '{name}'"}
        # Scoring looks every company up in this directory, so it is read while the first postings are.
        threading.Thread(target=company_mod.yc_lookup, args=("",), daemon=True).start()
        sources = list(self.active.values())
        try:
            for source in sources:
                self.start(source)
                self.tell(source.name)
            while self.active:
                self._handle(*self.events.get())
                over = True
                while over:      # one that ends may be what another was waiting for
                    over = next((source for source in self.active.values() if not source.waiting()), None)
                    if over:
                        self._over(over)
        finally:
            self.stopped.set()
            self.pool.shutdown(wait=False)
        for source in sources:
            source.second_look()
            results[source.name] = source.result()
        self.conn.commit()
        return results

    def _handle(self, source: Source, what: str, value: Any) -> None:
        if time.monotonic() - self.judge.looked > LOOK_AGAIN:
            self.judge.look_again()
        if what == "broken":
            raise value
        if what == "part":
            source.done, source.total, found = value
            source.take(found)
            self.tell(source.name, source.done, source.total)
        elif what == "text":
            source.take_text(value)
        elif what == "read":
            source.reading -= 1
            source.error = value
            source.read_all()
        self.conn.commit()      # at once, so an open page sees it and nothing else waits for the database

    def _over(self, source: Source) -> None:
        if isinstance(source, CompanyBoards) and source.more():
            self.start(source)
            return
        source.finish()
        self.conn.commit()
        del self.active[source.name]
        result = source.result()
        self.tell(source.name, source.done, source.total, over=True)
        self.say(f"{source.name}: failed ({source.error})" if source.error
                 else f"{source.name}: {result['seen']} read, {result['kept']} match, {result['new']} new")


def scan(conn: sqlite3.Connection, profile: Dict[str, Any], sources: Iterable[str] = ALL_SOURCES, yc_limit: int = 250,
         max_age_days: int = 45, log: Optional[Callable[[str], None]] = None,
         tell: Optional[Callable[..., None]] = None) -> Dict[str, Dict[str, Any]]:
    """Read every requested source, score against the profile, and store the matches. `tell(source, done, total,
    over)` hears how far each source has got."""
    reading = Scan(conn, profile, yc_limit, max_age_days, log or (lambda message: None), tell or (lambda *args, **state: None))
    results = reading.run(sources)
    if any("error" not in stats for stats in results.values()):
        # One pass over everything stored, so a posting's score does not depend on which source
        # saw it last (a company's investors and stage arrive from VC boards, after its postings).
        facts.gather_directory(conn)
        facts.record_boards(conn)
        pipeline.rescore(conn, profile)
    db.kv_set(conn, "last_scan", now_iso())
    conn.commit()
    http.tidy_cache()
    return results
