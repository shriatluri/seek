"""The check that runs before a push: it must find what is personal and never repeat it."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from tests import support  # noqa: F401 - isolates the environment
from scripts import check_private

PROFILE = {"name": "Jordan Testcase", "email": "jordan@mail.example", "links": {"github": "https://github.com/jordan",
           "site": "https://www.jordan.example/"}, "experience": [{"company": "Uber", "title": "Software Engineering Intern", "highlights": [
               {"text": "Cut the nightly job from six hours to fifty minutes"}]}], "targets": {"roles": ["forward deployed engineer, infrastructure"]}}


class Check(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "profile.json").write_text(json.dumps(PROFILE), encoding="utf-8")

    def test_it_knows_what_is_personal_and_what_is_anyones(self):
        known = check_private.private(self.root)
        self.assertEqual(sorted(known), ["cut the nightly job from six hours to fifty minutes", "jordan testcase",
                                         "jordan.example", "jordan@mail.example"])

    def test_the_words_of_an_offer_count_too(self):
        (self.root / "data").mkdir()
        with sqlite3.connect(str(self.root / "data" / "seek.db")) as conn:
            conn.execute("CREATE TABLE offers (company TEXT, notes TEXT, base REAL)")
            conn.execute("INSERT INTO offers VALUES ('Acme', 'They will match a higher offer if asked', 1)")
        self.assertIn("they will match a higher offer if asked", check_private.private(self.root))

    def test_it_says_where_without_saying_what(self):
        known = check_private.private(self.root)
        problems = check_private.check(
            {"README.md": "Hi\nwrite to Jordan@mail.example", "data/seek.db": "", "notes.md": "see /Users/" + "jordan/seek"},
            [("a" * 40, "jordan@mail.example", "Fix"), ("b" * 40, "1+j@users.noreply.github.com", "For Jordan Testcase")], known)
        self.assertEqual(len(problems), 5)
        self.assertIn("README.md:2: has your profile, email", problems)
        self.assertNotIn("jordan", " ".join(problems).lower())

    def test_an_ordinary_change_passes(self):
        self.assertEqual(check_private.check({"README.md": "Works at Uber. Path: ~/.seek, /Users/you/x"},
                                             [("c" * 40, "1+j@users.noreply.github.com", "Fix a typo")],
                                             check_private.private(self.root)), [])


if __name__ == "__main__":
    unittest.main()
