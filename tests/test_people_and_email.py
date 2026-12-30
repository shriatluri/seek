import unittest

from tests import support
from seek import apollo as apollo_api
from seek import db, hunter as hunter_api, outreach, pipeline, profile
from seek.emails import dns, patterns, smtp, waterfall
from seek.people import classify_title, finder, pick_targets, rank_for_job
from seek.sources import make_job


class PatternTests(unittest.TestCase):
    def test_candidates_for_a_small_team_start_with_first_name(self):
        emails = [e for e, _ in patterns.candidates("José", "O'Neil-Smith", "acme.com", team_size=8)]
        self.assertEqual(emails[:3], ["jose@acme.com", "jose.oneilsmith@acme.com", "joneilsmith@acme.com"])

    def test_known_pattern_goes_first(self):
        emails = patterns.candidates("Jane", "Doe", "acme.com", known_pattern="flast")
        self.assertEqual(emails[0], ("jdoe@acme.com", "flast"))

    def test_initial_only_last_name_limits_the_patterns(self):
        got = dict((p, e) for e, p in patterns.candidates("Casey", "S", "acme.com"))
        self.assertEqual(got, {"first": "casey@acme.com", "firstl": "caseys@acme.com"})

    def test_infer_and_hunter_notation(self):
        self.assertEqual(patterns.infer("jane.doe@acme.com", "Jane", "Doe"), "first.last")
        self.assertEqual(patterns.from_hunter("{f}{last}"), "flast")
        self.assertIsNone(patterns.from_hunter("{weird}"))


class SmtpReplyTests(unittest.TestCase):
    def test_classification(self):
        self.assertEqual(smtp.classify(250, "2.1.5 OK"), smtp.VALID)
        self.assertEqual(smtp.classify(550, "5.1.1 The email account that you tried to reach does not exist"), smtp.INVALID)
        self.assertEqual(smtp.classify(550, "5.7.1 Service unavailable; client host blocked using Spamhaus"), smtp.UNKNOWN)
        self.assertEqual(smtp.classify(451, "4.7.1 Greylisted, try again later"), smtp.UNKNOWN)
        self.assertEqual(smtp.classify(554, "5.7.1 relay access denied"), smtp.UNKNOWN)


