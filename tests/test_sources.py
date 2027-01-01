import json
import unittest
from unittest import mock

from tests import support
from seek import http
from seek.sources import ats, hn, posting, yc


class AtsShapeTests(unittest.TestCase):
    """Each adapter turns its board's JSON row into the shared posting shape."""

    def test_greenhouse(self):
        row = {"id": 42, "title": "Software Engineer, New Grad", "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/42",
               "location": {"name": "San Francisco, CA"}, "company_name": "Acme", "first_published": "2026-12-01T10:00:00-05:00",
               "content": "&lt;p&gt;Build &lt;b&gt;things&lt;/b&gt;&lt;/p&gt;", "departments": [{"name": "Engineering"}]}
        job = ats._greenhouse_job("acme", row, None)
        self.assertEqual(job["uid"], "greenhouse:acme:42")
        self.assertEqual(job["company_name"], "Acme")
        self.assertEqual(job["description"], "Build things")
        self.assertEqual(job["posted_at"], "2026-12-01T15:00:00Z")

    def test_lever(self):
        row = {"id": "abc", "text": "Backend Engineer", "hostedUrl": "https://jobs.lever.co/acme/abc",
               "applyUrl": "https://jobs.lever.co/acme/abc/apply", "createdAt": 1786469891368, "workplaceType": "remote",
               "categories": {"location": "New York", "commitment": "Full-time", "team": "Eng"},
               "descriptionPlain": "About the role", "lists": [{"text": "Requirements", "content": "<li>Go</li>"}],
               "additionalPlain": "Benefits", "salaryRange": {"min": 120000, "max": 160000, "currency": "USD"}}
        job = ats._lever_job("acme", row, "Acme")
        self.assertTrue(job["remote"])
        self.assertIn("Requirements", job["description"])
        self.assertEqual(job["salary"], "USD 120,000 to 160,000")

    def test_ashby(self):
        row = {"id": "u-1", "title": "ML Engineer", "location": "San Francisco", "isRemote": False, "isListed": True,
               "employmentType": "FullTime", "publishedAt": "2026-12-19T06:47:34.720+00:00",
               "jobUrl": "https://jobs.ashbyhq.com/acme/u-1", "applyUrl": "https://jobs.ashbyhq.com/acme/u-1/application",
               "descriptionPlain": "Text", "compensation": {"scrapeableCompensationSalarySummary": "$150K - $190K"}}
        job = ats._ashby_job("acme", row, "Acme")
        self.assertEqual(job["salary"], "$150K - $190K")
        self.assertEqual(job["extra"]["id"], "u-1")

    def test_workable(self):
        row = {"shortcode": "81B4", "title": "Engineer", "url": "https://apply.workable.com/j/81B4", "telecommuting": True,
               "application_url": "https://apply.workable.com/j/81B4/apply", "published_on": "2026-05-29",
               "city": "Paris", "state": "", "country": "France", "description": "<p>Hi</p>", "employment_type": "Full-time"}
        job = ats._workable_job("acme", row, "Acme")
        self.assertEqual(job["location"], "Paris, France")
        self.assertTrue(job["remote"])


