"""Routing choice, CSV safety, attachment sniffing, tokens, idempotency hashing and PII redaction."""

from datetime import UTC, datetime, timedelta

import pytest

from app.services import routing
from app.services.reports import safe_cell
from app.services.security import create_access_token, decode_access_token, sha256_hex, tokens_match
from app.services.tickets import _request_hash, _sniff_ok
from machine_learning.preprocessing.text import lexical_tokens, redact_pii


def test_routing_prefers_skill_then_load_then_fairness() -> None:
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    c = [routing.Candidate(1, load=1, capacity=8, skill=3, last_assigned_at=t0),
         routing.Candidate(2, load=6, capacity=8, skill=5, last_assigned_at=t0),
         routing.Candidate(3, load=0, capacity=8, skill=5, last_assigned_at=t0 + timedelta(hours=1))]
    assert routing.choose(c).agent_id == 3
    tie = [routing.Candidate(4, 2, 8, 4, t0 + timedelta(hours=2)), routing.Candidate(5, 2, 8, 4, t0)]
    assert routing.choose(tie).agent_id == 5  # longest since last assignment
    assert routing.choose([]) is None


@pytest.mark.parametrize("value,expected", [("=SUM(A1)", "'=SUM(A1)"), ("+1", "'+1"), ("-2", "'-2"), ("@cmd", "'@cmd"), ("plain", "plain"), (3, 3)])
def test_csv_formula_injection(value, expected) -> None:
    assert safe_cell(value) == expected


def test_attachment_sniffing() -> None:
    assert _sniff_ok("image/png", b"\x89PNG\r\n\x1a\n....")
    assert not _sniff_ok("image/png", b"GIF89a")
    assert _sniff_ok("application/pdf", b"%PDF-1.7")
    assert not _sniff_ok("text/plain", b"\xff\xfe\x00bad")
    assert not _sniff_ok("text/html", b"<html>")


def test_access_token_roundtrip_and_hashing() -> None:
    token = create_access_token(user_id=7, family_id="fam", roles=["AGENT"])
    claims = decode_access_token(token)
    assert claims["sub"] == "7" and claims["sid"] == "fam" and claims["roles"] == ["AGENT"]
    assert tokens_match("abc", sha256_hex("abc")) and not tokens_match(None, sha256_hex("abc")) and not tokens_match("abd", sha256_hex("abc"))


def test_idempotency_hash_is_order_independent() -> None:
    assert _request_hash({"a": 1, "b": 2}) == _request_hash({"b": 2, "a": 1}) != _request_hash({"a": 1, "b": 3})


def test_pii_redaction_and_negation() -> None:
    red = redact_pii("my card 4111 1111 1111 1111, mail me at jo@example.com, IBAN GB82WEST12345698765432")
    assert "4111" not in red and "jo@example.com" not in red and "GB82" not in red
    assert "not" in lexical_tokens("my card didn't arrive")