class RoleTests(unittest.TestCase):
    def test_titles_map_to_roles(self):
        self.assertEqual(classify_title("Senior Talent Acquisition Partner"), "recruiter")
        self.assertEqual(classify_title("University Recruiter"), "recruiter")
        self.assertEqual(classify_title("Founder/CEO"), "founder")
        self.assertEqual(classify_title("Head of Engineering"), "hiring_manager")
        self.assertEqual(classify_title("CTO"), "hiring_manager")
        self.assertEqual(classify_title("Product Designer"), "team")

    def test_founders_lead_at_small_companies_only(self):
        founder = {"role": "founder", "title": "Founder/CTO"}
        recruiter = {"role": "recruiter", "title": "Technical Recruiter"}
        self.assertLess(rank_for_job(founder, team_size=8), rank_for_job(recruiter, team_size=8))
        self.assertGreater(rank_for_job(founder, team_size=800), rank_for_job(recruiter, team_size=800))

    def test_targets_cover_both_sides_and_skip_shared_inboxes(self):
        people = [
            {"id": 1, "role": "generic", "rank": 60},
            {"id": 2, "role": "recruiter", "rank": 45},
            {"id": 3, "role": "recruiter", "rank": 15},
            {"id": 4, "role": "hiring_manager", "rank": 18},
        ]
        self.assertEqual([p["id"] for p in pick_targets(people, 2)], [3, 4])
        self.assertEqual(pick_targets([{"id": 1, "role": "generic", "rank": 60}], 2), [])


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.conn = support.fresh_db()

    def test_company_fields_fill_in_but_are_not_overwritten(self):
        first = db.upsert_company(self.conn, "Acme, Inc.", domain="acme.com", domain_source="posting")
        second = db.upsert_company(self.conn, "acme", domain="wrong.com", team_size=12)
        self.assertEqual(first, second)
        row = db.get_company(self.conn, first)
        self.assertEqual((row["domain"], row["team_size"]), ("acme.com", 12))

    def test_a_better_email_replaces_a_worse_one(self):
        cid = db.upsert_company(self.conn, "Acme")
        pid = db.upsert_person(self.conn, cid, "Jane Doe", email="jane@acme.com", email_status="guess")
        db.upsert_person(self.conn, cid, "jane doe", email="jdoe@acme.com", email_status="verified", title="CTO")
        db.upsert_person(self.conn, cid, "Jane Doe", email="other@acme.com", email_status="unknown")
        row = db.one(self.conn, "SELECT * FROM people WHERE id = ?", (pid,))
        self.assertEqual((row["email"], row["email_status"], row["title"]), ("jdoe@acme.com", "verified", "CTO"))

    def test_revealing_a_preview_merges_into_an_existing_person(self):
        cid = db.upsert_company(self.conn, "Acme")
        real = db.upsert_person(self.conn, cid, "Sara Patrick", role="recruiter")
        preview = db.upsert_person(self.conn, cid, "Sara P.", role="recruiter", source="apollo", source_ref="x1")
        self.assertNotEqual(real, preview)
        kept = db.rename_person(self.conn, preview, "Sara Patrick")
        self.assertEqual(kept, real)
        self.assertEqual(len(db.people_for_company(self.conn, cid)), 1)
        self.assertEqual(db.people_for_company(self.conn, cid)[0]["source_ref"], "x1")

    def test_ingest_keeps_matches_and_reports_new_ones(self):
        prof = profile.load()
        raw = [
            make_job("t:1", "ashby", "Acme", "Software Engineer, New Grad", location="San Francisco",
                     description="agents", contacts=[{"full_name": "Jane Doe", "role": "founder", "source": "yc_company"}]),
            make_job("t:2", "ashby", "Acme", "Senior Software Engineer", location="San Francisco"),
            make_job("t:3", "ashby", "Beta", "Account Executive", location="San Francisco"),
        ]
        stats = pipeline.ingest(self.conn, raw, prof)
        self.assertEqual((stats["seen"], stats["kept"], stats["new"]), (3, 1, 1))
        again = pipeline.ingest(self.conn, raw, prof)
        self.assertEqual((again["kept"], again["new"]), (1, 0))
        people = db.people_for_job(self.conn, stats["new_ids"][0])
        self.assertEqual([p["full_name"] for p in people], ["Jane Doe"])

    def test_closed_postings_are_flagged(self):
        prof = profile.load()
        raw = [make_job(f"ashby:acme:{n}", "ashby", "Acme", "Software Engineer, New Grad", location="SF") for n in (1, 2)]
        pipeline.ingest(self.conn, raw, prof)
        closed = pipeline.mark_closed(self.conn, "ashby:acme:", ["ashby:acme:1"])
        self.assertEqual(closed, 1)
        active = db.rows(self.conn, "SELECT uid FROM jobs WHERE active = 1")
        self.assertEqual([r["uid"] for r in active], ["ashby:acme:1"])


