"""Reading the sources at once: what is stored when, and what happens when one of them fails."""
import json
import threading
import unittest
from contextlib import ExitStack
from unittest import mock

from tests import support
from seek import db, http, scan
from seek.sources import make_job


def job(uid, title="Software Engineer, New Grad", company="Acme", source="yc", text="Python and Go. New grads welcome.", **hints):
    extra = hints.pop("extra", {})
    return make_job(uid, source, company, title, url=f"https://x.example/{uid}", location="San Francisco, CA",
                    company=hints, description=text, extra=extra)


class ScanCase(unittest.TestCase):
    """Every source is replaced by what a test gives it; one it does not mention has nothing."""

    def setUp(self):
        self.conn = support.fresh_db()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.texts = {}
        self.put(scan.simplify, "scan", lambda kind, days: [])
        self.put(scan.hn, "latest_thread", lambda: None)
        self.put(scan.yc, "read", lambda profile, limit: iter(()))
        self.put(scan.pipeline, "_hydrate", lambda found: dict(found, description=self.texts.get(found["uid"], "")))

    def put(self, where, name, fake):
        self.stack.enter_context(mock.patch.object(where, name, fake))

    def run_scan(self, *names, **options):
        return scan.scan(self.conn, support.PROFILE, names or scan.ALL_SOURCES, **options)

    def stored(self):
        return {row["uid"]: row for row in db.rows(self.conn, db.JOB_SELECT)}


class AtOnce(ScanCase):
    def test_a_slow_source_does_not_hold_back_a_quick_one(self):
        shown = threading.Event()

        def slow(profile, limit):
            self.assertTrue(shown.wait(5), "the quick source was not stored while the slow one was still reading")
            yield 1, 1, [job("yc:1")]
        self.put(scan.yc, "read", slow)
        self.put(scan.simplify, "scan", lambda kind, days: [job("s:1", source="simplify", company="Quick")])

        def tell(name, done=0, total=0, over=False):
            if name == "simplify" and over:
                self.assertEqual(list(self.stored()), ["s:1"])
                shown.set()
        results = self.run_scan("yc", "simplify", tell=tell)
        self.assertEqual((results["yc"]["new"], results["simplify"]["new"]), (1, 1))

    def test_every_source_is_reported_from_start_to_end(self):
        self.put(scan.yc, "read", lambda profile, limit: iter([(1, 2, [job("yc:1")]), (2, 2, [job("yc:2")])]))
        heard = []
        self.run_scan("yc", tell=lambda *args, **state: heard.append((args, state)))
        self.assertEqual(heard, [(("yc",), {}), (("yc", 1, 2), {}), (("yc", 2, 2), {}), (("yc", 2, 2), {"over": True})])

    def test_one_source_failing_leaves_the_others_and_what_it_had_found(self):
        def fails(profile, limit):
            yield 1, 2, [job("yc:1")]
            raise http.NetError("down")
        self.put(scan.yc, "read", fails)
        self.put(scan.simplify, "scan", lambda kind, days: [job("s:1", source="simplify")])
        results = self.run_scan("yc", "simplify", "nonsense")
        self.assertEqual((results["yc"]["error"], results["yc"]["new"]), ("down", 1))
        self.assertNotIn("error", results["simplify"])
        self.assertIn("unknown source", results["nonsense"]["error"])
        self.assertEqual(sorted(self.stored()), ["s:1", "yc:1"])

    def test_a_fault_in_seek_is_not_swallowed(self):
        def broken(profile, limit):
            raise AttributeError("a mistake")
            yield
        self.put(scan.yc, "read", broken)
        with self.assertRaises(AttributeError):
            self.run_scan("yc")
        self.assertIsNone(db.kv_get(self.conn, "last_scan"))

    def test_only_a_full_reading_closes_what_is_gone(self):
        self.put(scan.yc, "read", lambda profile, limit: iter([(1, 1, [job("yc:1"), job("yc:2")])]))
        self.run_scan("yc")

        def half(profile, limit):
            yield 1, 2, [job("yc:1")]
            raise http.NetError("down")
        self.put(scan.yc, "read", half)
        self.run_scan("yc")
        self.assertEqual(self.stored()["yc:2"]["active"], 1)
        self.put(scan.yc, "read", lambda profile, limit: iter([(1, 1, [job("yc:1")])]))
        self.assertEqual(self.run_scan("yc")["yc"]["closed"], 1)
        self.assertEqual(self.stored()["yc:2"]["active"], 0)


