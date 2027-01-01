"""bin/seek runs this checkout's code, from wherever and however it is called."""
import subprocess
import tempfile
import unittest
from pathlib import Path

COMMAND = Path(__file__).resolve().parent.parent / "bin" / "seek"


def version(command, folder):
    return subprocess.run([str(command), "--version"], cwd=str(folder), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True)


class Launcher(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="seek launcher ")      # a space, as some paths have
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_it_runs_through_links(self):
        (self.folder / "bin").mkdir()
        (self.folder / "first").symlink_to(COMMAND)
        (self.folder / "bin" / "seek").symlink_to("../first")
        done = version(self.folder / "bin" / "seek", self.folder)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertIn("seek 0", done.stdout)

if __name__ == "__main__":
    unittest.main()
