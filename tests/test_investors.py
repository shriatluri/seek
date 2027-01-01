import json
import unittest

from tests import support  # noqa: F401  (sets up the environment first)
from seek import investors, profile, profile_doc


def base(**fields):
    job = {"title": "Software Engineer", "company": "Bolt Labs", "location": "San Francisco", "source": "vc"}
    job.update(fields)
    return job


class RatingTests(unittest.TestCase):
    def test_every_entry_in_the_file_has_a_known_tier(self):
        names = sorted(investors._table("{}").entries)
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


class AddedInvestorTests(unittest.TestCase):
    """The web-researched rows, many of them named after ordinary words or software."""

    def named(self, text):
        return [row["name"] for row in investors.rate([], text)]

    def test_every_spelling_belongs_to_one_row(self):
        with open(investors._FILE, encoding="utf-8") as handle:
            rows = json.load(handle)["investors"]
        owner = {}
        for row in rows:
            spellings = [row["name"]] + (row.get("aliases") or [])
            for spelling in spellings:
                self.assertEqual(owner.setdefault(investors._key(spelling), row["name"]), row["name"], spelling)
            self.assertLessEqual(set(row.get("needs_context") or []), set(spellings), row["name"])

    def test_a_researched_row_gives_a_reason_and_a_source(self):
        with open(investors._FILE, encoding="utf-8") as handle:
            rows = [row for row in json.load(handle)["investors"] if "source" in row or "why" in row]
        self.assertGreater(len(rows), 30)
        for row in rows:
            self.assertTrue(row["why"].endswith("."), row["name"])
            self.assertTrue(row["source"].startswith("https://"), row["name"])

    def test_true_mentions_count(self):
        cases = {
            "We are backed by Kindred Ventures and Neo.": ["Neo", "Kindred Ventures"],
            "Backed by leading investors (First Round Capital, Neo, Pear VC, Conviction).":
                ["Conviction", "First Round Capital", "Neo", "Pear VC"],
            "We raised $17.5M+ from Matrix and YC.": ["Y Combinator", "Matrix Partners"],
            "Raised $30M from Benchmark, Paul Graham, and Initialized": ["Benchmark", "Paul Graham",
                                                                         "Initialized Capital"],
            "Our investors include Spark Capital, IVP, ICONIQ Growth and Coatue.":
                ["Spark Capital", "Coatue", "ICONIQ", "IVP"],
            "We're backed by Accel, CRV and Homebrew.": ["Accel", "CRV", "Homebrew"],
            "Funded by Index Ventures, along with A Star and SV Angel.": ["Index Ventures", "SV Angel", "A-Star"],
            "Seed round with participation from Plug & Play and 500 Global.": ["500 Global", "Plug and Play"],
        }
        for text, expected in cases.items():
            self.assertEqual(self.named(text), expected, text)

    def test_the_same_words_used_ordinarily_do_not(self):
        # Each sits beside funding wording, which is what makes the matcher look at all.
        for text in (
            "We raised a Series A. Stack: Apache Spark, Kafka and Neo4j.",
            "We raised a Series A. You know Airflow, Spark, and dbt.",
            "We raised a seed round to build a neo-bank. You enjoy matrix multiplication.",
            "We raised a seed round because we hold a strong conviction. Conviction matters here.",
            "We raised a Series B. You have initialized, trained and shipped models.",
            "We raised a Series B. Degree in Physics, Chemistry, or Biology.",
            "We raised a Series B. You have used LangChain, Haystack, and AWS Amplify.",
            "We raised a Series B. Search algorithms such as Dijkstra, A*, and RRT. **Series A**",
            "Our investors love that Fortune 500 Global companies use our plug and play sensors.",
            "We raised a Series A. You own TCV and ARR reporting, SPC charts and gradient descent.",
            "We raised a Series A. In addition, you will bring theory, emergence and radical candor.",
        ):
            self.assertEqual(self.named(text), [], text)

    def test_growth_firms_count_in_full_only_as_the_lead(self):
        for name in ("IVP", "ICONIQ", "Coatue"):
            self.assertEqual(investors.rate([name])[0]["counted"], "C")
            self.assertEqual(investors.rate([], f"Our Series B was led by {name}.")[0]["counted"], "B")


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
        mine = dict(support.PROFILE, targets=dict(support.PROFILE["targets"], investor_tiers={"Y Combinator": "C"}))
        lowered, reasons = profile.score_job(base(yc_batch="Winter 2026"), mine)
        self.assertGreater(default, lowered)
        self.assertIn("investors: Y Combinator (C)", reasons)

    def test_the_posting_text_counts_too(self):
        plain = profile.score_job(base(description="We build APIs."), support.PROFILE)[0]
        backed, reasons = profile.score_job(
            base(description="We build APIs. Backed by Founders Fund and Sequoia."), support.PROFILE)
        self.assertGreater(backed, plain)
        self.assertIn("investors: Founders Fund (S), Sequoia Capital (S)", reasons)

    def test_the_profile_rejects_a_tier_that_does_not_exist(self):
        bad = dict(support.PROFILE, targets=dict(support.PROFILE["targets"], investor_tiers={"Accel": "Z"}))
        self.assertTrue(any("investor_tiers" in p for p in profile_doc.validate(bad)))
        good = dict(support.PROFILE, targets=dict(support.PROFILE["targets"], investor_tiers={"Accel": "s"}))
        self.assertEqual(profile_doc.validate(good), [])


class LeadTests(unittest.TestCase):
    """Only the investors named as leading count as leads; the ones who joined the round do not."""

    def led(self, text):
        return {row["name"] for row in investors.rate([], text) if row["led"]}

    def test_those_who_joined_are_not_leads(self):
        for text, expected in (
            ("Series B led by Menlo Ventures, alongside TCV, Tiger Global and Lightspeed.", {"Menlo Ventures"}),
            ("Seed led by Accel and backed by Y Combinator, Pioneer Fund and others.", {"Accel"}),
            ("Series A led by Ribbit Capital with participation from Khosla Ventures and NEA.", {"Ribbit Capital"}),
            ("led by Lightspeed, bringing our total to $82M from top investors including Accel.", {"Lightspeed"}),
        ):
            self.assertEqual(self.led(text), expected, text)

    def test_every_co_lead_counts_and_a_guarded_name_can_lead(self):
        self.assertEqual(self.led("Series A co-led by Sequoia and Benchmark."), {"Sequoia Capital", "Benchmark"})
        self.assertEqual(self.led("Our seed was led by Conviction."), {"Conviction"})

    def test_a_name_after_alongside_is_still_an_investor(self):
        names = {row["name"] for row in investors.rate([], "Series B led by Menlo Ventures, alongside Thrive and GV.")}
        self.assertEqual(names, {"Menlo Ventures", "Thrive Capital", "GV"})


if __name__ == "__main__":
    unittest.main()
