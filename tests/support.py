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
from seek import db, http  # noqa: E402


def _no_network(*args, **kwargs):
    raise AssertionError(f"test tried to reach the network: {args[:1]}")


http.fetch = _no_network
company_mod.yc_lookup = lambda name: None


def fresh_db():
    """A new empty database file for one test."""
    handle, path = tempfile.mkstemp(suffix=".db", dir=_TMP)
    os.close(handle)
    os.unlink(path)
    return db.connect(path)
