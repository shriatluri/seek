import json
import unittest

from tests import support
from seek import db, facts, pipeline, quality

NOW = "2027-01-01"


def fact(metric, value=None, label=None, date="2026-12-01", kind="reported", led=0):
    return {"metric": metric, "value": value, "label": label, "led": led, "kind": kind, "fact_date": date,
            "url": "https://news.example/a", "text": f"{metric} {value or label}"}


def assess(found=(), history=(), **company):
    return quality.assess(company, found, history, support.PROFILE["targets"], NOW)


def part(view, key):
    return next(p["score"] for p in view["parts"] if p["key"] == key)


class QualityTests(unittest.TestCase):
    def test_shape_is_the_one_the_page_reads(self):
        view = assess([fact("revenue", 5e6)], investors=["Accel"])
        self.assertEqual(set(view), {"score", "coverage", "verdict", "assessed_on", "parts"})
        self.assertEqual([p["key"] for p in view["parts"]], ["investors", "talent", "pmf", "numbers", "momentum", "upside"])
        self.assertEqual(sum(p["weight"] for p in view["parts"]), 100)
        for item in (e for p in view["parts"] for e in p["evidence"]):
            self.assertEqual(set(item), {"text", "url", "date", "kind"})
        json.dumps(view)

    def test_unknown_is_not_zero(self):
        empty = assess()
        self.assertIsNone(empty["score"])
        self.assertEqual(empty["coverage"], 0)
        view = assess(investors=["Accel"])
        self.assertIsNone(part(view, "talent"))
        self.assertGreater(view["score"], quality.PRIOR)

    def test_known_and_good_beats_one_famous_name(self):
        famous = assess(investors=["Sequoia Capital"])
        proven = assess([fact("revenue", 1e7), fact("revenue_growth", 5), fact("founder", label="exit"), fact("customers", 200)],
                        investors=["Spark Capital"])
        self.assertGreater(proven["score"], famous["score"])
        self.assertGreater(proven["coverage"], famous["coverage"])

    def test_late_or_finished_companies_are_capped(self):
        early = assess([fact("valuation", 1e8), fact("stage", label="series a")], investors=["Benchmark"])
        late = assess([fact("valuation", 1.5e10), fact("total_raised", 1e9)], investors=["Benchmark"])
        self.assertGreater(early["score"], late["score"] + 10)
        # An old price does not make a company early again.
        old = assess([fact("valuation", 1.5e10, date="2021-11-01"), fact("total_raised", 1e9, date="2021-11-01")],
                     investors=["Benchmark"])
        self.assertLess(old["score"], early["score"] - 10)
        self.assertLessEqual(assess([fact("exit", label="acquired")], investors=["Benchmark"])["score"], 10)
        self.assertLessEqual(assess(investors=["Benchmark"], team_size=20000)["score"], 18)

    def test_a_founder_leaving_outweighs_the_investors(self):
        known = [fact("team_size", 35)]
        before = assess(known, investors=["Benchmark"])
        after = assess(known + [fact("setback", label="founder_left")], investors=["Benchmark"])
        self.assertLess(after["score"], before["score"] - 10)
        self.assertLess(after["score"], 45)

    def test_stale_numbers_and_the_companys_own_word_count_for_less(self):
        fresh = assess([fact("revenue", 3e7)])["coverage"]
        self.assertGreater(fresh, assess([fact("revenue", 3e7, date="2024-01-01")])["coverage"])
        self.assertGreater(fresh, assess([fact("revenue", 3e7, kind="claimed")])["coverage"])

    def test_growth_is_measured_within_one_source(self):
        def seen(source, day, value):
            return {"metric": "team_size", "source": source, "seen_on": day, "value": value}
        grew = quality.trends([seen("yc", "2026-06-01", 10), seen("yc", "2026-12-01", 20)])
        self.assertEqual(len(grew), 1)
        self.assertGreater(grew[0]["change"], 2)
        self.assertEqual(quality.trends([seen("yc", "2026-06-01", 10), seen("vc_boards", "2026-12-01", 40)]), [])

    def test_a_tier_the_person_changed_is_used(self):
        targets = dict(support.PROFILE["targets"], investor_tiers={"Y Combinator": "F"})
        mine = quality.assess({"yc_batch": "W26"}, targets=targets, now=NOW)
        self.assertIsNone(part(mine, "investors"))      # an F investor says nothing
        self.assertGreater(assess(yc_batch="W26")["score"], mine["score"] or 0)


