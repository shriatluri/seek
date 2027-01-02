"""The local page: what it is given, what it may change, and what the server refuses."""
import http.client
import json
import re
import threading
import unittest
from unittest import mock

from tests import support
from tests.support import PROFILE_WITH_EMAIL as PROFILE, seed
from seek import autostart, db, live, ui

class StateTests(unittest.TestCase):
    def setUp(self):
        self.conn = support.fresh_db()
        self.ids = seed(self.conn)

    def state(self):
        return ui.state(self.conn, PROFILE, PROFILE)

    def test_matches_hold_only_unreviewed_postings_at_or_above_the_floor(self):
        state = self.state()
        self.assertEqual([j["id"] for j in state["matches"]], [self.ids["strong"]])
        self.assertEqual(state["matches_total"], 1)
        self.assertEqual(state["matches"][0]["reasons"], ["role: backend"])
        self.assertNotIn("description", state["matches"][0])

    def test_a_posting_with_a_draft_is_in_the_pipeline_with_its_people(self):
        state = self.state()
        self.assertEqual([j["id"] for j in state["pipeline"]], [self.ids["strong"]])
        person = state["pipeline"][0]["people"][0]
        self.assertEqual(person["email"], "jane@acme.com")
        self.assertEqual(person["status_label"], "pattern, domain accepts all")
        self.assertEqual(state["outreach"][0]["status"], "drafted")
        self.assertEqual(state["outreach"][0]["body"], "Hi Jane,\n\nA draft.")

    def test_what_is_true_of_a_company_is_sent_once_and_without_its_evidence(self):
        job = dict(db.get_job(self.conn, self.ids["strong"]), stage="seed", reasons=json.dumps(["role: backend", "investors: X (S)"]),
                   assessment=json.dumps({"score": 70, "coverage": 0.5, "verdict": "Good.", "assessed_on": "2027-01-01", "parts": [
                       {"key": "talent", "label": "Talent", "score": 80, "weight": 1, "evidence": [{"text": "a fact"}]},
                       {"key": "pmf", "label": "Product-market fit", "score": None, "weight": 1, "evidence": []}]}))
        brief, full = ui._company_view(job), ui._company_view(job, full=True)
        self.assertEqual(brief["why"], ["investors: X (S)"])
        self.assertEqual(ui._job_view(job)["reasons"], ["role: backend"])
        self.assertEqual([p["score"] for p in brief["assessment"]["parts"]], [80, None])
        self.assertNotIn("a fact", json.dumps(brief))
        self.assertIn("a fact", json.dumps(full))
        for broken in (None, "", "not json", "[1]"):
            self.assertIsNone(ui._company_view(dict(job, assessment=broken))["assessment"])
        state = self.state()
        self.assertEqual(state["companies"][state["matches"][0]["company_id"]]["name"], "Acme")

    def test_the_profile_is_shown_without_the_email_address(self):
        state = self.state()
        self.assertEqual(state["profile"]["name"], "Test Person")
        self.assertNotIn("email", state["profile"])
        self.assertNotIn("me@example.com", json.dumps(state))
        self.assertIn("complete", state["profile_check"])


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.conn = support.fresh_db()
        self.ids = seed(self.conn)

    def job(self, key):
        return db.get_job(self.conn, self.ids[key])

    def test_status_change_and_note(self):
        ui.apply(self.conn, {"kind": "status", "job": self.ids["strong"], "status": "applied", "note": "via  the site"})
        job = self.job("strong")
        self.assertEqual(job["status"], "applied")
        self.assertTrue(job["notes"].endswith(": via the site"))

    def test_sent_sets_a_follow_up_and_moves_the_posting(self):
        message = ui.apply(self.conn, {"kind": "outreach", "job": self.ids["strong"], "person": self.ids["jane"],
                                       "status": "sent", "channel": "email"})
        self.assertIn("Follow-up due", message["message"])
        row = db.one(self.conn, "SELECT * FROM outreach WHERE person_id = ?", (self.ids["jane"],))
        self.assertEqual(row["status"], "sent")
        self.assertTrue(row["follow_up_on"])
        self.assertEqual(row["body"], "Hi Jane,\n\nA draft.")
        self.assertEqual(self.job("strong")["status"], "reached")

    def test_an_email_bounce_marks_the_address_invalid_and_a_linkedin_one_does_not(self):
        base = {"kind": "outreach", "job": self.ids["strong"], "person": self.ids["jane"], "status": "bounced"}
        ui.apply(self.conn, dict(base, channel="linkedin"))
        status = lambda: db.one(self.conn, "SELECT email_status FROM people WHERE id = ?", (self.ids["jane"],))["email_status"]
        self.assertEqual(status(), "accept_all")
        ui.apply(self.conn, dict(base, channel="email"))
        self.assertEqual(status(), "invalid")

    def test_requests_that_make_no_sense_are_refused_and_change_nothing(self):
        strong, jane, sam = self.ids["strong"], self.ids["jane"], self.ids["sam"]
        bad = [
            "shortlisted",
            {"kind": "status", "job": 9999, "status": "applied"},
            {"kind": "status", "job": True, "status": "applied"},
            {"kind": "status", "job": str(strong), "status": "applied"},
            {"kind": "status", "job": strong, "status": "hired"},
            {"kind": "status", "job": strong, "status": "applied", "note": 5},
            {"kind": "outreach", "job": strong, "person": sam, "status": "sent"},
            {"kind": "outreach", "job": strong, "person": jane, "status": "drafted"},
            {"kind": "outreach", "job": strong, "person": jane, "status": "sent", "channel": "fax"},
            {"kind": "outreach", "job": strong, "person": jane, "status": "sent", "follow_up_days": 400},
            {"kind": "send_email", "job": strong},
        ]
        for action in bad:
            with self.assertRaises(ValueError, msg=str(action)):
                ui.apply(self.conn, action)
        self.assertEqual(self.job("strong")["status"], "new")
        self.assertEqual(db.one(self.conn, "SELECT status FROM outreach")["status"], "drafted")


