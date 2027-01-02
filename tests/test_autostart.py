"""Starting the page at login: what macOS is told, and that on, off and failures leave things tidy."""
import os
import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import support  # noqa: F401
from seek import autostart, live


class Autostart(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.file = self.home / "Library" / "LaunchAgents" / (autostart.LABEL + ".plist")
        self.calls, self.fail, self.disabled, self.ended = [], 0, "", "last exit code = 0"
        for patch in (mock.patch.object(autostart, "_launchctl", self.launchctl),
                      mock.patch.object(autostart.sys, "platform", "darwin"),
                      mock.patch.object(autostart.time, "sleep", lambda seconds: None),
                      mock.patch.object(live, "running", lambda: {"url": "http://127.0.0.1:8765/"})):
            patch.start()
            self.addCleanup(patch.stop)

    def launchctl(self, *words):
        self.calls.append(words[0])
        bad = words[0] == "bootstrap" and self.fail > 0
        self.fail -= bad
        said = {"print-disabled": self.disabled, "print": self.ended}.get(words[0], "no")
        return subprocess.CompletedProcess(words, 5 if bad else 0, said)

    def test_on_runs_open_once_without_a_browser_and_off_takes_it_out(self):
        self.assertEqual(autostart.turn_on(self.home), {"on": True, "url": "http://127.0.0.1:8765/"})
        job = plistlib.loads(self.file.read_bytes())
        self.assertEqual(job["ProgramArguments"], [str(live.COMMAND), "open"])
        self.assertEqual(job["EnvironmentVariables"]["SEEK_NO_BROWSER"], "1")
        self.assertEqual(job["EnvironmentVariables"]["SEEK_DATA"], str(Path(os.environ["SEEK_DATA"]).resolve()))
        self.assertTrue(job["RunAtLoad"] and job["AbandonProcessGroup"])
        self.assertNotIn("KeepAlive", job)
        self.assertEqual(autostart.status(self.home), {"on": True, "command": str(live.COMMAND), "blocked": False})
        self.assertTrue(autostart.turn_off(self.home))
        self.assertFalse(self.file.exists())
        self.assertFalse(autostart.turn_off(self.home))
        self.assertFalse(autostart.status(self.home)["on"])

    def test_turning_it_off_in_system_settings_counts(self):
        autostart.turn_on(self.home)
        self.disabled = f'\t"{autostart.LABEL}" => disabled\n'
        self.assertEqual((autostart.status(self.home)["on"], autostart.status(self.home)["blocked"]), (False, True))

    def test_it_tries_again_while_macos_lets_go_of_the_last_one(self):
        self.fail = 2
        self.assertTrue(autostart.turn_on(self.home)["on"])
        self.assertEqual(self.calls.count("bootstrap"), 3)

    def test_a_refusal_or_a_page_that_never_starts_leaves_nothing_behind(self):
        self.fail = 99
        with self.assertRaises(OSError):
            autostart.turn_on(self.home)
        self.assertFalse(self.file.exists())
        self.fail = 0
        with mock.patch.object(live, "running", lambda: None), mock.patch.object(autostart, "WAIT", 0), \
                self.assertRaises(OSError):
            autostart.turn_on(self.home)
        self.assertFalse(self.file.exists())

    def test_a_page_that_was_already_running_does_not_hide_a_login_that_fails(self):
        self.ended = "last exit code = 127"
        with self.assertRaises(OSError):
            autostart.turn_on(self.home)
        self.assertFalse(self.file.exists())

    def test_elsewhere_it_says_so_and_writes_nothing(self):
        with mock.patch.object(autostart.sys, "platform", "linux"), self.assertRaises(ValueError):
            autostart.turn_on(self.home)
        self.assertFalse(self.file.exists())


if __name__ == "__main__":
    unittest.main()
