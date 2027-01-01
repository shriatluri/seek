"""The page running in the background, and a scan's progress showing on it."""
import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests import support
from seek import cli, db, live, ui


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = mock.patch.dict(os.environ, {"SEEK_DATA": folder.name, "SEEK_PROFILE": folder.name + "/profile.json",
                                           "SEEK_NO_BROWSER": "1"})
        env.start()
        self.addCleanup(env.stop)


class Background(Folder):
    def test_it_starts_once_is_found_again_and_stops(self):
        self.assertIsNone(live.running())
        self.addCleanup(live.stop)
        first = live.open_page()
        self.assertEqual(first, {"url": first["url"], "opened": False, "already_open": False})
        pid = live.running()["pid"]
        self.assertEqual(live.open_page()["url"], first["url"])
        self.assertEqual(live.running()["pid"], pid)
        with mock.patch.object(live, "code_stamp", lambda: -1):      # after an update
            live.start()
        self.assertNotEqual(live.running()["pid"], pid)
        self.assertEqual(live.running()["url"], first["url"])       # the address a tab is open at stays good
        self.assertTrue(live.stop())
        self.assertFalse(live.stop())

    def test_one_that_never_answers_is_stopped_and_no_second_one_started(self):
        slow = os.path.join(os.environ["SEEK_DATA"], "slow")
        with open(slow, "w", encoding="utf-8") as out:
            out.write("#!/bin/sh\nexec sleep 60\n")
        os.chmod(slow, 0o755)
        children = []
        popen = subprocess.Popen

        def spy(*args, **kwargs):
            children.append(popen(*args, **kwargs))
            return children[-1]
        with mock.patch.object(live, "COMMAND", slow), mock.patch.object(live, "START_WAIT", 0.2), \
                mock.patch.object(live.subprocess, "Popen", spy), self.assertRaises(OSError):
            live.start()
        self.assertEqual([child.returncode for child in children], [-signal.SIGTERM])

    def test_an_agent_does_not_open_a_second_tab(self):
        found = {"url": "http://127.0.0.1:1/", "seen": 4.0}
        with mock.patch.object(live, "start", lambda: found), mock.patch.object(live, "has_browser", lambda: True), \
                mock.patch.object(live.webbrowser, "open", return_value=True) as opened:
            self.assertFalse(live.open_page(always=False)["opened"])
            self.assertTrue(live.open_page(always=True)["opened"])
            found["seen"] = None
            self.assertTrue(live.open_page(always=False)["opened"])
        self.assertEqual(opened.call_count, 2)

    def test_a_stale_record_is_not_a_server(self):
        for record in ({"pid": os.getpid(), "port": 1}, {"pid": 999999999, "port": 8765}, {"port": "x"}, {}):
            live._write(live._server_path(), record)
            self.assertIsNone(live.running())
            self.assertFalse(live.stop())


class Progress(Folder):
    def test_a_scan_says_where_it_is_and_clears_up(self):
        progress = live.ScanProgress(["simplify", "yc"])
        self.assertEqual((live.scanning()["sources"], live.scanning()["at"]), (["simplify", "yc"], {}))
        progress.update("yc", 3, 9)
        progress.update("simplify", 1, 1, over=True)
        self.assertEqual(live.scanning()["at"], {"yc": [3, 9], "simplify": [1, 1]})
        self.assertEqual(live.scanning()["done"], ["simplify"])
        progress.finish()
        self.assertIsNone(live.scanning())

    def test_a_scan_that_was_killed_is_not_running(self):
        done = subprocess.Popen([sys.executable, "-c", ""])
        done.wait()
        live._write(live._scan_path(), {"pid": done.pid, "at": {"yc": [1, 2]}})
        self.assertIsNone(live.scanning())

    def test_the_command_reports_through_it_even_when_the_scan_fails(self):
        during = []

        def scan(conn, prof, sources, tell=None, **options):
            during.append(live.scanning()["sources"])
            tell("yc", 3, 9, over=True)
            during.append(live.scanning()["at"])
            raise KeyboardInterrupt
        with mock.patch("seek.scan.scan", scan), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["scan", "--sources", "hn,yc", "--json"]), 130)
        self.assertEqual(during, [["hn", "yc"], {"yc": [3, 9]}])
        self.assertIsNone(live.scanning())


    def test_a_scan_that_comes_first_still_has_boards_to_read(self):
        counts = []

        def scan(conn, prof, sources, **options):
            counts.extend(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in ("boards", "vc_boards"))
            return {}
        with mock.patch("seek.scan.scan", scan), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["scan"]), 0)
        self.assertTrue(all(count > 50 for count in counts), counts)


    def test_it_counts_every_new_match_however_many(self):
        def scan(conn, prof, sources, **options):
            ids = [db.upsert_job(conn, f"t:{n}", "manual", db.upsert_company(conn, f"Company {n}"), title="Engineer", score=80)["id"]
                   for n in range(520)]
            return {"yc": {"seen": 520, "kept": 520, "new": 520, "new_ids": ids}}
        with mock.patch("seek.scan.scan", scan), contextlib.redirect_stdout(io.StringIO()) as out:
            cli.main(["scan", "--json"])
        self.assertEqual(json.loads(out.getvalue())["new_match_count"], 520)


class SetupState(Folder):
    def test_the_way_in_shows_until_a_first_scan_has_finished(self):
        conn = db.connect()
        state = ui.state(conn)
        self.assertEqual(len(state["setup"]["lacks"]), 4)
        before = ui.mark(conn)
        with open(os.environ["SEEK_PROFILE"], "w", encoding="utf-8") as out:
            json.dump(support.PROFILE, out)
        self.assertNotEqual(ui.mark(conn), before)
        self.assertEqual(ui.state(conn)["setup"]["lacks"], [])
        self.assertEqual(ui.mark(conn), ui.mark(conn))
        db.kv_set(conn, "last_scan", "2027-01-01T00:00:00Z")
        self.assertIsNone(ui.state(conn)["setup"])

    def test_the_dashboard_opens_with_the_first_few_companies_of_a_first_scan(self):
        conn = db.connect()

        def match(name):
            company = db.upsert_company(conn, name)
            job = db.upsert_job(conn, f"t:{name}:{db.one(conn, 'SELECT COUNT(*) AS n FROM jobs')['n']}", "manual", company, title="Engineer", score=80)
            return job["id"]
        for name in ("Acme", "Acme", "Acme", "Bolt"):
            match(name)
        with open(os.environ["SEEK_PROFILE"], "w", encoding="utf-8") as out:
            json.dump(support.PROFILE, out)
        self.assertIsNotNone(ui.state(conn)["setup"])       # two companies are not a choice yet
        match("Cobalt")
        state = ui.state(conn)
        self.assertIsNone(state["setup"])
        self.assertIsNone(state["last_scan"])
        os.unlink(os.environ["SEEK_PROFILE"])               # matches for nobody: who they are still comes first
        self.assertIsNotNone(ui.state(conn)["setup"])


if __name__ == "__main__":
    unittest.main()
