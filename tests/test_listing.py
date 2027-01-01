import json
import unittest

from tests import support
from seek import db, report, ui


def add(conn, company, uid, title, score, reasons):
    company_id = db.upsert_company(conn, company)
    job = db.upsert_job(conn, uid, "ashby", company_id, title=title)["id"]
    conn.execute("UPDATE jobs SET score = ?, reasons = ? WHERE id = ?", (score, json.dumps(reasons), job))
    conn.commit()
    return job


class GroupedListTests(unittest.TestCase):
    def setUp(self):
        self.conn = support.fresh_db()
        backed = ["investors: Sequoia Capital (S)", "hiring: 16 open roles"]
        self.ids = [
            add(self.conn, "Bolt Labs", "t:1", "Software Engineer", 90, ["role: software engineer"] + backed),
            add(self.conn, "Bolt Labs", "t:2", "Platform Engineer", 70, ["role: platform engineer"] + backed),
            add(self.conn, "Bolt Labs", "t:3", "Data Engineer", 95, ["role: data engineer"] + backed),
            add(self.conn, "Quiet Co", "t:4", "Backend Engineer", 80, ["role: backend", "investors: none known"]),
            add(self.conn, "Bolt Labs", "t:5", "Sales Lead", 10, []),
        ]

    def test_companies_are_ordered_by_their_best_role_with_roles_under_them(self):
        groups = report.list_companies(self.conn, min_score=55)
        self.assertEqual([g["company"] for g in groups], ["Bolt Labs", "Quiet Co"])
        bolt = groups[0]
        self.assertEqual((bolt["score"], bolt["open_roles"], bolt["more_roles"]), (95, 3, 0))
        self.assertEqual([r["title"] for r in bolt["roles"]], ["Data Engineer", "Software Engineer", "Platform Engineer"])
        self.assertEqual(bolt["why"], ["investors: Sequoia Capital (S)", "hiring: 16 open roles"])
        self.assertIn("contacts", bolt["roles"][0])

    def test_roles_past_the_cap_are_counted_not_listed(self):
        bolt = report.list_companies(self.conn, min_score=55, roles=1)[0]
        self.assertEqual(([r["title"] for r in bolt["roles"]], bolt["more_roles"]), (["Data Engineer"], 2))
        text = report.company_lines(bolt)
        self.assertTrue(text[0].startswith("Bolt Labs  (3 roles) · investors: Sequoia Capital (S)"))
        self.assertIn("Data Engineer", text[1])
        self.assertEqual(text[2], '  and 2 more: seek jobs --company "Bolt Labs"')
        everything = report.list_companies(self.conn, min_score=55, roles=None)[0]
        self.assertEqual(len(everything["roles"]), 3)

    def test_limit_counts_companies_and_the_flat_list_is_unchanged(self):
        self.assertEqual(len(report.list_companies(self.conn, min_score=55, limit=1)), 1)
        flat = report.list_jobs(self.conn, min_score=55, limit=3)
        self.assertEqual([j["title"] for j in flat], ["Data Engineer", "Software Engineer", "Backend Engineer"])
        self.assertEqual(report.list_companies(self.conn, min_score=55, company="Quiet")[0]["roles"][0]["title"],
                         "Backend Engineer")

    def test_the_digest_lists_roles_under_their_company(self):
        text = report.digest(self.conn, support.PROFILE, since_days=None)
        lines = text.splitlines()
        head = lines.index("### Bolt Labs (3 matching roles, best score 95)")
        self.assertEqual(lines[head + 1], "- investors: Sequoia Capital (S) · hiring: 16 open roles")
        self.assertTrue(lines[head + 2].startswith("- **Data Engineer** (#"))
        self.assertIn("  - Why it matched: role: data engineer", lines)
        self.assertEqual(text.count("### Bolt Labs"), 1)
        self.assertLess(head, lines.index("### Quiet Co (1 matching role, best score 80)"))

    def test_the_page_gets_each_roles_company_reasons(self):
        state = ui.state(self.conn, support.PROFILE, {})
        top = state["matches"][0]
        self.assertEqual(state["companies"][top["company_id"]]["why"], ["investors: Sequoia Capital (S)", "hiring: 16 open roles"])
        self.assertIn("role: data engineer", top["reasons"])
        self.assertFalse([r for r in top["reasons"] if r.startswith(("investors:", "hiring"))])


if __name__ == "__main__":
    unittest.main()
