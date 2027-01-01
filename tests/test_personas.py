"""The people under personas/ are the demo's people, and what their pages tell a reader to run works."""
import json
import re
import unittest
from pathlib import Path

from tests import support  # noqa: F401 - isolates the environment
from seek import demo, install, profile_doc

FOLDER = Path(__file__).parent.parent / "personas"


class Personas(unittest.TestCase):
    def setUp(self):
        self.folders = {path.name.split("-")[0]: path for path in FOLDER.iterdir() if path.is_dir()}

    def test_every_person_in_the_demo_has_a_page_and_the_other_way_round(self):
        self.assertEqual(sorted(self.folders), sorted(demo.people()))
        index = (FOLDER / "README.md").read_text(encoding="utf-8")
        for who, folder in self.folders.items():
            self.assertIn(f"]({folder.name}/)", index)
            self.assertIn(f"seek demo {who}", index)

    def test_their_profiles_are_complete_enough_to_scan_with(self):
        people = demo._data()["people"]
        for who, folder in self.folders.items():
            profile = json.loads((folder / "profile.json").read_text(encoding="utf-8"))
            self.assertEqual(profile_doc.validate(profile), [], who)
            self.assertEqual(install.profile_lacks(profile), [], who)
            self.assertEqual(profile["targets"], people[who]["targets"], who)
            self.assertEqual([line["text"] for line in profile["pitch"]["proof"]], [text for text, _ in people[who]["proof"]])

    def test_each_page_names_its_own_folder_and_links_to_files_that_exist(self):
        for who, folder in self.folders.items():
            page = (folder / "README.md").read_text(encoding="utf-8")
            self.assertIn(f"personas/{folder.name}/profile.json", page)
            self.assertIn(f"seek demo {who}", page)
            for target in re.findall(r"\]\(([^)#:]+)\)", page):
                self.assertTrue((folder / target).exists(), f"{who}: {target}")


if __name__ == "__main__":
    unittest.main()
