"""The public landing page in site/: it looks like the app, loads nothing from elsewhere and gives the right command."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"


def tokens(css: str) -> dict:
    """The first value of each color token is the light one, the last the dark one."""
    found: dict = {}
    for name, value in re.findall(r"(--[a-z0-9-]+): (#[0-9a-f]{6})", css):
        found.setdefault(name, []).append(value)
    return {name: (values[0], values[-1]) for name, values in found.items()}


class Landing(unittest.TestCase):
    def setUp(self):
        self.html = (SITE / "index.html").read_text(encoding="utf-8")
        self.css = (SITE / "style.css").read_text(encoding="utf-8")

    def test_its_colors_are_the_apps(self):
        app = tokens((ROOT / "seek" / "ui.html").read_text(encoding="utf-8"))
        mine = tokens(self.css)
        self.assertGreater(len(mine), 6)
        self.assertEqual(mine, {name: app[name] for name in mine})

    def test_it_loads_only_its_own_files(self):
        loaded = re.findall(r'(?:src|<link[^>]*href)="([^"]+)"', self.html) + re.findall(r"url\(([^)]+)\)", self.css)
        self.assertTrue(loaded)
        for name in loaded:
            self.assertTrue(name.startswith("data:") or (SITE / name).is_file(), name)
        self.assertNotRegex(self.html, r"<script>|\son[a-z]+=")      # its policy allows neither

    def test_its_people_cannot_receive_mail(self):
        self.assertEqual([found for found in re.findall(r"[\w.]+@[\w.]+", self.html) if not found.endswith(".example")], [])

    def test_it_reads_whole_without_its_script(self):
        self.assertEqual(self.html.count("<h2>"), 4)
        self.assertNotRegex(self.html, r'class="[^"]*\b(play|in)\b')      # only page.js hides a step, to play it


if __name__ == "__main__":
    unittest.main()
