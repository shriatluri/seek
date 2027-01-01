import base64
import json
import unittest
from urllib.parse import urlsplit

from tests import support
from seek import db, http, pipeline
from seek.profile import score_job
from seek.sources import vc

ACCEL = {"id": 1, "platform": "getro", "host": "jobs.accel.example", "board_id": "8672", "name": "Accel", "last_scan": None}
SEQUOIA = {"id": 2, "platform": "consider", "host": "jobs.sequoia.example", "board_id": "sequoia-capital",
           "name": "Sequoia Capital", "last_scan": None}


def getro_html(rows, total=None, network=None):
    data = {"props": {"pageProps": {
        "network": network or {"id": "8672", "name": "Accel", "url": "jobs.accel.example"},
        "initialState": {"jobs": {"found": rows, "total": len(rows) if total is None else total}},
    }}}
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></html>'


def getro_row(job_id, title, url, org="Acme", **fields):
    row = {"id": job_id, "title": title, "url": url, "locations": ["San Francisco, CA, USA"], "workMode": "on_site",
           "createdAt": 1798639819, "seniority": None,
           "organization": {"name": org, "stage": "seed", "headCount": 1, "industryTags": ["AI"], "slug": "acme"}}
    row.update(fields)
    return row


def consider_html(board_id="sequoia-capital", token="tok-1", hostname="jobs.sequoia.example"):
    data = {"csrfToken": token, "board": {"id": board_id, "isParent": True}, "hostname": hostname}
    return f"<html><script>window.shouldHydrate = true;\nwindow.serverInitialData = {json.dumps(data)};</script></html>"


def consider_row(url, title="Software Engineer", company="Bolt Labs", **fields):
    row = {"title": title, "url": url, "applyUrl": url, "companyName": company, "companyDomain": "boltlabs.example",
           "companyStaffCount": 40, "locations": ["New York, NY"], "remote": False, "minYearsExp": 1,
           "timeStamp": "2026-12-29T14:26:05Z", "markets": [{"label": "Developer Tools", "value": "dev"}],
           "stages": [{"label": "Seed", "value": "Seed"}, {"label": "11-50 employees", "value": "x"}],
           "salary": {"minValue": 150000, "maxValue": 190000, "currency": {"value": "USD"}, "period": {"label": "Year"}}}
    row.update(fields)
    return row


class FakeNet:
    """Stands in for http.fetch: answers from a routing function and remembers the calls."""

    def __init__(self, route):
        self.route = route
        self.calls = []

    def __call__(self, url, method="GET", params=None, headers=None, json_body=None, **_):
        self.calls.append({"url": url, "method": method, "params": params, "headers": headers or {}, "body": json_body})
        status, text, cookies = self.route(url, method, params, json_body)
        return http.Response(status, text, url, cookies=cookies)


class NetCase(unittest.TestCase):
    def serve(self, route):
        net = FakeNet(route)
        http.fetch = net
        self.addCleanup(setattr, http, "fetch", support._no_network)
        return net


class UidTests(unittest.TestCase):
    def test_job_board_links_get_the_board_adapters_uid(self):
        self.assertEqual(vc.job_uid("https://boards.greenhouse.io/SpaceX/jobs/900?gh_jid=900")[0], "greenhouse:spacex:900")
        self.assertEqual(vc.job_uid("https://job-boards.greenhouse.io/acme/jobs/42")[0], "greenhouse:acme:42")
        self.assertEqual(vc.job_uid("https://boards.greenhouse.io/embed/job_app?for=acme&token=42")[0], "greenhouse:acme:42")
        self.assertEqual(vc.job_uid("https://jobs.lever.co/acme/abc-1/apply")[0], "lever:acme:abc-1")
        self.assertEqual(vc.job_uid("https://jobs.ashbyhq.com/Bolt%20Labs/u-1")[0], "ashby:Bolt Labs:u-1")
        self.assertEqual(vc.job_uid("https://apply.workable.com/acme/j/81B4")[0], "workable:acme:81B4")
        uid, facts = vc.job_uid("https://jobs.ashbyhq.com/acme/u-1")
        self.assertEqual(facts, {"ats": "ashby", "token": "acme", "id": "u-1"})

    def test_other_links_hash_without_tracking_parameters(self):
        one, facts = vc.job_uid("https://acme.example/careers/7?utm_source=accel&team=eng")
        two, _ = vc.job_uid("https://acme.example/careers/7/?team=eng&utm_medium=board")
        self.assertEqual(one, two)
        self.assertTrue(one.startswith("vc:"))
        self.assertEqual(facts, {})
        self.assertNotEqual(one, vc.job_uid("https://acme.example/careers/8?team=eng")[0])

    def test_company_names_lose_their_taglines(self):
        self.assertEqual(vc.clean_company("Nuitee | Enabling all companies to build travel"), "Nuitee")
        self.assertEqual(vc.clean_company(" One Robot (YC W26) "), "One Robot (YC W26)")


