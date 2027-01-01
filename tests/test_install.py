"""Adding seek's skills to other agents. Every test uses a throwaway home folder."""
import contextlib
import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from . import support  # noqa: F401  (isolates the data folder)
from seek import cli, db, install


class WhatACopySays(unittest.TestCase):
    def test_every_copy_has_its_name_the_full_command_and_all_the_rules(self):
        rules = install.rules()
        self.assertEqual(re.findall(r"(?m)^(\d)\. ", rules), list("1234567"))
        for name, path in install.sources().items():
            text = install.render(name, path.read_text(encoding="utf-8"))
            self.assertTrue(text.startswith(f"---\nname: seek-{name}\n"), name)
            for part in (install.MARK, str(install.COMMAND), rules, "Only the operator sends"):
                self.assertIn(part, text)

    def test_headers_fit_what_agents_accept(self):
        for name, path in install.sources().items():
            head = path.read_text(encoding="utf-8").split("---\n")[1]
            described = re.search(r"(?m)^description: (.*)$", head).group(1)
            self.assertIn(f"name: {name}\n", head)
            self.assertLessEqual(len(described), 1024, name)
            self.assertNotIn(": ", described, f"{name}: a colon breaks the YAML")

class Setup(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = mock.patch.dict(os.environ, {"SEEK_DATA": folder.name, "SEEK_PROFILE": folder.name + "/profile.json"})
        env.start()
        self.addCleanup(env.stop)

    def run_setup(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["setup", "--json"]), 0)
        return json.loads(out.getvalue())

    def test_walks_from_an_empty_folder_to_done(self):
        first = self.run_setup()
        self.assertEqual([s["done"] for s in first["steps"]], [True, False, False])
        self.assertEqual(first["next"]["step"], "profile")
        for never_asked in ("the roles you want", "your level", "where you want"):
            self.assertIn(never_asked, first["steps"][1]["detail"])
        Path(os.environ["SEEK_PROFILE"]).write_text(json.dumps(support.PROFILE), encoding="utf-8")
        self.assertEqual(self.run_setup()["next"]["step"], "scan")

    def test_a_board_someone_removed_does_not_come_back(self):
        self.run_setup()
        conn = db.connect()
        conn.execute("DELETE FROM boards WHERE rowid IN (SELECT rowid FROM boards LIMIT 1)")
        conn.commit()
        before = conn.execute("SELECT COUNT(*) FROM boards").fetchone()[0]
        self.run_setup()
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM boards").fetchone()[0], before)


if __name__ == "__main__":
    unittest.main()
