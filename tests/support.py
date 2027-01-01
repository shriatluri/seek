"""Shared test setup: an isolated data directory, a fixed profile, and no network.

Import this module before anything from seek so the environment is in place.
"""
import json
import os
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="seek-tests-")
os.environ["SEEK_DATA"] = _TMP
os.environ["SEEK_PROFILE"] = str(Path(_TMP) / "profile.json")
os.environ["HUNTER_API_KEY"] = ""
os.environ["APOLLO_API_KEY"] = ""

PROFILE = {
    "name": "Test Person",
    "graduation": "May 2027",
    "targets": {
        "roles": ["software engineer", "backend", "ml engineer", "founding engineer", "forward deployed"],
        "levels": ["new_grad"],
        "locations": ["San Francisco", "SF", "New York", "NYC", "Remote"],
        "remote_ok": True,
        "interests": ["agents", "inference"],
        "skills": ["Python", "Go"],
        "max_team_size": 500,
        "min_score": 55,
    },
    "exclude": {"title": ["senior", "staff", "principal", "manager"], "companies": ["Blocked Co"], "keywords": []},
    "pitch": {
        "tagline": "tagline here",
        "intro": "I am a test person",
        "proof": [
            {"text": "I built a Go service", "tags": ["go", "backend"]},
            {"text": "I sped up inference 10x", "tags": ["inference", "gpu"]},
        ],
        "link": "https://example.com",
        "ask": "Would a call make sense?",
    },
}
Path(os.environ["SEEK_PROFILE"]).write_text(json.dumps(PROFILE), encoding="utf-8")

from seek import company as company_mod  # noqa: E402
from seek import db, http, outreach  # noqa: E402


def _no_network(*args, **kwargs):
    raise AssertionError(f"test tried to reach the network: {args[:1]}")


http.fetch = _no_network
YC_LOOKUP = company_mod.yc_lookup      # the real one, for its own test
company_mod.yc_lookup = lambda name: None


def fresh_db():
    """A new empty database file for one test."""
    handle, path = tempfile.mkstemp(suffix=".db", dir=_TMP)
    os.close(handle)
    os.unlink(path)
    return db.connect(path)


PROFILE_WITH_EMAIL = dict(PROFILE, email="me@example.com")


def seed(conn):
    """Two companies. Acme has a strong posting with a founder and a draft; Other has a weak one."""
    acme = db.upsert_company(conn, "Acme", domain="acme.com")
    other = db.upsert_company(conn, "Other", domain="other.com")
    strong = db.upsert_job(conn, "t:strong", "manual", acme, title="Backend Engineer", url="https://acme.com/jobs/1")["id"]
    weak = db.upsert_job(conn, "t:weak", "manual", other, title="Sales Lead")["id"]
    conn.execute("UPDATE jobs SET score = 90, reasons = ? WHERE id = ?", (json.dumps(["role: backend"]), strong))
    conn.execute("UPDATE jobs SET score = 20 WHERE id = ?", (weak,))
    jane = db.upsert_person(conn, acme, "Jane Doe", title="Founder", role="founder", email="jane@acme.com",
                            email_status="accept_all")
    sam = db.upsert_person(conn, other, "Sam Roe", role="recruiter")
    db.link_person(conn, strong, jane)
    outreach.save_draft(conn, strong, jane, "Backend Engineer at Acme", "Hi Jane,\n\nA draft.")
    conn.commit()
    return {"strong": strong, "weak": weak, "jane": jane, "sam": sam}
