import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from tests import support
from seek import cli, profile_doc

FULL = {
    "name": "Test Person", "graduation": "May 2027", "start_date": "2027-06", "work_authorization": "US citizen",
    "location": "Chicago, IL", "links": {"site": "https://example.com"},
    "education": [{"school": "State University", "degree": "BS", "field": "CS", "end": "2027-05"}],
    "experience": [{"company": "Acme", "title": "Software Engineering Intern", "kind": "internship", "start": "2026-05",
                    "end": "2026-08", "highlights": [{"text": "Cut build time by 40%", "tags": ["build"]}]},
                   {"company": "Bolt", "title": "Intern", "kind": "internship", "start": "2025-05",
                    "highlights": [{"text": "Shipped 3 services", "tags": ["backend"]}]}],
    "skills": {"languages": ["Python", "Go"]},
    "preferences": {"summary": "Small team, hard infrastructure problems.", "company_stage": ["seed", "series a"],
                    "must_haves": [], "dealbreakers": []},
    "targets": dict(support.PROFILE["targets"]),
    "exclude": dict(support.PROFILE["exclude"]),
    "pitch": {"tagline": "t", "intro": "i", "link": "https://example.com", "ask": "a",
              "proof": [{"text": "one 1", "tags": ["a"]}, {"text": "two 2", "tags": ["b"]}, {"text": "three 3", "tags": ["c"]}]},
    "sources": [{"kind": "resume", "ref": "r.pdf"}, {"kind": "linkedin", "ref": "Profile.pdf"}],
}


class CheckTests(unittest.TestCase):
    def test_an_empty_profile_asks_for_the_documents_first(self):
        report = profile_doc.check({})
        self.assertLess(report["complete"], 20)
        self.assertIn("resume", report["questions"][0].lower())
        self.assertIn("linkedin", report["questions"][1].lower())
        sections = {f["section"] for f in report["missing"]}
        self.assertTrue({"sources", "identity", "education", "experience", "targets", "pitch"} <= sections)

    def test_the_command_asks_a_new_person_what_they_want(self):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"SEEK_PROFILE": folder + "/none.json"}), \
                contextlib.redirect_stdout(out):
            cli.main(["profile", "check", "--json"])
        said = [f["message"] for f in json.loads(out.getvalue())["missing"]]
        for gap in ("no target roles", "no level", "no locations"):
            self.assertIn(gap, said)

    def test_a_filled_profile_has_nothing_missing(self):
        report = profile_doc.check(FULL)
        self.assertEqual(report["missing"], [])
        self.assertEqual(report["thin"], [])
        self.assertEqual(report["complete"], 100)
        self.assertIn("Nothing missing", profile_doc.check_text(report))

    def test_a_role_without_a_number_is_thin_and_names_the_role(self):
        thin = json.loads(json.dumps(FULL))
        thin["experience"][0]["highlights"] = [{"text": "Improved the build", "tags": []}]
        thin["experience"][1]["highlights"] = []
        report = profile_doc.check(thin)
        self.assertTrue(any("Software Engineering Intern at Acme" in f["message"] and "number" in f["message"]
                            for f in report["thin"]))
        self.assertTrue(any("Intern at Bolt" in f["message"] for f in report["missing"]))

    def test_dealbreakers_count_as_asked_once_the_key_exists(self):
        asked = json.loads(json.dumps(FULL))
        del asked["preferences"]["dealbreakers"]
        self.assertTrue(any("dealbreakers" in f["message"] for f in profile_doc.check(asked)["thin"]))


class ChangeTests(unittest.TestCase):
    def test_merge_layers_objects_replaces_lists_and_appends_logs(self):
        base = {"targets": {"roles": ["backend"], "min_score": 55}, "experience": [{"company": "A", "title": "x"}],
                "answers": [{"question": "q1", "answer": "a1", "on": "2026-12-01"}]}
        fragment = {"targets": {"roles": ["ml engineer"]}, "experience": [{"company": "B", "title": "y"}],
                    "answers": [{"question": "q2", "answer": "a2", "on": "2026-12-02"},
                                {"question": "q1", "answer": "a1", "on": "2026-12-01"}]}
        out = profile_doc.merge(base, fragment)
        self.assertEqual(out["targets"], {"roles": ["ml engineer"], "min_score": 55})
        self.assertEqual([e["company"] for e in out["experience"]], ["B"])
        self.assertEqual([a["question"] for a in out["answers"]], ["q1", "q2"])
        self.assertEqual(base["targets"]["roles"], ["backend"])  # the input is left alone

    def test_set_path_creates_what_is_missing_and_refuses_a_bad_path(self):
        out = profile_doc.set_path({"name": "x"}, "preferences.summary", "small teams")
        self.assertEqual(out["preferences"], {"summary": "small teams"})
        with self.assertRaises(ValueError):
            profile_doc.set_path({"name": "x"}, "name.first", "y")
        self.assertEqual(profile_doc.parse_value("60"), 60)
        self.assertEqual(profile_doc.parse_value('["a", "b"]'), ["a", "b"])
        self.assertEqual(profile_doc.parse_value("Chicago, IL"), "Chicago, IL")

    def test_only_target_and_exclusion_changes_need_a_rescore(self):
        self.assertFalse(profile_doc.changed_scoring(FULL, dict(FULL, location="NYC")))
        self.assertTrue(profile_doc.changed_scoring(FULL, profile_doc.set_path(FULL, "targets.min_score", 60)))

    def test_validation_names_the_problem(self):
        bad = {"targets": {"levels": ["senior"], "roles": "backend", "min_score": "high"},
               "experience": [{"company": "Acme"}], "pitch": {"proof": ["just a string"]}}
        problems = " | ".join(profile_doc.validate(bad))
        for expected in ("targets.levels", "targets.roles must be a list", "targets.min_score", "needs 'title'", "pitch.proof"):
            self.assertIn(expected, problems)
        self.assertEqual(profile_doc.validate(FULL), [])

    def test_write_keeps_the_previous_version_and_refuses_a_broken_profile(self):
        folder = tempfile.mkdtemp(dir=os.environ["SEEK_DATA"])
        path = os.path.join(folder, "profile.json")
        profile_doc.write(FULL, path)
        before = len(os.listdir(str(profile_doc.history_dir())))
        profile_doc.write(dict(FULL, location="New York"), path)
        self.assertEqual(len(os.listdir(str(profile_doc.history_dir()))), before + 1)
        saved = profile_doc.read_raw(path)
        self.assertEqual(saved["location"], "New York")
        self.assertIn("updated_at", saved)
        with self.assertRaises(ValueError):
            profile_doc.write({"targets": {"levels": ["wizard"]}}, path)
        self.assertEqual(profile_doc.read_raw(path)["location"], "New York")  # the bad write changed nothing
        self.assertEqual(profile_doc.read_raw(os.path.join(folder, "none.json")), {})


if __name__ == "__main__":
    unittest.main()