class GetroTests(NetCase):
    def test_queries_follow_the_profile(self):
        queries = vc.getro_queries(support.PROFILE)
        self.assertEqual(queries[0][0]["seniority"], ["entry_level"])
        self.assertEqual(queries[0][0]["searchable_locations"], ["United States"])
        self.assertIn(({"searchable_locations": ["United States"]}, "new grad"), queries)
        self.assertFalse(any("intern" in text for _, text in queries))
        both = json.loads(json.dumps(support.PROFILE))
        both["targets"]["levels"] = ["new_grad", "intern"]
        both["targets"]["us_only"] = False
        queries = vc.getro_queries(both)
        self.assertEqual(queries[0][0]["seniority"], ["entry_level", "internship"])
        self.assertNotIn("searchable_locations", queries[0][0])
        self.assertIn(({}, "software engineer intern"), queries)

    def test_scan_reads_each_query_once_and_shapes_the_rows(self):
        rows = [
            getro_row(1, "Software Engineer, New Grad", "https://boards.greenhouse.io/acme/jobs/42", seniority="entry_level",
                      compensationAmountMinCents=12000000, compensationAmountMaxCents=15000000,
                      compensationCurrency="USD", compensationPeriod="year"),
            getro_row(2, "Founding Engineer", "https://bolt.example/jobs/2", org="Bolt | The fast one", workMode="remote"),
            getro_row(3, "No link", None),
        ]
        net = self.serve(lambda url, method, params, body: (200, getro_html(rows, total=170), []))
        jobs = vc.getro_scan(ACCEL, support.PROFILE)
        self.assertEqual(len(net.calls), len(vc.getro_queries(support.PROFILE)))
        first = net.calls[0]
        self.assertEqual(first["url"], "https://jobs.accel.example/jobs")
        self.assertEqual(json.loads(base64.b64decode(first["params"]["filter"]))["job_functions"], ["Software Engineering"])
        self.assertEqual([j["uid"] for j in jobs][0], "greenhouse:acme:42")
        self.assertEqual(len(jobs), 2)  # the same rows from every query collapse; the row with no link is dropped
        job = jobs[0]
        self.assertEqual(job["source"], "vc")
        self.assertEqual(job["level_hint"], "entry level")
        self.assertEqual(job["salary"], "USD 120,000 to 150,000 per year")
        self.assertEqual(job["posted_at"], "2026-12-30T14:10:19Z")
        self.assertEqual(job["company"], {"investors": ["Accel"], "stage": "seed", "tags": ["AI"]})
        self.assertEqual(job["extra"]["ats"], "greenhouse")
        self.assertEqual(jobs[1]["company_name"], "Bolt")
        self.assertTrue(jobs[1]["remote"])

    def test_a_page_that_is_not_a_board_is_an_error(self):
        self.serve(lambda url, method, params, body: (200, "<html>hello</html>", []))
        with self.assertRaises(vc.NotABoard):
            vc.getro_page("jobs.accel.example")