class YcTests(unittest.TestCase):
    PROPS = {
        "company": {
            "name": "Larkfield", "slug": "larkfield", "batch_name": "Summer 2024", "team_size": 22,
            "website": "https://www.larkfield.example/", "one_liner": "Software for farms", "tags": ["AI"],
            "founders": [
                {"full_name": "Casey Sample", "title": "Founder/CEO", "is_active": True,
                 "linkedin_url": "https://linkedin.com/in/casey-sample", "twitter_url": None},
                {"full_name": "Gone Person", "title": "Founder", "is_active": False},
            ],
        },
        "jobPostings": [{
            "id": 133176, "title": "Full Stack Engineer", "url": "/companies/larkfield/jobs/abc-full-stack",
            "location": "San Francisco, CA, US", "type": "Full-time", "role": "eng", "salaryRange": "$120K - $160K",
            "equityRange": "0.10% - 0.50%", "minExperience": "Any (new grads ok)", "createdAt": "3 days",
            "companyName": "Larkfield", "hiringManager": {"first_name": "Robin", "last_name": "Sample"},
        }],
    }

    def test_company_page_becomes_jobs_with_contacts(self):
        jobs = yc.jobs_from_company(self.PROPS)
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job["uid"], "yc:133176")
        self.assertEqual(job["url"], "https://www.ycombinator.com/companies/larkfield/jobs/abc-full-stack")
        self.assertEqual(job["level_hint"], "Any (new grads ok)")
        self.assertEqual(job["company"]["yc_batch"], "Summer 2024")
        names = [(c["full_name"], c["role"]) for c in job["contacts"]]
        self.assertEqual(names, [("Robin Sample", "hiring_manager"), ("Casey Sample", "founder")])

    def test_ranking_prefers_interest_matches(self):
        rows = [
            {"slug": "a", "status": "Active", "team_size": 10, "batch": "Winter 2019", "one_liner": "Payroll", "tags": []},
            {"slug": "b", "status": "Active", "team_size": 10, "batch": "Winter 2019", "one_liner": "Agents for inference", "tags": []},
            {"slug": "c", "status": "Active", "team_size": 9000, "batch": "Winter 2025", "one_liner": "agents", "tags": []},
            {"slug": "d", "status": "Inactive", "team_size": 5, "batch": "Winter 2025", "one_liner": "agents", "tags": []},
        ]
        ranked = yc.rank_companies(rows, support.PROFILE)
        self.assertEqual([r["slug"] for r in ranked], ["b", "a"])

    def test_pages_come_one_at_a_time_and_a_broken_one_is_passed_over(self):
        rows = [{"slug": "good", "batch": "Winter 2025"}, {"slug": "down", "batch": "Winter 2015"}]

        def page(slug):
            if slug == "down":
                raise http.NetError("down")
            return self.PROPS
        with mock.patch.object(yc, "hiring_companies", lambda: rows), mock.patch.object(yc, "company_page", page):
            pages = list(yc.read(support.PROFILE, workers=1))
        self.assertEqual([(done, total) for done, total, _ in pages], [(1, 2), (2, 2)])
        self.assertEqual(sorted(len(jobs) for _, _, jobs in pages), [0, len(yc.jobs_from_company(self.PROPS))])


class HackerNewsTests(unittest.TestCase):
    def test_emails_plain_and_obfuscated(self):
        text = "We have experience at scale. Check us. jane [at] acme [dot] com, bob at foo dot io, real@corp.ai"
        self.assertEqual(hn.extract_emails(text), ["real@corp.ai", "jane@acme.com", "bob@foo.io"])

    def test_posting_is_parsed(self):
        hit = {"objectID": "123", "created_at": "2026-12-01T17:00:00Z", "author": "founder1",
               "comment_text": ('Acme Robotics | Founding Engineer, ML Engineer | San Francisco, ONSITE | Full-time'
                                '<p>We build robots. <a href="https:&#x2F;&#x2F;acmerobotics.ai&#x2F;jobs">site</a>'
                                '<p>Email jane@acmerobotics.ai with your resume.')}
        job = hn.parse_comment(hit)
        self.assertEqual(job["company_name"], "Acme Robotics")
        self.assertEqual(job["title"], "Founding Engineer, ML Engineer")
        self.assertEqual(job["company"]["domain"], "acmerobotics.ai")
        self.assertEqual(job["contacts"][0]["email"], "jane@acmerobotics.ai")
        self.assertEqual(job["contacts"][0]["first_name"], "Jane")
        self.assertEqual(job["contacts"][0]["email_status"], "published")

    def test_shared_inbox_is_generic(self):
        self.assertEqual(hn.contact_from_email("jobs@acme.com", "hn_post")["role"], "generic")
        self.assertEqual(hn.contact_from_email("jane.doe@acme.com", "hn_post")["role"], "team")

    def test_non_postings_are_skipped(self):
        for line in ("SEEKING WORK | Remote | Python developer available now for contracts",
                     "APPLICATIONS CLOSED Stradem | Engineer | thanks everyone who applied to us",
                     "AI Integration Engineer | Remote | we need someone good, email us today"):
            self.assertIsNone(hn.parse_comment({"objectID": "1", "comment_text": line}), line)


