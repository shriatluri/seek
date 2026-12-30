import unittest

from tests import support  # noqa: F401  (sets up the environment first)
from seek import profile, util
from seek.report import collapse_duplicates


def job(**fields):
    base = {"title": "Software Engineer", "company": "Acme", "location": "San Francisco, CA", "source": "ashby"}
    base.update(fields)
    return base


class UtilTests(unittest.TestCase):
    def test_parse_date_shapes(self):
        self.assertEqual(util.parse_date(1798643957), "2026-12-30T15:19:17Z")
        self.assertEqual(util.parse_date("1786469891368"), "2026-08-11T17:38:11Z")
        self.assertEqual(util.parse_date("2026-12-19T06:47:34.720+00:00"), "2026-12-19T06:47:34Z")
        self.assertEqual(util.parse_date("2026-05-29"), "2026-05-29T00:00:00Z")
        self.assertIsNone(util.parse_date("soon"))
        self.assertIsNone(util.parse_date(None))

    def test_relative_dates_resolve_to_the_past(self):
        days = util.days_since(util.parse_date("about 3 days"))
        self.assertAlmostEqual(days, 3, delta=0.01)

    def test_names(self):
        self.assertEqual(util.split_name("Dr. Jane Q. Public, PhD"), ("Jane", "Public"))
        self.assertEqual(util.split_name("Sara P."), ("Sara", "P"))
        self.assertEqual(util.split_name("Ming"), ("Ming", ""))

    def test_company_identity(self):
        self.assertEqual(util.company_key("Ramp, Inc."), util.company_key("ramp"))
        self.assertEqual(util.company_key("Larkfield.ai"), "larkfieldai")

    def test_domains(self):
        self.assertEqual(util.domain_of("https://www.jobs.acme.co.uk/x"), "acme.co.uk")
        self.assertEqual(util.domain_of("www.larkfield.com/"), "larkfield.com")
        self.assertEqual(util.domain_of(""), "")

    def test_strip_html_keeps_paragraphs(self):
        text = util.strip_html("<p>One &amp; two</p><ul><li>a</li><li>b</li></ul><script>x()</script>")
        self.assertIn("One & two", text)
        self.assertNotIn("x()", text)
        self.assertIn("\n", text)


class ScoringTests(unittest.TestCase):
    def setUp(self):
        self.profile = profile.load()

    def score(self, **fields):
        return profile.score_job(job(**fields), self.profile)

    def test_new_grad_startup_role_scores_high(self):
        score, reasons = self.score(title="Software Engineer, New Grad (2027)", yc_batch="Winter 2026", team_size=8,
                                    description="We build agents for inference.")
        self.assertGreaterEqual(score, 85)
        self.assertIn("level: new grad or early career", reasons)

    def test_seniority_words_are_hard_exclusions(self):
        for title in ("Senior Software Engineer", "Staff Backend Engineer", "Engineering Manager"):
            self.assertEqual(self.score(title=title)[0], 0, title)

    def test_non_engineering_titles_are_dropped(self):
        self.assertEqual(self.score(title="Account Executive")[0], 0)
        self.assertEqual(self.score(title="Sales Engineer")[0], 0)

    def test_internships_are_dropped_unless_targeted(self):
        self.assertEqual(self.score(title="Software Engineer Intern")[0], 0)
        self.profile["targets"]["levels"] = ["new_grad", "intern"]
        self.assertGreater(self.score(title="Software Engineer Intern")[0], 55)

    def test_years_of_experience_move_the_score(self):
        fresh = self.score(description="1+ years of experience building APIs")[0]
        mid = self.score(description="Requires 3+ years of professional experience")[0]
        old = self.score(description="8+ years of industry experience")[0]
        self.assertGreater(fresh, mid)
        self.assertGreater(mid, old)

    def test_level_hint_is_read_without_context_words(self):
        self.assertGreater(self.score(level_hint="Any (new grads ok)")[0], self.score(level_hint="6+ years")[0])
        self.assertEqual(profile.min_years_required("3+ years", need_context=False), 3)
        self.assertIsNone(profile.min_years_required("Founded 10 years ago, we ship fast."))

    def test_location_outside_the_us_is_penalized(self):
        home = self.score(location="Remote (US)")[0]
        abroad = self.score(location="REMOTE (India)")[0]
        self.assertGreater(home, abroad + 20)

    def test_excluded_company(self):
        self.assertEqual(self.score(company="Blocked Co")[0], 0)

    def test_dedup_key_ignores_location_decoration(self):
        self.assertEqual(profile.dedup_key("Acme, Inc.", "Software Engineer (Remote)"),
                         profile.dedup_key("Acme", "Software Engineer"))

    def test_duplicates_collapse_to_the_best_source(self):
        rows = [
            {"id": 1, "source": "simplify", "score": 80, "dedup_key": "acme|software engineer"},
            {"id": 2, "source": "ashby", "score": 78, "dedup_key": "acme|software engineer"},
            {"id": 3, "source": "yc", "score": 60, "dedup_key": "beta|founding engineer"},
        ]
        kept = collapse_duplicates(rows)
        self.assertEqual([r["id"] for r in kept], [2, 3])
        self.assertEqual(kept[0]["other_sources"], ["simplify"])


if __name__ == "__main__":
    unittest.main()