class TourAndSettings(unittest.TestCase):
    def setUp(self):
        self.conn = support.fresh_db()
        seed(self.conn)
        db.kv_set(self.conn, "last_scan", "2027-01-01T00:00:00Z")

    def state(self, **more):
        return ui.state(self.conn, PROFILE, PROFILE, **more)

    def test_the_tour_is_offered_once_on_the_first_dashboard(self):
        self.assertTrue(self.state()["tour"])
        self.assertIn("Settings", ui.apply(self.conn, {"kind": "tour_seen"})["message"])
        self.assertFalse(self.state()["tour"])

    def test_it_waits_for_setup_and_stays_out_of_a_demo_and_a_snapshot(self):
        self.assertFalse(self.state(full=True)["tour"])
        with mock.patch.object(ui, "_setup", lambda *args: {"say": "", "lacks": []}):
            self.assertFalse(self.state()["tour"])
        db.kv_set(self.conn, "demo", "1")
        self.assertFalse(self.state()["tour"])

    def test_a_snapshot_does_not_say_where_the_data_is(self):
        self.assertIsNone(self.state(full=True)["settings"])
        self.assertTrue(self.state()["settings"]["data_dir"])

    def test_starting_at_login_is_turned_on_and_off_from_the_page(self):
        done = []
        with mock.patch.object(autostart, "turn_on", lambda: done.append("on")), \
                mock.patch.object(autostart, "turn_off", lambda: done.append("off")):
            ui.apply(self.conn, {"kind": "autostart", "on": True})
            ui.apply(self.conn, {"kind": "autostart", "on": False})
            for bad in (None, 1, "true"):
                with self.assertRaises(ValueError):
                    ui.apply(self.conn, {"kind": "autostart", "on": bad})
        self.assertEqual(done, ["on", "off"])

    def test_it_says_when_another_copy_of_seek_is_the_one_that_starts(self):
        for command, other in ((str(live.COMMAND), None), ("/elsewhere/bin/seek", "/elsewhere/bin/seek")):
            with mock.patch.object(autostart, "status", lambda: {"on": True, "command": command, "blocked": False}):
                self.assertEqual(self.state()["settings"]["autostart"]["other"], other)