class PostingUrlTests(unittest.TestCase):
    def test_json_ld_job_posting(self):
        block = {"@context": "https://schema.org", "@type": "JobPosting", "title": "Software Engineer",
                 "datePosted": "2026-12-20", "description": "<p>Do things</p>", "employmentType": "FULL_TIME",
                 "hiringOrganization": {"@type": "Organization", "name": "Acme", "sameAs": "https://acme.dev"},
                 "jobLocation": {"@type": "Place", "address": {"addressLocality": "New York", "addressRegion": "NY",
                                                              "addressCountry": "US"}},
                 "baseSalary": {"currency": "USD", "value": {"minValue": 130000, "maxValue": 170000, "unitText": "YEAR"}}}
        page = f'<html><script type="application/ld+json">{json.dumps(block)}</script></html>'
        job = posting.parse_json_ld(page, "https://careers.example.com/jobs/1")
        self.assertEqual(job["company_name"], "Acme")
        self.assertEqual(job["location"], "New York, NY, US")
        self.assertEqual(job["company"]["website"], "https://acme.dev")
        self.assertEqual(job["salary"], "USD 130,000 to 170,000 per year")

    def test_page_without_a_posting(self):
        self.assertIsNone(posting.parse_json_ld("<html><body>hello</body></html>", "https://x.com/a"))

    def test_linkedin_guest_page(self):
        page = '''
          <h2 class="top-card-layout__title font-sans">Software Engineer, New Grad</h2>
          <a class="topcard__org-name-link topcard__flavor--black-link" href="https://www.linkedin.com/company/acme?trk=x">
            Acme | Better insurance</a>
          <span class="topcard__flavor topcard__flavor--bullet">San Francisco, CA</span>
          <span class="posted-time-ago__text topcard__flavor--metadata">1 week ago</span>
          <figcaption class="num-applicants__caption">Over 200 applicants</figcaption>
          <div class="show-more-less-html__markup relative"><p>Build the core product.</p></div>
          <li class="description__job-criteria-item"><h3 class="x">Seniority level</h3><span class="y">Entry level</span></li>
          <li class="description__job-criteria-item"><h3 class="x">Employment type</h3><span class="y">Full-time</span></li>'''
        job = posting.parse_linkedin(page, "4504183194")
        self.assertEqual(job["company_name"], "Acme")
        self.assertEqual(job["title"], "Software Engineer, New Grad")
        self.assertEqual(job["extra"]["applicants"], "Over 200 applicants")
        self.assertEqual(job["level_hint"], "Entry level")
        self.assertEqual(job["company"]["linkedin_url"], "https://www.linkedin.com/company/acme")
        self.assertIn("core product", job["description"])

    def test_url_dispatch(self):
        calls = []
        original = (ats.greenhouse_get, ats.lever_get, ats.ashby_get)
        ats.greenhouse_get = lambda token, job_id, name=None: calls.append(("greenhouse", token, job_id)) or {}
        ats.lever_get = lambda token, job_id, name=None: calls.append(("lever", token, job_id)) or {}
        ats.ashby_get = lambda token, job_id, name=None: calls.append(("ashby", token, job_id)) or {}
        try:
            posting.from_url("https://job-boards.greenhouse.io/anthropic/jobs/4461450008")
            posting.from_url("https://boards.greenhouse.io/embed/job_app?for=acme&token=77")
            posting.from_url("jobs.lever.co/palantir/6ed76ce8-4156")
            posting.from_url("https://jobs.ashbyhq.com/ramp/a6f959cb-1076/application")
        finally:
            ats.greenhouse_get, ats.lever_get, ats.ashby_get = original
        self.assertEqual(calls, [("greenhouse", "anthropic", "4461450008"), ("greenhouse", "acme", "77"),
                                 ("lever", "palantir", "6ed76ce8-4156"), ("ashby", "ramp", "a6f959cb-1076")])

    def test_login_walled_site_explains_itself(self):
        with self.assertRaises(posting.UnreadablePosting) as caught:
            posting.from_url("https://www.workatastartup.com/jobs/12345")
        self.assertIn("ycombinator.com", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
