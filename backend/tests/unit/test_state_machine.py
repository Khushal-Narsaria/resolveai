"""The ticket state machine and SLA states (pure functions, no database)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.services.tickets import ACTIVE, TRANSITIONS, sla_state

ALL = {"OPEN", "ASSIGNED", "IN_PROGRESS", "WAITING_CUSTOMER", "RESOLVED", "CLOSED", "ESCALATED"}


def test_every_status_has_a_rule_and_closed_is_terminal() -> None:
    assert set(TRANSITIONS) == ALL
    assert TRANSITIONS["CLOSED"] == set()


@pytest.mark.parametrize("src,dst", [("OPEN", "ESCALATED"), ("ASSIGNED", "IN_PROGRESS"), ("IN_PROGRESS", "WAITING_CUSTOMER"),
                                     ("WAITING_CUSTOMER", "IN_PROGRESS"), ("IN_PROGRESS", "RESOLVED"), ("RESOLVED", "CLOSED"), ("RESOLVED", "OPEN")])
def test_allowed(src: str, dst: str) -> None:
    assert dst in TRANSITIONS[src]


@pytest.mark.parametrize("src,dst", [("OPEN", "RESOLVED"), ("OPEN", "IN_PROGRESS"), ("ASSIGNED", "RESOLVED"), ("WAITING_CUSTOMER", "RESOLVED"),
                                     ("CLOSED", "OPEN"), ("RESOLVED", "IN_PROGRESS"), ("ESCALATED", "RESOLVED")])
def test_rejected(src: str, dst: str) -> None:
    assert dst not in TRANSITIONS[src]


def test_every_active_state_can_escalate() -> None:
    assert all("ESCALATED" in TRANSITIONS[s] for s in ACTIVE - {"ESCALATED"})


def _ticket(created: datetime, fr_minutes: int = 60, res_hours: int = 24, **kw):
    return SimpleNamespace(created_at=created, first_response_due_at=created + timedelta(minutes=fr_minutes),
                           resolution_due_at=created + timedelta(hours=res_hours), first_response_at=kw.get("fr"), resolved_at=kw.get("res"))


def test_sla_states() -> None:
    now = datetime(2026, 12, 1, 12, tzinfo=UTC)
    assert sla_state(_ticket(now - timedelta(minutes=10)), now).first_response == "ON_TRACK"
    assert sla_state(_ticket(now - timedelta(minutes=50)), now).first_response == "AT_RISK"
    assert sla_state(_ticket(now - timedelta(minutes=61)), now).first_response == "BREACHED"
    t = _ticket(now - timedelta(hours=2), fr=now - timedelta(hours=1, minutes=30))
    assert sla_state(t, now).first_response == "MET"
    late = _ticket(now - timedelta(hours=30), res=now - timedelta(hours=1))
    assert sla_state(late, now).resolution == "BREACHED"