class PageTests(unittest.TestCase):
    def test_text_from_a_posting_cannot_close_the_script_block(self):
        hostile = "</script><img src=x onerror=alert(1)><!--"
        text = ui.page({"live": False, "state": {"matches": [{"title": hostile}]}})
        self.assertNotIn(hostile, text)
        self.assertNotIn("<img src=x", text)
        self.assertEqual(text.count("</script>"), 2)   # the theme, then the page; none from the data
        start = text.index("const BOOT = ") + len("const BOOT = ")
        boot = json.loads(text[start:text.index(";\n", start)])
        self.assertEqual(boot["state"]["matches"][0]["title"], hostile)

    def test_an_export_carries_its_own_policy_and_a_served_page_its_nonce(self):
        exported = ui.page({"live": False, "state": {}})
        self.assertIn("Content-Security-Policy", exported)
        self.assertNotIn("__NONCE__", exported)
        self.assertNotIn("__POLICY__", exported)
        served = ui.page({"live": True, "token": "t", "state": {}}, "abc123")
        self.assertEqual(served.count('<script nonce="abc123">'), 2)
        self.assertEqual(served.count("<script"), 2)
        self.assertNotIn("http-equiv", served)

    def test_the_page_carries_its_typefaces_and_names_no_outside_file(self):
        text = ui.page({"live": True, "token": "t", "state": {}}, "abc123")
        self.assertNotIn("__FONTS__", text)
        self.assertEqual(text.count("@font-face"), len(ui.FONTS))
        for outside in ('src="http', "url(http", "@import", '<link rel="stylesheet"'):
            self.assertNotIn(outside, text)

    def test_both_themes_define_the_same_colors(self):
        css = ui.TEMPLATE.read_text(encoding="utf-8")
        names = lambda block: set(re.findall(r"(--[a-z0-9-]+):", block))
        light = css.split(":root {", 1)[1].split("}", 1)[0]
        system = css.split(':root:not([data-theme="light"]) {', 1)[1].split("}", 1)[0]
        chosen = css.split(':root[data-theme="dark"] {', 1)[1].split("}", 1)[0]
        self.assertEqual(names(light), names(system))
        self.assertEqual("".join(system.split()), "".join(chosen.split()))


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.conn = support.fresh_db()
        self.ids = seed(self.conn)
        path = self.conn.execute("PRAGMA database_list").fetchone()[2]
        self.server, self.url = ui.make_server(0, db_path=path)
        self.port = self.server.server_address[1]
        self.token = self.server.RequestHandlerClass.token
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=None):
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(link.close)
        payload = None if body is None else json.dumps(body).encode("utf-8")
        link.request(method, path, body=payload, headers=dict(headers or {}))
        response = link.getresponse()
        return response, response.read().decode("utf-8")

    def post(self, body, **headers):
        base = {"Content-Type": "application/json", "X-Seek-Token": self.token}
        base.update(headers)
        response, text = self.request("POST", "/api/action", body, {k: v for k, v in base.items() if v is not None})
        return response.status, json.loads(text)

    def test_it_listens_on_the_loopback_address_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_it_starts_without_asking_for_a_name(self):
        asked = AssertionError("a name lookup can take longer than anyone waits for the page")
        with mock.patch("socket.getfqdn", side_effect=asked), mock.patch("socket.gethostbyaddr", side_effect=asked):
            server, _ = ui.make_server(0)
        server.server_close()

    def test_the_page_is_served_with_a_policy_that_matches_its_script(self):
        response, text = self.request("GET", "/")
        self.assertEqual(response.status, 200)
        policy = response.getheader("Content-Security-Policy")
        nonce = policy.split("'nonce-", 1)[1].split("'", 1)[0]
        self.assertIn(f'<script nonce="{nonce}">', text)
        self.assertIn(self.token, text)
        self.assertEqual(response.getheader("Cache-Control"), "no-store")

    def test_a_request_for_another_host_name_is_refused(self):
        for method, path in (("GET", "/"), ("GET", "/api/state"), ("POST", "/api/action")):
            response, text = self.request(method, path, headers={"Host": "attacker.example"})
            self.assertEqual(response.status, 403, path)
            self.assertNotIn(self.token, text)
            self.assertNotIn("Jane", text)

    def test_one_posting_and_one_company_can_be_opened(self):
        response, text = self.request("GET", f"/api/job?id={self.ids['strong']}")
        data = json.loads(text)
        self.assertEqual(response.status, 200)
        self.assertEqual(data["job"]["people"][0]["full_name"], "Jane Doe")
        self.assertIn("description", data["job"])
        response, text = self.request("GET", f"/api/company?id={data['job']['company_id']}")
        self.assertEqual([j["id"] for j in json.loads(text)["jobs"]], [self.ids["strong"]])
        for path, code in (("/api/job?id=99999", 404), ("/api/company?id=99999", 404), ("/api/job?id=1%20or%201", 400),
                           ("/api/job?id=-1", 400), ("/api/job", 400), ("/api/job?id=" + "9" * 40, 400)):
            response, text = self.request("GET", path)
            self.assertEqual(response.status, code, path)
            self.assertFalse(json.loads(text)["ok"])
        response, text = self.request("GET", f"/api/job?id={self.ids['strong']}", headers={"Host": "attacker.example"})
        self.assertEqual(response.status, 403)
        self.assertNotIn("Jane", text)

    def test_a_change_needs_the_token_from_the_page(self):
        action = {"kind": "status", "job": self.ids["strong"], "status": "applied"}
        for headers in ({"X-Seek-Token": None}, {"X-Seek-Token": "wrong"}, {"Origin": "https://attacker.example"}):
            status, data = self.post(action, **headers)
            self.assertEqual(status, 403)
            self.assertFalse(data["ok"])
        self.assertEqual(db.get_job(self.conn, self.ids["strong"])["status"], "new")

    def test_a_change_with_the_token_is_saved_and_the_new_state_comes_back(self):
        status, data = self.post({"kind": "status", "job": self.ids["strong"], "status": "applied"},
                                 Origin=f"http://127.0.0.1:{self.port}")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["state"]["matches"], [])
        self.assertEqual(data["state"]["pipeline"][0]["status"], "applied")
        self.assertEqual(db.get_job(self.conn, self.ids["strong"])["status"], "applied")

    def test_a_bad_request_gets_a_reason_and_saves_nothing(self):
        status, data = self.post({"kind": "status", "job": self.ids["strong"], "status": "hired"})
        self.assertEqual(status, 400)
        self.assertIn("not a status", data["error"])
        status, data = self.post({"kind": "outreach", "job": self.ids["strong"], "person": self.ids["sam"], "status": "sent"})
        self.assertEqual(status, 400)
        self.assertIn("is not at Acme", data["error"])


if __name__ == "__main__":
    unittest.main()