class ConsiderTests(NetCase):
    def route(self, pages):
        def answer(url, method, params, body):
            if method == "GET":
                return 200, consider_html(), ["session=abc; path=/; HTTPOnly", "session.sig=xyz; path=/", "lb=_remove_; path=/"]
            key = json.dumps(body["query"], sort_keys=True) + "|" + str(body["meta"].get("sequence"))
            return 200, json.dumps(pages.get(key, {"jobs": [], "meta": {}})), []
        return answer

    def test_scan_opens_one_session_pages_and_shapes_the_rows(self):
        recent, small = (json.dumps(q, sort_keys=True) for q in vc.consider_queries(support.PROFILE, first_scan=True))
        full_page = [consider_row(f"https://jobs.ashbyhq.com/boltlabs/u-{n}") for n in range(vc.CONSIDER_PAGE)]
        pages = {
            recent + "|None": {"jobs": full_page, "meta": {"sequence": "next-1"}},
            recent + "|next-1": {"jobs": [consider_row("https://bolt.example/careers/9", title="ML Engineer")], "meta": {}},
            small + "|None": {"jobs": [consider_row("https://jobs.ashbyhq.com/boltlabs/u-0")], "meta": {"sequence": "unused"}},
        }
        net = self.serve(self.route(pages))
        jobs = vc.consider_scan(SEQUOIA, support.PROFILE, first_scan=True)
        gets = [c for c in net.calls if c["method"] == "GET"]
        posts = [c for c in net.calls if c["method"] == "POST"]
        self.assertEqual(len(gets), 1)
        self.assertEqual(len(posts), 3)  # two pages of the first query, one short page of the second
        self.assertEqual(posts[0]["headers"]["x-csrf-token"], "tok-1")
        self.assertEqual(posts[0]["headers"]["Cookie"], "session=abc; session.sig=xyz")
        self.assertEqual(posts[0]["body"]["board"], {"id": "sequoia-capital", "isParent": True})
        self.assertEqual(posts[1]["body"]["meta"]["sequence"], "next-1")
        self.assertEqual(len(jobs), vc.CONSIDER_PAGE + 1)
        job = jobs[0]
        self.assertEqual(job["uid"], "ashby:boltlabs:u-0")
        self.assertEqual(job["level_hint"], "1+ years")
        self.assertEqual(job["salary"], "USD 150,000 to 190,000 per year")
        self.assertEqual(job["company"]["domain"], "boltlabs.example")
        self.assertEqual(job["company"]["team_size"], 40)
        self.assertEqual(job["company"]["stage"], "seed")
        self.assertEqual(job["company"]["investors"], ["Sequoia Capital"])

    def test_later_scans_ask_for_a_shorter_window(self):
        self.assertEqual(vc.consider_queries(support.PROFILE, True)[0]["postedSince"], f"P{vc.FIRST_SCAN_DAYS}D")
        self.assertEqual(vc.consider_queries(support.PROFILE, False)[0]["postedSince"], f"P{vc.LATER_SCAN_DAYS}D")

    def test_members_only_board_is_refused(self):
        def answer(url, method, params, body):
            return 200, consider_html(), []
        net = self.serve(answer)
        original = http.Response
        self.addCleanup(setattr, http, "Response", original)
        http.Response = lambda status, text, url, **kw: original(status, text, "https://jobs.sequoia.example/talent-network/login", **kw)
        with self.assertRaises(vc.NotABoard):
            vc.consider_scan(SEQUOIA, support.PROFILE)
        self.assertEqual(len(net.calls), 1)


