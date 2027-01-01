"""Work that is not software, and people who are not new graduates."""
import unittest

from tests import support  # noqa: F401
from seek import fields
from seek.profile import DEFAULT_PROFILE, load, score_job
from seek.sources import hn, vc

import json
import tempfile


def profile(**targets):
    """A profile as it loads from disk, so the defaults apply."""
    with tempfile.NamedTemporaryFile("w", suffix=".json") as out:
        json.dump({"targets": dict({"locations": ["New York"]}, **targets)}, out)
        out.flush()
        return load(out.name)


def score(title, prof, description="", level_hint=None):
    return score_job({"title": title, "company": "Acme", "location": "New York", "description": description,
                      "level_hint": level_hint}, prof)


class Roles(unittest.TestCase):
    def test_a_role_someone_asked_for_is_not_another_discipline(self):
        for role, title in (("customer success", "Customer Success Manager"), ("sales development", "Sales Development Representative"),
                            ("growth", "Growth Marketing Lead"), ("product manager", "Associate Product Manager"),
                            ("product designer", "Product Designer"), ("chief of staff", "Chief of Staff")):
            points, reasons = score(title, profile(roles=[role], levels=["new_grad"]))
            self.assertIn(f"role: {role}", reasons, title)

    def test_only_an_engineer_is_offered_other_engineering_titles(self):
        self.assertEqual(score("Platform Engineer", profile(roles=["product designer"], levels=["new_grad"]))[0], 0)
        self.assertGreater(score("Platform Engineer", profile(roles=["backend"], levels=["new_grad"]))[0], 0)

    def test_an_engineers_own_words_stay_engineering(self):
        self.assertEqual(fields.other_roles(profile(roles=["software engineer", "inference", "agent"])), [])
        self.assertEqual(fields.other_roles(profile(roles=["software engineer", "product manager"])), ["product manager"])

    def test_for_an_engineer_nothing_changed(self):
        prof = profile(roles=["software engineer", "backend"], levels=["new_grad"])
        self.assertEqual(prof["exclude"]["title"], DEFAULT_PROFILE["exclude"]["title"])
        for title in ("Sales Engineer", "Software Engineer, Manufacturing", "Backend Engineering Manager", "Product Designer"):
            self.assertEqual(score(title, prof)[0], 0, title)


class Experience(unittest.TestCase):
    def test_years_are_held_against_what_the_person_has(self):
        prof = profile(roles=["product designer"], levels=["experienced"], years=4)
        fits, why = score("Senior Product Designer", prof, "You have 4+ years of experience in product design")
        self.assertIn("level: asks 4+ years, you have 4", why)
        self.assertLess(score("Senior Product Designer", prof, "You have 9+ years of experience in product design")[0], fits - 30)

    def test_a_new_graduate_is_still_kept_from_senior_work(self):
        self.assertEqual(score("Senior Product Designer", profile(roles=["product designer"], levels=["new_grad"]))[0], 0)


class Places(unittest.TestCase):
    def test_a_city_abroad_is_not_remote_work(self):
        prof = profile(roles=["software engineer"], levels=["new_grad"], locations=["Remote"])
        for city in ("Taipei", "Barcelona", "Hong Kong", "Buenos Aires"):
            _, reasons = score_job({"title": "Software Engineer", "company": "Acme", "location": city, "remote": True}, prof)
            self.assertIn(f"location: {city} (outside the US)", reasons)


class Boards(unittest.TestCase):
    def test_investors_boards_are_asked_for_the_work_wanted(self):
        design = profile(roles=["product designer"], levels=["experienced"])
        self.assertEqual([q for _, q in vc.getro_queries(design)], ["product designer"])
        self.assertEqual([q["jobFunctions"] for q in vc.consider_queries(design, True)], [["Design"]])
        odd = vc.consider_queries(profile(roles=["chief of staff"]), True)
        self.assertEqual([("jobFunctions" in q, "postedSince" in q) for q in odd], [(False, True)])

    def test_both_kinds_are_asked_for_when_both_are_wanted(self):
        both = profile(roles=["software engineer", "product marketing"], levels=["new_grad"])
        self.assertTrue(fields.wants_engineering(both))
        self.assertEqual([q.get("jobFunctions") for q in vc.consider_queries(both, True)], [["Marketing"], ["Engineering"], ["Engineering"]])

    def test_a_hacker_news_line_gives_the_role_asked_for(self):
        hit = {"objectID": "1", "comment_text": "Acme | Founding Engineer | Customer Success Lead | New York | Full-time. We build things for people."}
        self.assertEqual(hn.parse_comment(hit)["title"], "Founding Engineer")
        self.assertEqual(hn.parse_comment(hit, ["customer success"])["title"], "Customer Success Lead")


if __name__ == "__main__":
    unittest.main()
