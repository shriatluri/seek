"""Paths and settings. Everything is read from the environment or a .env file at the project root."""
from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent


def root() -> Path:
    """Project root: SEEK_HOME if set, otherwise the folder that holds the package."""
    env = os.environ.get("SEEK_HOME")
    return Path(env).expanduser().resolve() if env else PACKAGE_DIR.parent


def data_dir() -> Path:
    env = os.environ.get("SEEK_DATA")
    path = Path(env).expanduser().resolve() if env else root() / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return data_dir() / "seek.db"


def cache_dir() -> Path:
    path = data_dir() / "cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def runs_dir() -> Path:
    path = data_dir() / "runs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def profile_path() -> Path:
    env = os.environ.get("SEEK_PROFILE")
    return Path(env).expanduser().resolve() if env else root() / "profile.json"


_ENV_LOADED = False


def load_env() -> None:
    """Load KEY=VALUE lines from <root>/.env. Real environment variables win."""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    _ENV_LOADED = True
    path = root() / ".env"
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def get(key: str, default: str = "") -> str:
    load_env()
    return os.environ.get(key, default).strip()


def get_int(key: str, default: int) -> int:
    try:
        return int(get(key, str(default)))
    except ValueError:
        return default


def get_bool(key: str, default: bool) -> bool:
    value = get(key, "")
    if not value:
        return default
    return value.lower() in ("1", "true", "yes", "on")


def hunter_key() -> str:
    return get("HUNTER_API_KEY")


def apollo_key() -> str:
    return get("APOLLO_API_KEY")
