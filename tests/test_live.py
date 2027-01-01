"""The page running in the background, and a scan's progress showing on it."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests import support
from seek import cli, db, live, ui


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = mock.patch.dict(os.environ, {"SEEK_DATA": folder.name, "SEEK_PROFILE": folder.name + "/profile.json",
                                           "SEEK_NO_BROWSER": "1"})
        env.start()
        self.addCleanup(env.stop)


class Progress(Folder):
    def test_a_scan_says_where_it_is_and_clears_up(self):
        progress = live.ScanProgress(["simplify", "yc"])
        seen = []
        for _ in progress:
            seen.append((live.scanning()["now"], list(live.scanning()["done"])))
        self.assertEqual(seen, [("simplify", []), ("yc", ["simplify"])])
        progress.finish()
        self.assertIsNone(live.scanning())

    def test_a_scan_that_was_killed_is_not_running(self):
        done = subprocess.Popen([sys.executable, "-c", ""])
        done.wait()
        live._write(live._scan_path(), {"pid": done.pid, "now": "yc"})
        self.assertIsNone(live.scanning())

    def test_the_command_reports_through_it_even_when_the_scan_fails(self):
        during = []

        def scan(conn, prof, sources, log=None, **options):
            for source in sources:
                log("  YC 3/9 companies")
                during.append(live.scanning()["now"])
            raise KeyboardInterrupt
        with mock.patch("seek.pipeline.scan", scan), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["scan", "--sources", "hn,yc", "--json"]), 130)
        self.assertEqual(during, ["hn", "yc"])
        self.assertIsNone(live.scanning())


if __name__ == "__main__":
    unittest.main()