class WaterfallTests(unittest.TestCase):
    """The email waterfall with the mail server and both paid providers faked."""

    def setUp(self):
        self.conn = support.fresh_db()
        self.cid = db.upsert_company(self.conn, "Acme", domain="acme.com", domain_source="posting", team_size=10)
        self.saved = (dns.mx_hosts, smtp.verify, smtp.available, hunter_api.Hunter, apollo_api.Apollo)
        dns.mx_hosts = lambda domain: [(1, "mx.acme.com")]
        smtp.available = lambda: True
        hunter_api.Hunter = lambda ledger=None: _FakeHunter(None)
        apollo_api.Apollo = lambda ledger=None: _FakeApollo(None)

    def tearDown(self):
        dns.mx_hosts, smtp.verify, smtp.available, hunter_api.Hunter, apollo_api.Apollo = self.saved

    def person(self, name="Jane Doe", **fields):
        pid = db.upsert_person(self.conn, self.cid, name, **fields)
        return db.one(self.conn, "SELECT * FROM people WHERE id = ?", (pid,))

    def test_server_confirms_a_pattern_and_the_company_learns_it(self):
        smtp.verify = lambda domain, emails, mx, **kw: {
            "accept_all": False, "detail": "checked",
            "results": {e: (smtp.VALID if e == "jane.doe@acme.com" else smtp.INVALID) for e in emails}}
        result = waterfall.find_email(self.conn, self.person())
        self.assertEqual((result["email"], result["status"], result["verification"]),
                         ("jane.doe@acme.com", "verified", "smtp"))
        company = db.get_company(self.conn, self.cid)
        self.assertEqual((company["email_pattern"], company["accept_all"]), ("first.last", 0))

    def test_accept_all_domain_returns_a_labelled_pattern(self):
        smtp.verify = lambda domain, emails, mx, **kw: {
            "accept_all": True, "detail": "accepts any", "results": {e: smtp.ACCEPT_ALL for e in emails}}
        result = waterfall.find_email(self.conn, self.person())
        self.assertEqual((result["email"], result["status"]), ("jane@acme.com", "accept_all"))
        self.assertEqual(db.get_company(self.conn, self.cid)["accept_all"], 1)

    def test_server_rejecting_everything_yields_no_address(self):
        smtp.verify = lambda domain, emails, mx, **kw: {
            "accept_all": False, "detail": "checked", "results": {e: smtp.INVALID for e in emails}}
        result = waterfall.find_email(self.conn, self.person())
        self.assertIsNone(result["email"])
        self.assertEqual(result["status"], "unknown")

    def test_unreachable_server_gives_a_guess(self):
        smtp.verify = lambda domain, emails, mx, **kw: {"accept_all": None, "detail": "timeout",
                                                        "results": {e: smtp.UNKNOWN for e in emails}}
        result = waterfall.find_email(self.conn, self.person())
        self.assertEqual((result["email"], result["status"]), ("jane@acme.com", "guess"))

    def test_hunter_is_used_when_the_server_cannot_confirm(self):
        smtp.verify = lambda domain, emails, mx, **kw: {
            "accept_all": False, "detail": "checked", "results": {e: smtp.INVALID for e in emails}}
        hunter_api.Hunter = lambda ledger=None: _FakeHunter(
            {"email": "Jane.D@acme.com", "score": 96, "verification": {"status": "valid"}})
        result = waterfall.find_email(self.conn, self.person())
        self.assertEqual((result["email"], result["status"], result["source"]),
                         ("jane.d@acme.com", "verified", "hunter:email-finder"))

    def test_free_mode_never_calls_paid_providers(self):
        smtp.verify = lambda domain, emails, mx, **kw: {
            "accept_all": False, "detail": "checked", "results": {e: smtp.INVALID for e in emails}}
        fake = _FakeHunter({"email": "x@acme.com", "verification": {"status": "valid"}})
        hunter_api.Hunter = lambda ledger=None: fake
        result = waterfall.find_email(self.conn, self.person(), use_paid=False)
        self.assertIsNone(result["email"])
        self.assertEqual(fake.calls, 0)

    def test_masked_apollo_preview_is_revealed_then_renamed(self):
        apollo_api.Apollo = lambda ledger=None: _FakeApollo({
            "name": "Sara Patrick", "first_name": "Sara", "last_name": "Patrick",
            "email": "sara.patrick@acme.com", "email_status": "verified", "linkedin_url": "https://linkedin.com/in/sp"})
        smtp.verify = lambda *a, **k: self.fail("a verified provider address needs no server check")
        preview = self.person("Sara P.", source="apollo", source_ref="ap_1", role="recruiter", last_name="")
        result = waterfall.find_email(self.conn, preview)
        self.assertEqual((result["email"], result["status"]), ("sara.patrick@acme.com", "verified"))
        row = db.one(self.conn, "SELECT * FROM people WHERE id = ?", (result["person_id"],))
        self.assertEqual((row["full_name"], row["linkedin_url"]), ("Sara Patrick", "https://linkedin.com/in/sp"))

    def test_published_address_is_left_alone(self):
        smtp.verify = lambda *a, **k: self.fail("should not probe")
        person = self.person("jobs@acme.com", email="jobs@acme.com", email_status="published", role="generic")
        self.assertEqual(waterfall.find_email(self.conn, person)["status"], "published")


class _FakeHunter:
    def __init__(self, finder_result):
        self.enabled = finder_result is not None
        self._result = finder_result
        self.calls = 0

    def email_finder(self, domain, first, last):
        self.calls += 1
        return self._result


class _FakeApollo:
    def __init__(self, match_result):
        self.enabled = match_result is not None
        self._result = match_result

    def people_match(self, **kwargs):
        return self._result


