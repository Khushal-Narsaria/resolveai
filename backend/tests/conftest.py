"""Test settings are fixed before the application is imported: a dedicated database (its name must contain
'test'), separate Redis DBs and temporary storage, so the suite never touches development data."""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "scripts"), str(ROOT)]


def _dotenv() -> dict[str, str]:
    path = ROOT / ".env"
    if not path.exists():
        return {}
    pairs = (line.split("=", 1) for line in path.read_text().splitlines() if "=" in line and not line.lstrip().startswith("#"))
    return {k.strip(): v.strip() for k, v in pairs}


_env = {**_dotenv(), **os.environ}
TEST_DATABASE_URL = _env.get("TEST_DATABASE_URL", "")
if TEST_DATABASE_URL:
    if not re.search(r"/[^/]*test[^/]*$", TEST_DATABASE_URL):
        raise RuntimeError("TEST_DATABASE_URL must name a dedicated test database (its name must contain 'test')")
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL
redis_base = re.sub(r"/\d+$", "", _env.get("REDIS_URL", "redis://localhost:6379/0"))
os.environ["REDIS_URL"] = f"{redis_base}/15"
os.environ["CELERY_BROKER_URL"] = f"{redis_base}/14"
os.environ.setdefault("JWT_SECRET", _env.get("JWT_SECRET") or "test-only-secret-key-with-at-least-32-chars")
os.environ.setdefault("ATTACHMENT_SIGNING_SECRET", _env.get("ATTACHMENT_SIGNING_SECRET") or "test-only-attachment-signing-secret-32+")
os.environ["ENVIRONMENT"] = "test"
os.environ["ATTACHMENT_DIR"] = tempfile.mkdtemp(prefix="resolveai-att-")
os.environ["REPORT_DIR"] = tempfile.mkdtemp(prefix="resolveai-rep-")
os.environ["LOG_LEVEL"] = "WARNING"
os.environ.setdefault("HF_HUB_OFFLINE", "1")
