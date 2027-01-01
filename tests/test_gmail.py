"""Linking a Gmail account and sending from the page, against a stand-in for Google."""
import base64
import email
import json
import os
import stat
import time
import unittest
import urllib.parse

from tests import support
from tests.support import PROFILE_WITH_EMAIL as PROFILE, seed
from seek import db, gmail, http, sending, ui


def id_token(address):
    part = base64.urlsafe_b64encode(json.dumps({"email": address}).encode()).rstrip(b"=").decode()
    return f"header.{part}.signature"


class FakeGoogle:
    """Answers the three calls seek makes, and remembers them."""

    def __init__(self):
        self.calls = []
        self.scope = "openid https://www.googleapis.com/auth/userinfo.email " + gmail.SEND_SCOPE
        self.send_status = 200
        self.token_status = 200

    def __call__(self, url, method="GET", headers=None, json_body=None, form=None, **kwargs):
        self.calls.append({"url": url, "headers": headers or {}, "json": json_body, "form": form, "kwargs": kwargs})
        if url == gmail.TOKEN_URL:
            if self.token_status != 200:
                return http.Response(self.token_status, json.dumps({"error": "invalid_grant"}), url)
            body = {"access_token": f"access-{len(self.calls)}", "expires_in": 3600, "scope": self.scope}
            if form["grant_type"] == "authorization_code":
                body.update(refresh_token="refresh-1", id_token=id_token("me@example.com"))
            return http.Response(200, json.dumps(body), url)
        if url == gmail.SEND_URL:
            if self.send_status != 200:
                return http.Response(self.send_status, json.dumps({"error": {"message": "Insufficient Permission"}}), url)
            return http.Response(200, json.dumps({"id": "msg-1"}), url)
        if url == gmail.REVOKE_URL:
            return http.Response(200, "{}", url)
        raise AssertionError(f"unexpected call to {url}")

    def sent(self):
        return [c for c in self.calls if c["url"] == gmail.SEND_URL]


class GmailCase(unittest.TestCase):
    def setUp(self):
        self.google = FakeGoogle()
        self._fetch = http.fetch
        http.fetch = self.google
        os.environ["SEEK_GOOGLE_CLIENT_ID"] = "client-id"
        os.environ["SEEK_GOOGLE_CLIENT_SECRET"] = "client-secret"
        self.addCleanup(self._restore)
        self._forget()

    def _forget(self):
        try:
            gmail.token_path().unlink()
        except OSError:
            pass

    def _restore(self):
        http.fetch = self._fetch
        os.environ.pop("SEEK_GOOGLE_CLIENT_ID", None)
        os.environ.pop("SEEK_GOOGLE_CLIENT_SECRET", None)
        self._forget()

    def link(self):
        url = gmail.begin("http://127.0.0.1:8765")
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        return gmail.finish(query["state"][0], "the-code"), query


