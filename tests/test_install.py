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
