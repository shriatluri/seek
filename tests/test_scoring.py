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
        score, reasons = self.score(title="Software Engineer, New Grad (2027)", investors=["Sequoia Capital"],
                                    team_size=8, description="We build agents for inference.")
        self.assertGreaterEqual(score, 70)     # one great investor, and nothing else known about the company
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
        self.assertGreater(self.score(title="Software Engineer Intern", investors=["Accel"])[0], 55)

    def test_years_of_experience_move_the_score(self):
        fresh = self.score(description="1+ years of experience building APIs")[0]
        mid = self.score(description="Requires 3+ years of professional experience")[0]
        old = self.score(description="8+ years of industry experience")[0]
        self.assertGreater(fresh, mid)
        self.assertGreater(mid, old)

    def test_one_or_two_years_is_fine_and_three_is_not(self):
        silent = self.score(description="We build APIs.")[0]
        none, reasons = self.score(description="0+ years of experience building APIs")
        self.assertIn("level: no experience required", reasons)
        one = self.score(description="1+ years of experience building APIs")[0]
        two, reasons = self.score(description="2+ years of experience building APIs")
        self.assertIn("level: asks 2+ years", reasons)
        three = self.score(description="3+ years of experience building APIs")[0]
        self.assertGreater(none, one)
        self.assertGreater(one, two)
        self.assertEqual(two, silent)
        self.assertEqual(two - three, 34)

    def test_level_hint_is_read_without_context_words(self):
        self.assertGreater(self.score(level_hint="Any (new grads ok)")[0], self.score(level_hint="6+ years")[0])
        self.assertEqual(profile.min_years_required("3+ years", need_context=False), 3)
        self.assertIsNone(profile.min_years_required("Founded 10 years ago, we ship fast."))

    def test_country_codes_are_read_and_states_are_not_mistaken_for_them(self):
        for place in ("Remote - MX", "Remote, EU", "Remote (MX; CO)", "KR", "IN / Remote (IN)", "TW / VN / Remote (TW; VN)",
                      "Lisbon, PT", "Remote · Latin America only"):
            self.assertTrue(profile._is_abroad(place), place)
        for place in ("Remote", "Remote, CO", "Indianapolis, IN / Remote", "Wilmington, DE", "Remote - CA; Remote - TX", "North America",
                      "San Francisco, CA, US / Remote (US; CA; MX)", "Los Angeles, CA (MUST BE BASED IN LA)", "Remote-NO travel"):
            self.assertFalse(profile._is_abroad(place), place)
        self.assertLess(self.score(location="Remote - MX")[0], self.score(location="Remote - US")[0])

    def test_location_outside_the_us_is_penalized(self):
        home = self.score(location="Remote (US)")[0]
        abroad = self.score(location="REMOTE (India)")[0]
        self.assertGreater(home, abroad + 20)

    def test_old_postings_lose_points(self):
        from datetime import datetime, timedelta, timezone

        def posted(days):
            return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        fresh = self.score(posted_at=posted(2))[0]
        quarter, _ = self.score(posted_at=posted(120), last_seen=posted(40))
        stale, reasons = self.score(posted_at=posted(700), last_seen=posted(40))
        self.assertEqual(fresh - quarter, 10)
        self.assertEqual(fresh - stale, 25)
        self.assertIn("posted over a year ago and no longer listed", reasons)
        closed, _ = self.score(posted_at=posted(700), last_seen=posted(1), active=0)
        self.assertEqual(closed, stale)

    def test_an_old_posting_that_is_still_listed_keeps_its_points(self):
        from datetime import datetime, timedelta, timezone

        def posted(days):
            return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        undated = self.score()[0]
        evergreen, reasons = self.score(posted_at=posted(200), last_seen=posted(1), active=1)
        self.assertEqual(undated - evergreen, 2)          # it only misses the small credit for being new
        self.assertIn("open for 6 months and still listed", reasons)
        just_scanned, _ = self.score(posted_at=posted(200))     # straight from a source, not stored yet
        self.assertEqual(just_scanned, evergreen)

    def test_many_open_roles_for_the_team_size_counts_as_growth(self):
        quiet = self.score(team_size=80, open_roles=3)[0]
        fast, reasons = self.score(team_size=80, open_roles=40)
        self.assertGreater(fast, quiet)
        self.assertIn("hiring fast: 40 open roles for a team of 80", reasons)
        _, reasons = self.score(open_roles=16)
        self.assertIn("hiring: 16 open roles", reasons)

    def test_a_company_the_person_named_ranks_higher(self):
        plain = self.score(company="Bolt Labs")[0]
        self.profile["targets"]["companies"] = ["bolt labs"]
        named, reasons = self.score(company="Bolt Labs, Inc.")
        self.assertEqual(named - plain, 10)
        self.assertIn("a company you named", reasons)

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
