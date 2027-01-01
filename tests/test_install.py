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
from seek import cli, db, install, profile_doc


class Home(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="seek home ")      # a space, as some paths have
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        os.environ["HOME"] = str(self.home)

    def has(self, *signs):
        for sign in signs:
            (self.home / sign).mkdir(parents=True, exist_ok=True)

    def skills(self, where):
        return sorted(p.name for p in (self.home / where).glob("*") if (p / "SKILL.md").is_file())


ALL = sorted("seek-" + name for name in install.sources())


class WhereSkillsGo(Home):
    def test_each_agent_found_gets_them_and_shared_folders_are_written_once(self):
        self.has(".claude", ".codex", ".cursor", ".codeium/windsurf")
        result = install.install([], home=self.home)
        self.assertEqual([p["agents"] for p in result["places"]], [["Claude Code"], ["Codex", "Cursor"], ["Windsurf"]])
        for where in (".claude/skills", ".agents/skills", ".codeium/windsurf/skills"):
            self.assertEqual(self.skills(where), ALL)
        self.assertFalse((self.home / ".gemini").exists(), "an agent that is not there gets no folder")

    def test_with_no_agent_found_the_shared_folder_is_used(self):
        install.install([], home=self.home)
        self.assertEqual(self.skills(".agents/skills"), ALL)

    def test_second_run_changes_nothing(self):
        self.has(".codex")
        self.assertEqual(install.install([], home=self.home), install.install([], home=self.home))

    def test_named_agent_and_any_folder(self):
        self.has(".claude")
        install.install(["codex"], str(self.home / "other" / "skills"), home=self.home)
        self.assertEqual(self.skills(".agents/skills"), ALL)
        self.assertEqual(self.skills("other/skills"), ALL)
        self.assertEqual(self.skills(".claude/skills"), [])
        with self.assertRaisesRegex(ValueError, "no agent called nope"):
            install.install(["nope"], home=self.home)

    def test_claude_config_folder_is_respected(self):
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.home / "cfg")
        install.install(["claude"], home=self.home)
        self.assertEqual(self.skills("cfg/skills"), ALL)


class OtherPeoplesFiles(Home):
    def test_a_skill_seek_did_not_write_is_never_replaced_or_removed(self):
        theirs = self.home / ".agents/skills/seek-track/SKILL.md"
        theirs.parent.mkdir(parents=True)
        theirs.write_text("mine")
        result = install.install(["shared"], home=self.home)
        self.assertEqual(result["places"][0]["not_ours"], ["seek-track"])
        self.assertIn("Left alone", install.install_text(result))
        install.remove([], home=self.home)
        self.assertEqual(theirs.read_text(), "mine")
        self.assertEqual(self.skills(".agents/skills"), ["seek-track"])

    def test_remove_keeps_files_added_to_our_folder(self):
        install.install(["shared"], home=self.home)
        note = self.home / ".agents/skills/seek-reach/notes.txt"
        note.write_text("keep")
        result = install.remove([], home=self.home)
        self.assertEqual(self.skills(".agents/skills"), [])
        self.assertTrue(note.is_file())
        self.assertTrue(result["command_unlinked"])
        self.assertFalse(os.path.lexists(str(self.home / ".local/bin/seek")))

    def test_a_skill_seek_dropped_is_cleaned_up_on_update(self):
        old = self.home / ".agents/skills/seek-gone/SKILL.md"
        old.parent.mkdir(parents=True)
        old.write_text(install.MARK)
        install.install(["shared"], home=self.home)
        self.assertFalse(old.parent.exists())

    def test_another_command_named_seek_is_left_alone(self):
        other = self.home / ".local/bin/seek"
        other.parent.mkdir(parents=True)
        other.write_text("#!/bin/sh\n")
        result = install.install(["shared"], home=self.home)
        self.assertFalse(result["command"]["linked"])
        self.assertEqual(other.read_text(), "#!/bin/sh\n")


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

    def test_other_agents_opening_the_checkout_see_the_same_files(self):
        self.assertTrue(os.path.samefile(install.CODE / "AGENTS.md", install.CODE / "CLAUDE.md"))
        self.assertTrue(os.path.samefile(install.CODE / ".agents/skills", install.CODE / ".claude/skills"))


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

    def test_the_shape_the_setup_skill_gives_is_one_seek_takes(self):
        skill = (Path(__file__).parent.parent / ".claude/skills/setup/SKILL.md").read_text(encoding="utf-8")
        given = json.loads(skill.split("<<'END'")[1].split("END")[0])
        self.assertEqual(profile_doc.validate(given), [])
        self.assertEqual(install.profile_lacks(given), [])
        for kind in profile_doc.EXPERIENCE_KINDS + profile_doc.LEVELS:
            self.assertIn(f"`{kind}`", skill)

    def test_a_board_someone_removed_does_not_come_back(self):
        self.run_setup()
        conn = db.connect()
        conn.execute("DELETE FROM boards WHERE rowid IN (SELECT rowid FROM boards LIMIT 1)")
        conn.commit()
        before = conn.execute("SELECT COUNT(*) FROM boards").fetchone()[0]
        self.run_setup()
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM boards").fetchone()[0], before)


class CarryingOn(Home):
    """What happens after a person, not an agent, runs the installer."""

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        os.environ["SEEK_DATA"] = folder.name
        self.ran = []
        for target, stand_in in (("seek.install.live.open_page", lambda: {"url": "http://x/", "opened": True, "already_open": False}),
                                 ("seek.install.os.execvp", lambda name, words: self.ran.append(words)),
                                 ("seek.install.os.dup2", lambda a, b: None), ("seek.install.os.chdir", lambda where: None)):
            patch = mock.patch(target, stand_in)
            patch.start()
            self.addCleanup(patch.stop)

    def carry_on(self, typed, here=("claude", "codex")):
        class Keys(io.BytesIO):
            def write(self, data):
                return len(data)

            def fileno(self):
                return 0
        real = open
        with mock.patch("seek.install.shutil.which", lambda name: name in here), \
                mock.patch("builtins.open", lambda path, *a, **k: Keys(typed) if path == "/dev/tty" else real(path, *a, **k)), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            install.carry_on({"places": [{"agents": ["Claude Code", "Codex"]}]})
        return out.getvalue()

    def test_enter_starts_the_first_agent_with_the_words(self):
        self.carry_on(b"\n")
        self.assertEqual(self.ran, [["claude", install.START_PROMPT]])

    def test_a_number_picks_another_and_nonsense_asks_again(self):
        self.carry_on(b"9\nwhat\n2\n")
        self.assertEqual(self.ran, [["codex", install.START_PROMPT]])

    def test_end_of_input_or_no_agent_command_leaves_it_to_the_person(self):
        for typed, here in ((b"", ("claude",)), (b"\n", ())):
            self.assertIn(install.START_PROMPT, self.carry_on(typed, here))
        self.assertEqual(self.ran, [])

    def test_an_update_starts_nobody(self):
        conn = db.connect()
        db.kv_set(conn, "last_scan", "2027-01-01T00:00:00Z")
        conn.commit()
        self.carry_on(b"\n")
        self.assertEqual(self.ran, [])


if __name__ == "__main__":
    unittest.main()
