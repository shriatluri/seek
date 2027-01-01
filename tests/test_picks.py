import json
import unittest

from tests import support
from seek import db, picks, track, ui


class PickTests(unittest.TestCase):
    def setUp(self):
        self.conn = support.fresh_db()
        self.ids = []
        for n, name in enumerate(("Acme", "Bolt", "Cove")):
            cid = db.upsert_company(self.conn, name, domain=f"{name.lower()}.com")
            jid = db.upsert_job(self.conn, f"t:{n}", "manual", cid, title="Software Engineer, New Grad", location="San Francisco")["id"]
            self.conn.execute("UPDATE jobs SET score = ? WHERE id = ?", (90 - 10 * n, jid))
            self.ids.append(jid)
        self.conn.commit()

    def pick(self, job, **fields):
        return dict({"job": job, "why": "The founders built this once before", "doubt": "No revenue is public yet"}, **fields)

    def save(self, *jobs, at=None):
        clean, problems = picks.validate(self.conn, {"picks": [self.pick(j) for j in jobs]})
        self.assertEqual(problems, [])
        stamp = picks.save(self.conn, clean)
        if at:
            self.conn.execute("UPDATE picks SET made_at = ? WHERE made_at = ?", (at, stamp))

    def test_a_pick_is_an_order_and_a_reason_never_a_score(self):
        acme = self.ids[0]
        for wrong in (self.pick(acme, score=99), self.pick(acme, why=""), self.pick(acme, doubt="none"), self.pick(9999), self.pick("1")):
            self.assertTrue(picks.validate(self.conn, {"picks": [wrong]})[1], wrong)
        self.assertTrue(picks.validate(self.conn, {"picks": [self.pick(acme), self.pick(acme)]})[1])
        self.assertTrue(picks.validate(self.conn, {"picks": []})[1])
        track.set_status(self.conn, db.get_job(self.conn, acme), "skipped")
        self.assertIn("already skipped", picks.validate(self.conn, {"picks": [self.pick(acme)]})[1][0])

    def test_picks_change_no_score_and_no_status(self):
        def jobs():
            return db.rows(self.conn, "SELECT id, score, status, reasons FROM jobs ORDER BY id")
        before = jobs()
        self.save(self.ids[2], self.ids[0])
        self.assertEqual(jobs(), before)
        found = picks.current(self.conn)["picks"]
        self.assertEqual([(p["job_id"], p["score_place"]) for p in found], [(self.ids[2], 3), (self.ids[0], 1)])

    def test_a_new_list_shows_what_moved_and_drops_what_was_decided(self):
        self.save(self.ids[0], self.ids[1], at="2026-12-30T08:00:00Z")
        self.save(self.ids[1], self.ids[2])
        found = picks.current(self.conn)["picks"]
        self.assertEqual([(p["was"], p["fresh"]) for p in found], [(2, False), (None, True)])
        track.set_status(self.conn, db.get_job(self.conn, self.ids[1]), "shortlisted")
        self.assertEqual([p["job_id"] for p in picks.current(self.conn)["picks"]], [self.ids[2]])

    def test_review_compares_judgment_with_the_score(self):
        self.save(self.ids[2], at="2026-12-30T08:00:00Z")      # the score alone would have said Acme
        track.set_status(self.conn, db.get_job(self.conn, self.ids[2]), "applied")
        track.set_status(self.conn, db.get_job(self.conn, self.ids[0]), "skipped", "too much sales work")
        found = picks.review(self.conn)
        self.assertEqual(found["tally"]["agent"], {"kept": 1, "skipped": 0, "undecided": 0})
        self.assertEqual(found["tally"]["score"], {"kept": 0, "skipped": 1, "undecided": 0})
        self.assertIn("too much sales work", "\n".join(picks.review_lines(found)))

    def test_a_decision_made_before_the_pick_is_not_credited_to_it(self):
        other = db.upsert_job(self.conn, "t:old", "manual", db.get_job(self.conn, self.ids[0])["company_id"], title="Backend Engineer")["id"]
        self.conn.execute("UPDATE jobs SET status = 'shortlisted', status_at = '2026-01-01T00:00:00Z' WHERE id = ?", (other,))
        self.save(self.ids[0])
        self.assertEqual(picks.review(self.conn)["tally"]["agent"], {"kept": 0, "skipped": 0, "undecided": 1})

    def test_the_page_gets_picks_even_below_the_floor(self):
        self.conn.execute("UPDATE jobs SET score = 20 WHERE id = ?", (self.ids[2],))
        self.save(self.ids[2])
        state = ui.state(self.conn, support.PROFILE, support.PROFILE)
        self.assertNotIn(self.ids[2], [j["id"] for j in state["matches"]])
        pick = state["picks"]["picks"][0]
        self.assertEqual(pick["job"]["company"], "Cove")
        self.assertIn(pick["company_id"], state["companies"])
        json.dumps(state)


if __name__ == "__main__":
    unittest.main()