class LinkTests(GmailCase):
    def test_nothing_is_offered_without_a_client(self):
        os.environ.pop("SEEK_GOOGLE_CLIENT_ID")
        self.assertEqual(gmail.status(), {"configured": False, "linked": False, "address": None})
        with self.assertRaises(gmail.MailError):
            gmail.begin("http://127.0.0.1:8765")

    def test_the_request_asks_only_to_send_and_to_know_the_address(self):
        url = gmail.begin("http://127.0.0.1:8765")
        self.assertTrue(url.startswith(gmail.AUTH_URL + "?"))
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        self.assertEqual(query["scope"][0].split(), ["openid", "email", "https://www.googleapis.com/auth/gmail.send"])
        self.assertEqual(query["redirect_uri"], ["http://127.0.0.1:8765"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["access_type"], ["offline"])
        self.assertEqual(self.google.calls, [])

    def test_linking_stores_the_tokens_for_the_owner_only(self):
        address, query = self.link()
        self.assertEqual(address, "me@example.com")
        self.assertEqual(gmail.status(), {"configured": True, "linked": True, "address": "me@example.com"})
        self.assertEqual(stat.S_IMODE(os.stat(gmail.token_path()).st_mode), 0o600)
        form = self.google.calls[0]["form"]
        self.assertEqual(form["code"], "the-code")
        self.assertEqual(form["redirect_uri"], "http://127.0.0.1:8765")
        digest = base64.urlsafe_b64encode(__import__("hashlib").sha256(form["code_verifier"].encode()).digest())
        self.assertEqual(digest.rstrip(b"=").decode(), query["code_challenge"][0])
        self.assertNotIn("refresh-1", json.dumps(gmail.status()))

    def test_a_state_works_once_and_an_unknown_one_never(self):
        _, query = self.link()
        for state in (query["state"][0], "made-up", ""):
            with self.assertRaises(gmail.MailError):
                gmail.finish(state, "the-code")
        self.assertEqual(len(self.google.calls), 1)

    def test_a_link_without_permission_to_send_is_not_kept(self):
        self.google.scope = "openid https://www.googleapis.com/auth/userinfo.email"
        with self.assertRaises(gmail.MailError):
            self.link()
        self.assertFalse(gmail.status()["linked"])

    def test_unlink_forgets_the_tokens_and_asks_google_to_revoke(self):
        self.link()
        gmail.unlink()
        self.assertFalse(gmail.status()["linked"])
        self.assertEqual(self.google.calls[-1]["url"], gmail.REVOKE_URL)
        self.assertEqual(self.google.calls[-1]["form"], {"token": "refresh-1"})


class SendTests(GmailCase):
    def test_one_message_goes_out_as_written_and_is_not_retried(self):
        self.link()
        self.assertEqual(gmail.send("jane@acme.com", "Backend role", "Hi Jane,\n\nHello — from me.", "Test Person"), "msg-1")
        call = self.google.sent()[0]
        self.assertEqual(call["headers"]["Authorization"], "Bearer access-1")
        self.assertEqual(call["kwargs"]["retries"], 0)
        raw = call["json"]["raw"]
        message = email.message_from_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)), policy=email.policy.default)
        self.assertEqual(message["To"], "jane@acme.com")
        self.assertEqual(message["From"], "Test Person <me@example.com>")
        self.assertEqual(message["Subject"], "Backend role")
        self.assertEqual(message.get_content().strip(), "Hi Jane,\n\nHello — from me.")

    def test_an_expired_token_is_refreshed_first(self):
        self.link()
        stored = json.loads(gmail.token_path().read_text())
        stored["expires_at"] = time.time() - 5
        gmail.token_path().write_text(json.dumps(stored))
        gmail.send("jane@acme.com", "s", "a message body")
        self.assertEqual(self.google.calls[1]["form"]["grant_type"], "refresh_token")
        self.assertEqual(self.google.sent()[0]["headers"]["Authorization"], "Bearer access-2")

    def test_a_dead_link_says_to_connect_again(self):
        self.link()
        stored = json.loads(gmail.token_path().read_text())
        gmail.token_path().write_text(json.dumps(dict(stored, expires_at=0)))
        self.google.token_status = 400
        with self.assertRaisesRegex(gmail.MailError, "Connect Gmail again"):
            gmail.send("jane@acme.com", "s", "a message body")
        self.assertEqual(self.google.sent(), [])

    def test_a_refusal_from_gmail_is_reported(self):
        self.link()
        self.google.send_status = 403
        with self.assertRaisesRegex(gmail.MailError, "Insufficient Permission"):
            gmail.send("jane@acme.com", "s", "a message body")

    def test_a_line_break_cannot_add_a_header(self):
        self.link()
        for to, subject in (("jane@acme.com", "Hi\nBcc: other@example.com"), ("jane@acme.com\nBcc: x@example.com", "Hi")):
            with self.assertRaises(ValueError):
                gmail.send(to, subject, "a message body")
        self.assertEqual(self.google.sent(), [])

    def test_not_linked_means_no_call_at_all(self):
        with self.assertRaises(gmail.MailError):
            gmail.send("jane@acme.com", "s", "a message body")
        self.assertEqual(self.google.calls, [])


