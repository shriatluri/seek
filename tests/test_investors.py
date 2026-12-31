import unittest

from tests import support  # noqa: F401  (sets up the environment first)
from seek import investors, profile, profile_doc


def base(**fields):
    job = {"title": "Software Engineer", "company": "Bolt Labs", "location": "San Francisco", "source": "vc"}
    job.update(fields)
    return job


class RatingTests(unittest.TestCase):
    def test_every_entry_in_the_file_has_a_known_tier(self):
        names = investors.known_names()
        self.assertIn("Sequoia Capital", names)
        self.assertGreater(len(names), 70)
        for row in investors.rate(names):
            self.assertIn(row["tier"], investors.TIERS)

    def test_stored_names_match_by_alias_and_spelling(self):
        rated = investors.rate(["sequoia", "a16z", "Nobody Ventures"])
        self.assertEqual([(r["name"], r["tier"]) for r in rated],
                         [("Sequoia Capital", "S"), ("Andreessen Horowitz", "A")])

    def test_investors_are_read_from_the_posting_next_to_funding_words(self):
        text = "We are backed by Kleiner Perkins and Founders Fund, with engineers from Snowflake."
        rated = investors.rate([], text)
        self.assertEqual([(r["name"], r["tier"], r["counted"]) for r in rated],
                         [("Founders Fund", "S", "S"), ("Kleiner Perkins", "A", "B")])

    def test_a_stated_lead_counts_in_full(self):
        rated = investors.rate(["Kleiner Perkins"], "Our Series A was led by Kleiner Perkins.")
        self.assertEqual((rated[0]["counted"], rated[0]["led"]), ("A", True))

    def test_ordinary_words_are_not_investors(self):
        self.assertEqual(investors.rate([], "You will benchmark the model and help customers thrive."), [])
        self.assertEqual(investors.rate([], "Our office is near Sequoia National Park. Benchmark results weekly."), [])
        self.assertEqual(investors.rate([], "We raised a seed round. The abstract syntax tree is ours."), [])
        self.assertEqual(investors.rate([], "We raised a Series A.\nThrive in ambiguity. Benchmark and tune models. "
                                            "First Round is a phone screen. Based in Menlo Park, with equity upfront."), [])
        self.assertEqual([r["name"] for r in investors.rate([], "Seed led by Benchmark, with Abstract and Menlo.")],
                         ["Benchmark", "Abstract", "Menlo Ventures"])
        named = investors.rate([], "Investors include Benchmark, Thrive and Abstract Ventures.")
        self.assertEqual([r["name"] for r in named], ["Benchmark", "Thrive Capital", "Abstract"])

    def test_a_second_strong_backer_adds_a_little(self):
        one = investors.points(investors.rate(["Sequoia Capital"]))
        two = investors.points(investors.rate(["Sequoia Capital", "Accel"]))
        weak = investors.points(investors.rate(["Sequoia Capital", "Techstars"]))
        self.assertEqual((one, two, weak), (30, 35, 30))
        self.assertEqual(investors.points([]), 0)

    def test_a_profile_can_overrule_the_ranking(self):
        rated = investors.rate(["Y Combinator", "New Fund"], overrides={"y combinator": "f", "New Fund": "S"})
        self.assertEqual([(r["name"], r["tier"]) for r in rated], [("New Fund", "S"), ("Y Combinator", "F")])
        self.assertEqual(investors.rate(["Y Combinator"])[0]["tier"], "A")


class ScoreTests(unittest.TestCase):
    def test_the_backer_decides_the_order(self):
        scores = [profile.score_job(base(investors=[name]), support.PROFILE)[0]
                  for name in ("Sequoia Capital", "Accel", "SV Angel", "Techstars", "Gaingels")]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(len(set(scores[:4])), 4)
        nobody, reasons = profile.score_job(base(), support.PROFILE)
        self.assertEqual(scores[-1], nobody)
        self.assertIn("investors: none known", reasons)

    def test_y_combinator_counts_as_the_profile_ranks_it(self):
        default, reasons = profile.score_job(base(yc_batch="Winter 2026"), support.PROFILE)
        self.assertIn("investors: Y Combinator (A)", reasons)
        mine = dict(support.PROFILE, targets=dict(support.PROFILE["targets"], investor_tiers={"Y Combinator": "F"}))
        lowered, reasons = profile.score_job(base(yc_batch="Winter 2026"), mine)
        self.assertEqual(default - lowered, 22)
        self.assertIn("investors: Y Combinator (F)", reasons)

    def test_the_posting_text_counts_too(self):
        plain = profile.score_job(base(description="We build APIs."), support.PROFILE)[0]
        backed, reasons = profile.score_job(
            base(description="We build APIs. Backed by Founders Fund and Sequoia."), support.PROFILE)
        self.assertEqual(backed - plain, 35)
        self.assertIn("investors: Founders Fund (S), Sequoia Capital (S)", reasons)

    def test_the_profile_rejects_a_tier_that_does_not_exist(self):
        bad = dict(support.PROFILE, targets=dict(support.PROFILE["targets"], investor_tiers={"Accel": "Z"}))
        self.assertTrue(any("investor_tiers" in p for p in profile_doc.validate(bad)))
        good = dict(support.PROFILE, targets=dict(support.PROFILE["targets"], investor_tiers={"Accel": "s"}))
        self.assertEqual(profile_doc.validate(good), [])


if __name__ == "__main__":
    unittest.main()
