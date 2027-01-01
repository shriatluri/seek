"""The demo plays through for every invented person, offline, in its own folder."""
import contextlib
import io
import os
import tempfile
import unittest
from unittest import mock

from tests import support  # noqa: F401  (blocks the network)
from seek import db, demo, install, ui


class Demo(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = mock.patch.dict(os.environ, {"SEEK_DATA": folder.name, "SEEK_PROFILE": folder.name + "/profile.json"})
        env.start()
        self.addCleanup(env.stop)
        self.folder = folder.name

    def play(self, who):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            demo.play(who, speed=0, show=lambda: {"url": "http://x/"})
        os.environ.update(SEEK_DATA=f"{self.folder}/demo/{who}", SEEK_PROFILE=f"{self.folder}/demo/{who}/profile.json")
        state = ui.state(db.connect())
        os.environ.update(SEEK_DATA=self.folder, SEEK_PROFILE=self.folder + "/profile.json")
        return out.getvalue(), state

    def test_each_person_ends_with_their_own_kind_of_work(self):
        titles = {}
        for who in demo.people():
            said, state = self.play(who)
            titles[who] = [job["title"] for job in state["matches"]]
            self.assertTrue(state["sample"])
            self.assertIsNone(state["setup"])
            self.assertEqual(install.profile_lacks(state["profile"]), [])
            self.assertGreaterEqual(len(titles[who]), 5, who)
            self.assertEqual(len(state["picks"]["picks"]), 3)
            self.assertTrue(state["outreach"])
            self.assertNotIn("[", state["outreach"][0]["body"])
            self.assertTrue(all(row["email"].endswith(".example") for row in state["outreach"]))
            self.assertIn("invented", said)
        self.assertTrue(all("Engineer" in t for t in titles["maya"]), titles["maya"])
        self.assertTrue(all("Design" in t for t in titles["andre"]), titles["andre"])
        self.assertTrue(all("Marketing" in t for t in titles["nina"]), titles["nina"])
        self.assertTrue(all("Customer Success" in t for t in titles["sam"]), titles["sam"])

    def test_it_stays_in_its_own_folder_and_can_be_played_again(self):
        self.play("sam")
        self.play("sam")
        self.assertEqual(sorted(os.listdir(self.folder)), ["demo"])


if __name__ == "__main__":
    unittest.main()