class ProviderIngestTests(unittest.TestCase):
    def setUp(self):
        self.conn = support.fresh_db()
        self.cid = db.upsert_company(self.conn, "Acme", domain="acme.com")
        self.company = db.get_company(self.conn, self.cid)

    def test_hunter_people_and_pattern_are_stored(self):
        data = {"pattern": "{first}.{last}", "accept_all": False, "emails": [
            {"value": "Sara.Patrick@acme.com", "first_name": "Sara", "last_name": "Patrick", "position": "Talent Partner",
             "department": "hr", "seniority": "senior", "verification": {"status": "valid"}, "linkedin": None},
            {"value": "info@acme.com", "first_name": None, "last_name": None},
            {"value": "lee@acme.com", "first_name": "Lee", "last_name": "Wong", "position": "VP Engineering",
             "department": "it", "seniority": "executive", "verification": {"status": "accept_all"}},
        ]}
        self.assertEqual(finder._store_hunter_people(self.conn, self.company, data), 2)
        people = {p["full_name"]: p for p in db.people_for_company(self.conn, self.cid)}
        self.assertEqual((people["Sara Patrick"]["role"], people["Sara Patrick"]["email_status"]), ("recruiter", "verified"))
        self.assertEqual(people["Sara Patrick"]["email"], "sara.patrick@acme.com")
        self.assertEqual((people["Lee Wong"]["role"], people["Lee Wong"]["email_status"]), ("hiring_manager", "accept_all"))
        company = db.get_company(self.conn, self.cid)
        self.assertEqual((company["email_pattern"], company["accept_all"]), ("first.last", 0))

    def test_apollo_previews_keep_their_id_and_email_flag(self):
        rows = [{"id": "ap1", "first_name": "Sara", "last_name_obfuscated": "Pa***k", "title": "Talent Partner",
                 "has_email": True},
                {"id": "ap2", "first_name": "Josh", "last_name_obfuscated": "C***", "title": "Staff Designer",
                 "has_email": False}]
        self.assertEqual(finder._store_apollo_previews(self.conn, self.company, rows, "hiring_manager"), 2)
        people = {p["full_name"]: p for p in db.people_for_company(self.conn, self.cid)}
        self.assertEqual((people["Sara P."]["source_ref"], people["Sara P."]["provider_has_email"]), ("ap1", 1))
        self.assertEqual((people["Josh C."]["role"], people["Josh C."]["provider_has_email"]), ("hiring_manager", 0))


class DraftTests(unittest.TestCase):
    JOB = {"title": "Backend Engineer", "company": "Acme", "posted_at": None,
           "description": "You will build Go services on our backend."}

    def test_proof_is_matched_to_the_posting(self):
        self.assertEqual(outreach.pick_proof(support.PROFILE, self.JOB), "I built a Go service")
        ml = dict(self.JOB, description="GPU inference at scale")
        self.assertEqual(outreach.pick_proof(support.PROFILE, ml), "I sped up inference 10x")

    def test_draft_addresses_the_person_and_warns_on_weak_addresses(self):
        person = {"first_name": "Jane", "role": "founder", "email": "jane@acme.com", "email_status": "accept_all"}
        text = outreach.draft(support.PROFILE, self.JOB, person)
        self.assertTrue(text["body"].startswith("Hi Jane,"))
        self.assertIn("I built a Go service.", text["body"])
        self.assertIn("https://example.com", text["body"])
        self.assertIn("accepts all mail", text["warning"])
        self.assertEqual(text["subject"], "Backend Engineer at Acme: tagline here")

    def test_shared_inbox_and_missing_address(self):
        text = outreach.draft(support.PROFILE, self.JOB, {"first_name": "", "role": "generic", "email": None})
        self.assertTrue(text["body"].startswith("Hi Acme team,"))
        self.assertIn("No address found", text["warning"])

    def test_a_sent_message_is_never_overwritten_by_a_new_draft(self):
        conn = support.fresh_db()
        cid = db.upsert_company(conn, "Acme")
        pid = db.upsert_person(conn, cid, "Jane Doe")
        job = db.upsert_job(conn, "t:1", "manual", cid, title="Backend Engineer")
        first = outreach.save_draft(conn, job["id"], pid, "s", "one")
        self.assertEqual(outreach.save_draft(conn, job["id"], pid, "s", "two"), first)
        conn.execute("UPDATE outreach SET status = 'sent' WHERE id = ?", (first,))
        self.assertIsNone(outreach.save_draft(conn, job["id"], pid, "s", "three"))
        self.assertEqual(db.one(conn, "SELECT body FROM outreach WHERE id = ?", (first,))["body"], "two")


if __name__ == "__main__":
    unittest.main()