class ScanAndDetectTests(NetCase):
    def test_a_posting_on_two_boards_comes_back_once_with_both_investors(self):
        shared = "https://jobs.ashbyhq.com/boltlabs/u-1"

        def answer(url, method, params, body):
            host = urlsplit(url).netloc
            if host == "jobs.accel.example":
                return 200, getro_html([getro_row(1, "Software Engineer", shared, org="Bolt Labs")]), []
            if method == "GET":
                return 200, consider_html(), ["session=abc; path=/"]
            return 200, json.dumps({"jobs": [consider_row(shared)], "meta": {}}), []
        self.serve(answer)
        jobs, counts, failed = self.read_all()
        self.assertEqual(failed, [])
        self.assertEqual(counts, {1: 1, 2: 1})
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["company"]["investors"], ["Accel", "Sequoia Capital"])
        self.assertEqual(jobs[0]["company"]["domain"], "boltlabs.example")  # filled in from the second board
        self.assertEqual(jobs[0]["extra"]["vc_boards"], ["Accel", "Sequoia Capital"])

    def read_all(self):
        known, counts, failed = {}, {}, []
        for board, jobs, error in vc.read([ACCEL, SEQUOIA], support.PROFILE, workers=1):
            vc.merge(known, jobs)
            if error:
                failed.append(error)
            else:
                counts[board["id"]] = len(jobs)
        return list(known.values()), counts, failed

    def test_one_failing_board_does_not_stop_the_rest(self):
        def answer(url, method, params, body):
            if urlsplit(url).netloc == "jobs.accel.example":
                return 503, "down", []
            if method == "GET":
                return 200, consider_html(), []
            return 200, json.dumps({"jobs": [consider_row("https://bolt.example/1")], "meta": {}}), []
        self.serve(answer)
        jobs, counts, failed = self.read_all()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(len(failed), 1)
        self.assertIn("Accel", failed[0])

    def test_detect_names_the_platform(self):
        self.serve(lambda url, method, params, body: (200, getro_html([], total=420), []))
        self.assertEqual(vc.detect("https://jobs.accel.example/jobs?x=1"),
                         {"platform": "getro", "host": "jobs.accel.example", "board_id": "8672", "name": "Accel", "postings": 420})
        self.serve(lambda url, method, params, body: (200, consider_html(), []))
        found = vc.detect("jobs.sequoia.example")
        self.assertEqual((found["platform"], found["board_id"], found["name"]), ("consider", "sequoia-capital", "Sequoia Capital"))
        self.serve(lambda url, method, params, body: (200, "<html>our portfolio</html>", []))
        with self.assertRaises(vc.NotABoard):
            vc.detect("greylock.example")


