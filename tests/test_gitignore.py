"""What git leaves out: everything about a person, and nothing the project needs."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRIVATE = ("profile.json", "profile.backup.json", "old/profile.json", ".env", ".env.local", "data/seek.db", "data/offers/1.pdf",
           "seek.db", "seek.db.before-roles", "private/notes.md", "Resume.pdf", "resume.md", "offer.txt", "offer letter.pdf",
           "Connections.csv", "changes.json", "profile.json.bak", "digest.md", "page.html", "gmail_token.json", "client_secret_1.json", "MEMORY.md",
           ".claude/settings.local.json")
PUBLIC = ("profile.example.json", "personas/maya-new-grad-engineer/profile.json", ".env.example", "seek/ui.html",
          "seek/offers.py", ".claude/skills/offers/SKILL.md", "seek/fonts/OFL.txt", "README.md")


@unittest.skipUnless(shutil.which("git"), "needs git")
class Ignored(unittest.TestCase):
    def test_what_is_yours_is_ignored_and_what_is_ours_is_not(self):
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run(["git", "init", "-q", folder], check=True)
            shutil.copy(str(ROOT / ".gitignore"), folder)
            out = subprocess.run(["git", "-c", "core.excludesFile=", "check-ignore", "--stdin"], cwd=folder, text=True,
                                 input="\n".join(PRIVATE + PUBLIC), stdout=subprocess.PIPE).stdout
        self.assertEqual(sorted(out.splitlines()), sorted(PRIVATE))


if __name__ == "__main__":
    unittest.main()
