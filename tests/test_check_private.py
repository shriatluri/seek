"""The check that runs before a push: it must find what is personal and never repeat it."""
import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_a_private_file_added_by_force_is_found(self):
        def git(*args):
            subprocess.run(["git", *args], cwd=str(self.root), check=True)
        (self.root / ".gitignore").write_text("profile.json\n", encoding="utf-8")
        git("init", "-q")
        git("add", ".gitignore")
        self.assertEqual(check_private.ignored(self.root), [])
        git("add", "-f", "profile.json")
        self.assertEqual([line.split(":")[0] for line in check_private.ignored(self.root)], ["profile.json"])

    def test_keys_phone_numbers_and_the_committer_are_looked_at(self):
        text = "key = ghp_" + "a" * 36 + "\ncall 212-" + "867-5309\ncall 212-555-0100, id 2027-01-01, 1.3.0"
        ours = "1+j@users.noreply.github.com"
        problems = check_private.check({"a.md": text}, [("d" * 40, f"{ours} j@mail.example", "x"), ("e" * 40, f"{ours} {ours}", "x")], {})
        self.assertEqual([line.split(": ")[0] for line in problems], ["a.md:1", "a.md:2", "commit dddddddd"])

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_what_a_commit_added_counts_after_it_was_taken_out(self):
        def git(*args):
            subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@users.noreply.github.com", *args], cwd=str(self.root), check=True)
        git("init", "-q")
        for text in ("Jordan Testcase", "nobody"):
            (self.root / "a.md").write_text(text + "\n", encoding="utf-8")
            git("add", "a.md")
            git("commit", "-q", "-m", "x")
        with mock.patch.object(check_private, "ROOT", self.root):
            self.assertIn("Jordan Testcase", check_private.added()["unpushed change to a.md"])

    def test_an_ordinary_change_passes(self):
        self.assertEqual(check_private.check({"README.md": "Works at Uber. Path: ~/.seek, /Users/you/x"},
                                             [("c" * 40, "1+j@users.noreply.github.com", "Fix a typo")],
                                             check_private.private(self.root)), [])


if __name__ == "__main__":
    unittest.main()
