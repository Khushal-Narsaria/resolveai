"""Security behaviour: token validation, CSRF, injection resistance, response headers and secret handling."""

from __future__ import annotations

import time

import jwt
import pytest
from fastapi.testclient import TestClient

from tests.integration.conftest import API, new_customer

pytestmark = pytest.mark.integration


def _forge(**claims) -> str:
    base = {"sub": "1", "sid": "x", "iss": "resolveai-api", "aud": "resolveai-web", "iat": int(time.time()), "exp": int(time.time()) + 600}
    return jwt.encode({**base, **claims}, "wrong-secret-wrong-secret-wrong-secret", algorithm="HS256")


@pytest.mark.parametrize("token", [
    "garbage",
    _forge(),
    jwt.encode({"sub": "1", "sid": "x"}, key="", algorithm="none") if hasattr(jwt, "encode") else "x",
])
def test_invalid_tokens_are_rejected(client: TestClient, token: str) -> None:
    r = client.get(f"{API}/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401 and r.json()["error"]["code"] in ("TOKEN_INVALID", "UNAUTHORIZED")


def test_expired_token_is_rejected(client: TestClient) -> None:
    from app.config import get_settings  # noqa: PLC0415

    s = get_settings()
    expired = jwt.encode({"sub": "1", "sid": "x", "iss": s.jwt_issuer, "aud": s.jwt_audience, "iat": 0, "exp": 1}, s.jwt_secret, algorithm="HS256")
    assert client.get(f"{API}/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401


def test_logout_requires_csrf_and_revokes_session(client: TestClient, fresh_limits) -> None:
    c = TestClient(client.app)
    r = c.post(f"{API}/auth/register", json={"email": "logout@example.com", "password": "Logout-pass-2026", "display_name": "L"})
    token, csrf = r.json()["access_token"], r.json()["csrf_token"]
    assert c.post(f"{API}/auth/logout").status_code == 403
    assert c.post(f"{API}/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 204
    assert c.get(f"{API}/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_refresh_cookie_flags(client: TestClient, fresh_limits) -> None:
    r = TestClient(client.app).post(f"{API}/auth/register", json={"email": "cookie@example.com", "password": "Cookie-pass-2026", "display_name": "C"})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "path=/api/v1/auth" in cookie and "samesite=lax" in cookie
    assert r.headers["cache-control"] == "no-store"


def test_injection_and_markup_are_inert(client: TestClient, auth) -> None:
    cust = new_customer(client, "inject@example.com")
    payload = "<script>alert(1)</script>'; DROP TABLE tickets; --"
    r = client.post(f"{API}/tickets", headers=cust, json={"subject": "Injection test", "description": payload})
    assert r.status_code == 201
    msgs = client.get(f"{API}/tickets/{r.json()['id']}/messages", headers=cust).json()
    assert msgs[0]["body"] == payload  # stored verbatim as text; the UI renders text, never HTML
    q = client.get(f"{API}/tickets", headers=auth("admin"), params={"q": "%' OR 1=1 --"})
    assert q.status_code == 200 and q.json()["items"] == []
    assert client.get(f"{API}/tickets", headers=auth("admin")).status_code == 200


def test_security_headers_and_error_envelope(client: TestClient) -> None:
    r = client.get(f"{API}/tickets/999999")
    assert r.status_code == 401
    body = r.json()["error"]
    assert set(body) >= {"code", "message", "request_id"} and "Traceback" not in r.text
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"


def test_secrets_never_logged_or_returned(client: TestClient, auth) -> None:
    from app.core.logging import redact  # noqa: PLC0415

    red = redact({"password": "p", "note": "card 4111 1111 1111 1111 email a@b.com"})
    assert red["password"] == "[REDACTED]" and "4111" not in red["note"] and "a@b.com" not in red["note"]
    users = client.get(f"{API}/users", headers=auth("admin")).json()["items"]
    assert all("password_hash" not in u for u in users)


def test_staff_role_cannot_be_self_assigned(client: TestClient) -> None:
    r = TestClient(client.app).post(f"{API}/auth/register",
                                    json={"email": "sneaky@example.com", "password": "Sneaky-pass-2026", "display_name": "S", "role": "ADMIN"})
    assert r.status_code == 201 and r.json()["user"]["roles"] == ["CUSTOMER"]