class PageSendTests(GmailCase):
    BODY = "Hi Jane,\n\nI rewrote this one myself and it is long enough."

    def setUp(self):
        super().setUp()
        self.conn = support.fresh_db()
        self.ids = seed(self.conn)

    def action(self, **changes):
        base = {"kind": "send", "job": self.ids["strong"], "person": self.ids["jane"], "to": "jane@acme.com",
                "subject": "Backend Engineer at Acme", "body": self.BODY}
        base.update(changes)
        return base

    def row(self):
        return db.one(self.conn, "SELECT * FROM outreach WHERE person_id = ?", (self.ids["jane"],))

    def refused(self, pattern, **changes):
        with self.assertRaisesRegex(sending.Refused, pattern):
            ui.apply(self.conn, self.action(**changes), sender_name="Test Person")
        self.assertEqual(self.google.sent(), [])
        self.assertEqual(self.row()["status"], "drafted")

    def test_send_goes_out_once_and_is_recorded(self):
        self.link()
        result = ui.apply(self.conn, self.action(), sender_name="Test Person")
        self.assertIn("Sent to jane@acme.com", result["message"])
        row = self.row()
        self.assertEqual((row["status"], row["sent_via"], row["message_id"], row["body"]),
                         ("sent", "gmail", "msg-1", self.BODY))
        self.assertTrue(row["follow_up_on"] and row["sent_at"])
        self.assertEqual(db.get_job(self.conn, self.ids["strong"])["status"], "reached")
        state = ui.state(self.conn, PROFILE, PROFILE)
        self.assertEqual(state["mail"], {"configured": True, "linked": True, "address": "me@example.com",
                                         "sent_today": 1, "daily_cap": sending.DAILY_CAP})
        with self.assertRaisesRegex(sending.Refused, "already recorded"):
            ui.apply(self.conn, self.action(), sender_name="Test Person")
        self.assertEqual(len(self.google.sent()), 1)

    def test_it_will_not_send_without_a_link(self):
        self.refused("not connected")

    def test_it_will_not_send_to_an_address_other_than_the_one_confirmed(self):
        self.link()
        self.refused("address changed", to="someone@else.com")
        self.refused("address changed", to=None)

    def test_it_will_not_send_to_an_invalid_or_missing_address(self):
        self.link()
        self.conn.execute("UPDATE people SET email_status = 'invalid' WHERE id = ?", (self.ids["jane"],))
        self.refused("marked invalid")
        self.conn.execute("UPDATE people SET email = NULL, email_status = NULL WHERE id = ?", (self.ids["jane"],))
        self.refused("no address", to=None)

    def test_it_will_not_send_a_draft_with_a_placeholder_or_a_broken_subject(self):
        self.link()
        self.refused("placeholder", body="Hi Jane,\n\n[One sentence on what you did that matches this role.]")
        self.refused("one line", subject="Hi\nBcc: x@example.com")
        self.refused("one line", subject="  ")
        self.refused("between 20 and 20,000", body="Hi")

    def test_it_stops_at_the_daily_limit(self):
        self.link()
        os.environ["SEEK_SEND_DAILY_CAP"] = "0"
        self.addCleanup(os.environ.pop, "SEEK_SEND_DAILY_CAP", None)
        self.refused("limit of 0 messages")

    def test_a_failure_at_gmail_records_nothing(self):
        self.link()
        self.google.send_status = 403
        with self.assertRaisesRegex(sending.Refused, "did not send"):
            ui.apply(self.conn, self.action(), sender_name="Test Person")
        self.assertEqual(self.row()["status"], "drafted")
        self.assertEqual(db.get_job(self.conn, self.ids["strong"])["status"], "new")

    def test_an_edited_draft_is_saved_until_it_has_gone_out(self):
        result = ui.apply(self.conn, self.action(kind="draft"))
        self.assertIn("Nothing was sent", result["message"])
        self.assertEqual(self.row()["body"], self.BODY)
        self.assertEqual(self.google.calls, [])
        ui.apply(self.conn, {"kind": "outreach", "job": self.ids["strong"], "person": self.ids["jane"], "status": "sent"})
        with self.assertRaisesRegex(ValueError, "already gone out"):
            ui.apply(self.conn, self.action(kind="draft", body=self.BODY + " More."))

    def test_the_link_action_hands_back_googles_address_for_this_machine(self):
        result = ui.apply(self.conn, {"kind": "gmail_link"}, redirect_uri="http://127.0.0.1:9999")
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(result["go"]).query)
        self.assertEqual(query["redirect_uri"], ["http://127.0.0.1:9999"])


if __name__ == "__main__":
    unittest.main()
