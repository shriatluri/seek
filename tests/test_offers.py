"""Offers in hand: kept whole, kept private, and every part of them optional."""
import contextlib
import http.client
import io
import json
import os
import stat
import tempfile
import threading
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from tests import support
from seek import cli, db, offers, ui

PDF = b"%PDF-1.7\nan offer letter"


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = mock.patch.dict(os.environ, {"SEEK_DATA": folder.name, "SEEK_PROFILE": folder.name + "/profile.json"})
        env.start()
        self.addCleanup(env.stop)
        self.folder = Path(folder.name)
        self.conn = db.connect()
        self.addCleanup(self.conn.close)

    def letters(self):
        return list((self.folder / "offers").glob("*"))


class Keeping(Case):
    def test_every_field_is_optional(self):
        for fields in ({"company": "Acme"}, {"base": 150000}, {"notes": "by phone"}):
            offer = offers.get(self.conn, offers.save(self.conn, None, fields))
            self.assertEqual({key: offer[key] for key in fields}, fields)
            self.assertEqual(offer["status"], "open")
        offers.text(offers.every(self.conn))

    def test_amounts_and_dates_are_understood_or_refused(self):
        made = offers.save(self.conn, None, {"base": "$185,000", "bonus": "20k", "equity_value": "1.2M", "start_date": "2027-06"})
        offer = offers.get(self.conn, made)
        self.assertEqual((offer["base"], offer["bonus"], offer["equity_value"], offer["start_date"]), (185000, 20000, 1200000, "2027-06"))
        for bad in ({"base": "a lot"}, {"base": -1}, {"base": True}, {"base": float("nan")}, {"deadline": "2027-02-30"},
                    {"deadline": "2027-06"}, {"status": "maybe"}, {"status": ""}, {"salary": 1}, {"company": 5}, {"currency": "dollars"},
                    {"equity_years": 0}, {}):
            with self.assertRaises(ValueError, msg=str(bad)):
                offers.save(self.conn, made, dict(bad, **({"role": "changed"} if bad else {})))
        self.assertEqual(offers.get(self.conn, made), offer)       # all or nothing

    def test_an_empty_value_clears_a_field(self):
        made = offers.save(self.conn, None, {"base": 1000, "company": "Acme"})
        offers.save(self.conn, made, {"base": ""})
        self.assertIsNone(offers.get(self.conn, made)["base"])

    def test_a_first_year_counts_an_even_share_of_the_equity(self):
        offer = {"base": 150000, "bonus": 10000, "sign_on": 20000, "equity_value": 200000, "equity_years": 4}
        self.assertEqual(offers.first_year(offer), 230000)
        self.assertEqual(offers.first_year(dict(offer, equity_years=None)), 180000)
        self.assertIsNone(offers.first_year(dict(offer, base=None)))

    def test_the_next_to_decide_on_comes_first(self):
        near, far = (date.today() + timedelta(days=n) for n in (3, 30))
        ids = [offers.save(self.conn, None, fields) for fields in (
            {"company": "gone", "status": "declined", "deadline": str(near)}, {"company": "whenever"}, {"deadline": str(far)}, {"deadline": str(near)})]
        found = offers.every(self.conn)
        self.assertEqual([o["id"] for o in found], [ids[3], ids[2], ids[1], ids[0]])
        self.assertEqual([o["days_left"] for o in found], [3, 30, None, None])


class Letters(Case):
    def test_a_letter_waits_until_it_is_read(self):
        made = offers.add_letter(self.conn, "C:\\docs\\Offer \x07letter.pdf", PDF)
        offer = offers.get(self.conn, made)
        self.assertEqual((offer["letter_name"], offer["read_at"]), ("Offer letter.pdf", None))
        self.assertEqual(Path(offer["letter_path"]).read_bytes(), PDF)
        self.assertEqual(stat.S_IMODE(os.stat(offer["letter_path"]).st_mode), 0o600)
        self.assertEqual(offers.add_letter(self.conn, "again.pdf", PDF), made)
        self.assertEqual(len(self.letters()), 1)
        offers.save(self.conn, made, {"company": "Acme"})
        self.assertIsNotNone(offers.get(self.conn, made)["read_at"])

    def test_its_name_never_decides_where_it_goes(self):
        offers.add_letter(self.conn, "../../outside.pdf", PDF)
        self.assertEqual([p.parent for p in self.letters()], [self.folder / "offers"])
        self.assertEqual([p.name for p in self.folder.parent.glob("outside*")], [])

    def test_something_else_is_refused(self):
        for data in (b"", b"<html>", b"PK\x03\x04", b"%PDF-" + b"x" * offers.MAX_LETTER):
            with self.assertRaises(ValueError):
                offers.add_letter(self.conn, "offer.pdf", data)
        self.assertEqual((offers.every(self.conn), self.letters()), ([], []))

    def test_removing_deletes_only_the_copy(self):
        original = self.folder / "mine.pdf"
        original.write_bytes(PDF)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["offer", "add", str(original)]), 0)
            self.assertEqual(cli.main(["offer", "remove", "1"]), 0)
        self.assertEqual((offers.every(self.conn), self.letters(), original.is_file()), ([], [], True))


class Command(Case):
    def run_(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["offer", *args, "--json"]), 0)
        return json.loads(out.getvalue())

    def test_from_nothing_to_a_recorded_offer(self):
        self.assertEqual(self.run_(), [])
        terms = self.folder / "terms.json"
        terms.write_text(json.dumps({"company": "Acme", "base": 150000}))
        made = self.run_("save", "new", str(terms))
        self.assertEqual(self.run_("set", str(made["id"]), "bonus", "10k")["first_year"], 160000)
        self.assertEqual(len(self.run_()), 1)

    def test_a_mistake_says_what_to_do(self):
        for args, says in ((["save", "1"], "usage"), (["set", "x", "base", "1"], "seek offer"), (["remove", "9"], "no offer #9"),
                           (["add", "/nowhere.pdf"], "Nothing changed")):
            with self.assertRaisesRegex(SystemExit, says):
                cli.main(["offer", *args])


if __name__ == "__main__":
    unittest.main()