class Texts(ScanCase):
    def test_a_match_is_stored_before_its_text_and_scored_again_with_it(self):
        gate, scores = threading.Event(), []
        self.put(scan.yc, "read", lambda profile, limit: iter([(1, 1, [job("yc:1", title="Software Engineer", text="", investors=["Sequoia Capital"], stage="seed")])]))

        def late(found):
            self.assertTrue(gate.wait(5), "the posting was not stored before its text was asked for")
            return dict(found, description="Needs 8+ years of experience.")
        self.put(scan.pipeline, "_hydrate", late)

        def tell(name, done=0, total=0, over=False):
            if done and not over:
                gate.set()
            if self.stored():
                scores.append(self.stored()["yc:1"]["score"])
        self.run_scan("yc", tell=tell)
        self.assertEqual(self.stored()["yc:1"]["description"], "Needs 8+ years of experience.")
        self.assertLess(self.stored()["yc:1"]["score"], scores[0])

    def test_a_text_already_stored_is_not_asked_for_again(self):
        asked = []
        self.put(scan.pipeline, "_hydrate", lambda found: asked.append(found["uid"]) or dict(found, description="Go."))
        self.put(scan.yc, "read", lambda profile, limit: iter([(1, 1, [job("yc:1", text="")])]))
        self.run_scan("yc")
        self.run_scan("yc")
        self.assertEqual(asked, ["yc:1"])
        self.assertEqual(self.stored()["yc:1"]["description"], "Go.")

    def test_there_is_a_limit_and_it_goes_to_the_best_venture_matches(self):
        self.conn.execute("INSERT INTO vc_boards (platform, host, board_id, name) VALUES ('getro', 'a.example', '1', 'Accel')")
        ats = {"ats": "ashby", "token": "acme", "id": "1"}
        found = [job("ashby:acme:1", title="Engineering Coordinator", source="vc", text="", extra=dict(ats)),
                 job("ashby:acme:2", source="vc", text="", extra=dict(ats))]
        self.put(scan.vc, "read", lambda boards, profile: iter([(boards[0], found, None)]))
        self.put(scan.Ventures, "texts", 1)
        asked = []
        self.put(scan.pipeline, "_hydrate", lambda one: asked.append(one["uid"]) or one)
        self.run_scan("vc")
        self.assertEqual(asked, ["ashby:acme:2"])


class Boards(ScanCase):
    def setUp(self):
        super().setUp()
        self.conn.execute("INSERT INTO vc_boards (platform, host, board_id, name) VALUES ('getro', 'a.example', '1', 'Accel')")
        self.conn.execute("INSERT INTO vc_boards (platform, host, board_id, name) VALUES ('getro', 'b.example', '2', 'Benchmark')")
        self.conn.execute("INSERT INTO boards (ats, token, company_name) VALUES ('ashby', 'early', 'Early')")
        self.conn.commit()

    def shared(self, firm):
        return job("ashby:bolt:1", source="vc", company="Bolt", investors=[firm],
                   extra={"ats": "ashby", "token": "bolt", "id": "1", "vc_boards": [firm]})

    def test_a_board_found_through_a_venture_firm_is_read_in_the_same_scan(self):
        self.put(scan.vc, "read", lambda boards, profile: ((b, [self.shared(b["name"])], None) for b in boards))
        listed = []
        self.put(scan.ats, "list_jobs", lambda ats, token, name=None: listed.append(token) or [])
        heard = []
        results = self.run_scan("vc", "boards", tell=lambda *args, **state: heard.append((args, state)))
        self.assertEqual(listed, ["early", "bolt"])
        self.assertEqual(results["vc"]["watched"], ["Bolt"])
        self.assertEqual(json.loads(self.stored()["ashby:bolt:1"]["investors"]), ["Accel", "Benchmark"])
        self.assertEqual(results["vc"]["new"], 1)
        self.assertEqual(heard[-1], (("boards", 2, 2), {"over": True}))

    def test_a_posting_read_before_its_backers_were_known_gets_a_second_look(self):
        """The same company, its own board read first and the venture board that vouches for it last."""
        first = threading.Event()
        plain = dict(title="Software Engineer", source="ashby", company="Early", text="Wants 1+ years of experience with Rust.")
        with mock.patch.object(scan.pipeline, "STORE_MIN", 52):      # between what this posting scores without backers and with them
            def boards(ats, token, name=None):
                return [job("ashby:early:1", **plain)]

            def ventures(boards, profile):
                self.assertTrue(first.wait(5))
                yield boards[0], [job("ashby:early:2", source="vc", company="Early", investors=["Sequoia Capital", "Accel"], stage="seed")], None
            self.put(scan.ats, "list_jobs", boards)
            self.put(scan.vc, "read", ventures)

            def tell(name, done=0, total=0, over=False):
                if name == "boards" and done:
                    if not first.is_set():
                        self.assertEqual(self.stored(), {})
                    first.set()
            results = self.run_scan("vc", "boards", tell=tell)
        self.assertEqual(sorted(self.stored()), ["ashby:early:1", "ashby:early:2"])
        self.assertEqual(results["boards"]["new"], 1)

    def test_a_board_that_fails_is_named_and_not_stamped(self):
        self.put(scan.vc, "read", lambda boards, profile: iter([(boards[0], [], "Accel (a.example): down")]))

        def gone(ats, token, name=None):
            raise scan.ats.BoardNotFound(token)
        self.put(scan.ats, "list_jobs", gone)
        results = self.run_scan("vc", "boards")
        self.assertEqual(results["vc"]["failed"], ["Accel (a.example): down"])
        self.assertEqual(results["boards"]["failed"], ["Early (ashby:early) not found"])
        self.assertIsNone(db.one(self.conn, "SELECT last_scan FROM boards")["last_scan"])


if __name__ == "__main__":
    unittest.main()
