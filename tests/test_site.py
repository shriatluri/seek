"""The public landing page in site/: it looks like the app, loads nothing from elsewhere and gives the right command."""
import json
import re
import unittest
from pathlib import Path

from tests import support  # noqa: F401 - isolates the environment
from seek import demo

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
        self.who = (SITE / "who.html").read_text(encoding="utf-8")
        self.pages = self.html + self.who + (SITE / "guide.html").read_text(encoding="utf-8")
        self.css = (SITE / "style.css").read_text(encoding="utf-8")

    def test_its_colors_are_the_apps(self):
        app = tokens((ROOT / "seek" / "ui.html").read_text(encoding="utf-8"))
        mine = tokens(self.css)
        self.assertGreater(len(mine), 6)
        self.assertEqual(mine, {name: app[name] for name in mine})

    def test_it_loads_only_its_own_files(self):
        loaded = re.findall(r'(?:src|<link (?!rel="canonical")[^>]*href)="([^"]+)"', self.pages) + re.findall(r"url\(([^)]+)\)", self.css)
        self.assertTrue(loaded)
        for name in loaded:
            self.assertTrue(name.startswith("data:") or (SITE / name).is_file(), name)
        self.assertNotRegex(self.pages, r"<script>|\son[a-z]+=")      # its policy allows neither

    def test_its_people_cannot_receive_mail(self):
        self.assertEqual([found for found in re.findall(r"[\w.]+@[\w.]+", self.pages) if not found.endswith(".example")], [])

    def test_it_reads_whole_without_its_script(self):
        self.assertEqual(self.html.count("<h2>"), 4)
        self.assertNotRegex(self.pages, r'class="[^"]*\b(play|in|wait)\b')      # only the scripts hide a part, to play it

    def test_its_people_take_turns_and_the_demo_it_names_exists(self):
        self.assertIn('href="/who"', self.html)
        people = self.who.split("<li>")[1:]
        self.assertEqual([person.count('class="face"') + person.count('class="ask"') + person.count('class="gets"') for person in people], [3] * 6)
        for who in re.findall(r"seek demo (\w+)", self.pages):
            self.assertIn(who, demo.people())


    def test_every_page_can_be_found_and_says_which_address_is_its_own(self):
        listed = re.findall(r"<loc>(.+?)</loc>", (SITE / "sitemap.xml").read_text(encoding="utf-8"))
        self.assertEqual(len(listed), len(list(SITE.glob("*.html"))))
        self.assertEqual(sorted(listed), sorted(re.findall(r'rel="canonical" href="([^"]+)"', self.pages)))
        for title in re.findall(r"<title>(.+?)</title>", self.pages):
            self.assertLessEqual(len(title), 60, title)     # a search result cuts longer ones
        json.loads(re.search(r'ld\+json">(.+?)</script>', self.html).group(1))

    def test_the_guide_counts_the_boards_seek_starts_with(self):
        for name, unit in (("vc_seed", "venture firms"), ("boards_seed", "startups")):
            count = len(json.loads((ROOT / "seek" / f"{name}.json").read_text(encoding="utf-8")))
            self.assertIn(f"{count} {unit}", self.pages)


if __name__ == "__main__":
    unittest.main()