class PipelineTests(NetCase):
    def job(self, uid_url, title="Software Engineer, New Grad", company="Bolt Labs", **hints):
        uid, facts = vc.job_uid(uid_url)
        from seek.sources import make_job
        return make_job(uid, "vc", company, title, url=uid_url, location="San Francisco, CA",
                        company={"investors": ["Accel"], **hints}, description="Python and Go. New grads welcome.",
                        extra={**facts, "vc_boards": ["Accel"]})

    def test_new_database_has_the_added_columns(self):
        conn = support.fresh_db()
        companies = {row[1] for row in conn.execute("PRAGMA table_info(companies)")}
        boards = {row[1] for row in conn.execute("PRAGMA table_info(boards)")}
        self.assertTrue({"investors", "stage"} <= companies)
        self.assertIn("origin", boards)
        conn.execute("SELECT platform, host, board_id, name FROM vc_boards")

    def test_investors_and_stage_are_stored_and_merged(self):
        conn = support.fresh_db()
        pipeline.ingest(conn, [self.job("https://jobs.ashbyhq.com/boltlabs/u-1", stage="seed")], support.PROFILE)
        again = self.job("https://jobs.ashbyhq.com/boltlabs/u-1")
        again["company"]["investors"] = ["Sequoia Capital", "Accel"]
        stats = pipeline.ingest(conn, [again], support.PROFILE)
        self.assertEqual(stats["new"], 0)
        row = db.one(conn, db.JOB_SELECT)
        self.assertEqual(json.loads(row["investors"]), ["Accel", "Sequoia Capital"])
        self.assertEqual(row["stage"], "seed")
        self.assertIn("investors: Sequoia Capital (S), Accel (A)", json.loads(row["reasons"]))

    def test_scoring_reads_investors_and_stage(self):
        base = {"title": "Software Engineer", "company": "Bolt Labs", "location": "San Francisco", "source": "vc"}
        plain, _ = score_job(dict(base), support.PROFILE)
        backed, reasons = score_job(dict(base, investors=["Accel", "GV", "Felicis"], stage="series a"), support.PROFILE)
        self.assertGreater(backed - plain, 15)   # tier A money at a wanted stage is most of what one posting can show
        self.assertIn("investors: Accel (A), Felicis (B, counts as C), GV (B, counts as C)", reasons)
        self.assertIn("stage: series a", reasons)
        acquired, reasons = score_job(dict(base, investors=["Accel"], stage="acquisition"), support.PROFILE)
        self.assertLess(acquired, plain)         # investors stop counting once a company has exited
        self.assertIn("public or acquired company", reasons)
        self.assertFalse([r for r in reasons if r.startswith("investors:")])
        early, _ = score_job(dict(base, investors=["Sequoia Capital"]), support.PROFILE)
        for late in ({"stage": "series e"}, {"team_size": 20000}):
            score, reasons = score_job(dict(base, investors=["Sequoia Capital"], **late), support.PROFILE)
            self.assertLess(score, early - 3, late)
        growth, _ = score_job(dict(base, investors=["Sequoia Capital"], stage="growth", team_size=75), support.PROFILE)
        self.assertGreaterEqual(growth, early)       # 'growth' says nothing about how late it is, so it costs nothing

    def test_the_profile_decides_which_stages_earn_the_bonus(self):
        base = {"title": "Software Engineer", "company": "Bolt Labs", "location": "San Francisco", "source": "vc"}
        wants_b = dict(support.PROFILE, targets=dict(support.PROFILE["targets"], stages=["Seed", "Series-B"]))
        series_b, reasons = score_job(dict(base, stage="series_b"), wants_b)
        self.assertIn("stage: series b", reasons)
        series_c, reasons = score_job(dict(base, stage="series c"), wants_b)
        self.assertIn("stage: series c (later than you want)", reasons)
        self.assertGreater(series_b, series_c)
        wants_c = dict(support.PROFILE, targets=dict(support.PROFILE["targets"], stages=["Series C"]))
        self.assertGreater(score_job(dict(base, stage="series c"), wants_c)[0], series_c)
        _, reasons = score_job(dict(base, stage="growth"), wants_b)
        self.assertFalse([r for r in reasons if r.startswith("stage:")])

    def test_good_matches_put_their_company_board_on_the_watchlist(self):
        conn = support.fresh_db()
        pipeline.ingest(conn, [
            self.job("https://jobs.ashbyhq.com/boltlabs/u-1"),
            self.job("https://boards.greenhouse.io/bigco/jobs/7", company="Big Co", stage="ipo"),
            self.job("https://jobs.lever.co/gone/x-1", company="Gone Inc"),
            self.job("https://plain.example/careers/3", company="Plain Site"),
        ], support.PROFILE)
        db.kv_set(conn, "boards_removed", json.dumps(["lever:gone"]))
        added = pipeline.auto_watch(conn, support.PROFILE)
        self.assertEqual(added, ["Bolt Labs"])
        board = db.one(conn, "SELECT * FROM boards")
        self.assertEqual((board["ats"], board["token"], board["origin"], board["enabled"]), ("ashby", "boltlabs", "vc", 1))
        self.assertEqual(pipeline.auto_watch(conn, support.PROFILE), [])  # nothing to add twice

    def test_scan_stamps_boards_and_reports_failures(self):
        conn = support.fresh_db()
        conn.execute("INSERT INTO vc_boards (platform, host, board_id, name) VALUES ('getro', 'jobs.accel.example', '8672', 'Accel')")
        conn.execute("INSERT INTO vc_boards (platform, host, board_id, name) VALUES ('getro', 'down.example', '1', 'Down')")
        conn.commit()

        def answer(url, method, params, body):
            if urlsplit(url).netloc == "down.example":
                return 500, "", []
            if "boards-api.greenhouse.io" in url:
                return 200, json.dumps({"id": 42, "title": "Software Engineer, New Grad", "content": "Go and Python",
                                        "absolute_url": "https://boards.greenhouse.io/acme/jobs/42"}), []
            return 200, getro_html([getro_row(1, "Software Engineer, New Grad", "https://boards.greenhouse.io/acme/jobs/42")]), []
        self.serve(answer)
        results = pipeline.scan(conn, support.PROFILE, ["vc"])
        stats = results["vc"]
        self.assertEqual((stats["seen"], stats["new"]), (1, 1))
        self.assertEqual(len(stats["failed"]), 1)
        self.assertEqual(stats["watched"], ["Acme"])
        row = db.one(conn, db.JOB_SELECT)
        self.assertEqual(row["uid"], "greenhouse:acme:42")
        self.assertEqual(row["description"], "Go and Python")  # fetched from the company's own board
        stamped = db.rows(conn, "SELECT name, last_count FROM vc_boards ORDER BY name")
        self.assertEqual([(b["name"], b["last_count"]) for b in stamped], [("Accel", 1), ("Down", None)])

    def test_no_boards_is_a_hint_not_an_error(self):
        conn = support.fresh_db()
        self.assertEqual(pipeline.scan(conn, support.PROFILE, ["vc"])["vc"]["seen"], 0)


if __name__ == "__main__":
    unittest.main()