class FactTests(unittest.TestCase):
    def check(self, **fields):
        item = {"metric": "revenue", "value": 1e7, "text": "Revenue passed $10 million a year", "kind": "reported",
                "url": "https://news.example/a", "date": "2026-12-01"}
        item.update(fields)
        return facts.validate({"facts": [item]}, {"domain": "acme.com"})[1]

    def test_only_sourced_statements_are_accepted(self):
        self.assertEqual(self.check(), [])
        self.assertEqual(self.check(metric="revenue_growth", value=10, text="Revenue grew more than 10x in a year"), [])
        for wrong in ({"value": 1e8}, {"url": ""}, {"date": None}, {"date": "2999-01-01"}, {"score": 90},
                      {"url": "https://acme.com/blog"}, {"url": "https://www.linkedin.com/x"}, {"metric": "vibes"},
                      {"text": "Revenue passed $10 million, says jane@acme.com"}):
            self.assertTrue(self.check(**wrong), wrong)

    def test_postings_give_facts_about_their_own_company_only(self):
        text = "Acme raised a $12M Series A led by Accel. We are a team of 14 people. " + "We build tools. " * 20
        found = {(f["metric"], f["value"] or f["label"]) for f in facts.from_text("Acme", text)}
        self.assertIn(("round", 12e6), found)
        self.assertIn(("investor", "Accel"), found)
        self.assertEqual(facts.from_text("Zebra Labs", text), [])

    def test_storing_facts_moves_the_score_and_survives_a_rescore(self):
        conn = support.fresh_db()
        ids = support.seed(conn)
        pipeline.rescore(conn, support.PROFILE)
        before = db.get_job(conn, ids["strong"])
        clean, problems = facts.validate({"facts": [
            {"metric": "founder", "value": "exit", "text": "The founder sold an earlier company to Google", "kind": "reported",
             "url": "https://news.example/a"},
            {"metric": "revenue", "value": 1e7, "text": "Revenue passed $10 million a year", "kind": "reported",
             "url": "https://news.example/a", "date": "2026-12-01"}]}, {"domain": "acme.com"})
        self.assertEqual(problems, [])
        facts.add_researched(conn, before["company_id"], clean)
        facts.add_researched(conn, before["company_id"], clean)      # the same page again replaces, never doubles
        pipeline.rescore(conn, support.PROFILE)
        after = db.get_job(conn, ids["strong"])
        self.assertGreater(after["score"], before["score"])
        self.assertEqual(after["status"], before["status"])
        self.assertEqual(len(facts.for_company(conn, before["company_id"])), 2)
        self.assertEqual(pipeline.rescore(conn, support.PROFILE), 0)

    def test_research_asks_about_promising_unknowns_and_drops_them_once_studied(self):
        conn = support.fresh_db()
        ids = support.seed(conn)
        conn.execute("UPDATE jobs SET title = 'Software Engineer, New Grad', location = 'San Francisco' WHERE id = ?", (ids["strong"],))
        db.add_investors(conn, db.get_job(conn, ids["strong"])["company_id"], ["Accel"])
        pipeline.rescore(conn, support.PROFILE)
        self.assertEqual([r["company"] for r in quality.to_research(conn, support.PROFILE)], ["Acme"])
        facts.add_researched(conn, db.get_job(conn, ids["strong"])["company_id"],
                             [dict(fact("founder", label="exit"), url="https://news.example/a")])
        self.assertEqual(quality.to_research(conn, support.PROFILE), [])


if __name__ == "__main__":
    unittest.main()
