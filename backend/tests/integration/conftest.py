"""Integration fixtures: migrate the test database down and up (every migration must reverse), seed the demo
data through the real script (smaller ticket history), and expose an API client, per-user auth headers and a
synchronous worker that runs whatever the outbox dispatcher schedules."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import TEST_DATABASE_URL

API = "/api/v1"
PASSWORD = "ResolveAI-demo-2026"

if not TEST_DATABASE_URL:
    pytest.skip("TEST_DATABASE_URL is not set", allow_module_level=True)


def flush_redis() -> None:
    import redis  # noqa: PLC0415

    from app.config import get_settings  # noqa: PLC0415
    from app.core.redis import get_redis  # noqa: PLC0415

    get_redis().flushdb()
    redis.Redis.from_url(get_settings().celery_broker_url).flushdb()


@pytest.fixture(scope="session")
def database() -> Iterator[None]:
    import seed_demo  # noqa: PLC0415
    from alembic import command  # noqa: PLC0415
    from alembic.config import Config  # noqa: PLC0415
    from sqlalchemy import inspect  # noqa: PLC0415

    from app.database import session_scope  # noqa: PLC0415

    cfg = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    with session_scope() as db:  # leftovers from a previous run: empty the test database before migrating down
        if inspect(db.get_bind()).has_table("users"):
            seed_demo.reset(db)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    flush_redis()
    seed_demo.run(tickets=120, days=30, quiet=True)
    yield


@pytest.fixture(scope="session")
def client(database: None) -> Iterator[TestClient]:
    from app.main import create_app  # noqa: PLC0415

    with TestClient(create_app()) as c:
        yield c


@pytest.fixture(scope="session")
def tokens() -> dict[str, str]:
    return {}


@pytest.fixture
def auth(client: TestClient, tokens: dict[str, str]) -> Callable[[str], dict[str, str]]:
    """auth("agent.cards1") -> headers. One login per user per run keeps the login rate limit out of the way."""

    def _headers(user: str) -> dict[str, str]:
        if user not in tokens:
            email = user if "@" in user else f"{user}@resolveai.demo"
            r = TestClient(client.app).post(f"{API}/auth/login", json={"email": email, "password": PASSWORD})
            assert r.status_code == 200, r.text
            tokens[user] = r.json()["access_token"]
        return {"Authorization": f"Bearer {tokens[user]}"}

    return _headers


@pytest.fixture
def fresh_limits() -> Iterator[None]:
    from app.core.redis import get_redis  # noqa: PLC0415

    r = get_redis()
    for key in r.scan_iter("rl:*"):
        r.delete(key)
    yield
    for key in r.scan_iter("rl:*"):
        r.delete(key)


@pytest.fixture
def worker(monkeypatch) -> Callable[[], list[tuple[str, tuple[Any, ...]]]]:
    """Drain the outbox and run every scheduled task inline (repeatedly, as tasks enqueue further events)."""
    from app.workers import tasks  # noqa: PLC0415
    from app.workers.celery_app import celery  # noqa: PLC0415

    ran: list[tuple[str, tuple[Any, ...]]] = []
    pending: list[tuple[str, tuple[Any, ...]]] = []
    monkeypatch.setattr(celery, "send_task", lambda name, args=None, **_: pending.append((name, tuple(args or ()))))
    registry = {t.name: t for t in (tasks.analyze_ticket, tasks.route_ticket, tasks.index_article, tasks.scan_attachment, tasks.generate_report)}

    def drain() -> list[tuple[str, tuple[Any, ...]]]:
        for _ in range(10):
            tasks.dispatch_outbox()
            if not pending:
                break
            while pending:
                name, args = pending.pop(0)
                registry[name].apply(args=args).get()
                ran.append((name, args))
        return ran

    return drain


def login(client: TestClient, email: str, password: str = PASSWORD) -> Any:
    return TestClient(client.app).post(f"{API}/auth/login", json={"email": email, "password": password})


def new_customer(client: TestClient, email: str) -> dict[str, str]:
    r = TestClient(client.app).post(f"{API}/auth/register", json={"email": email, "password": "Customer-pass-2026", "display_name": "Test Customer"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}
