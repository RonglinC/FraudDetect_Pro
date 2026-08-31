"""Shared filesystem paths so API, chatbot, and pipeline read the same DB."""
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
BACKEND_DIR = APP_DIR.parent
REPO_ROOT = BACKEND_DIR.parent


def users_db_path() -> str:
    env = os.environ.get("USERS_DB")
    if env:
        return env
    for candidate in (BACKEND_DIR / "users.db", REPO_ROOT / "users.db"):
        if candidate.exists():
            return str(candidate)
    return str(BACKEND_DIR / "users.db")
