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

    def test_it_never_loads_code_from_the_folder_it_is_run_in(self):
        for trap in ("json.py", "seek/__init__.py"):
            path = self.folder / trap
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("raise SystemExit('wrong code')")
        done = version(COMMAND, self.folder)
        self.assertEqual((done.returncode, done.stderr), (0, ""))


if __name__ == "__main__":
    unittest.main()
