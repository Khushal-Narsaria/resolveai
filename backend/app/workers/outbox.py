"""Transactional outbox and live events.

Domain changes call `enqueue` inside their own transaction, so an event exists if and only if the change committed.
The dispatcher (a Celery beat task) claims unpublished rows with FOR UPDATE SKIP LOCKED, creates deduplicated
notifications, publishes WebSocket hints to Redis and schedules follow-up jobs. Events are hints: clients refetch
authoritative state through the API with their own authorization, so a duplicate or missed event cannot leak or
corrupt data.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

import redis
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.redis import get_redis
from app.models import (
    Agent,
    Customer,
    Notification,
    NotificationPreference,
    OutboxEvent,
    Queue,
    Role,
    Ticket,
    TicketAssignment,
    User,
    UserRole,
)

log = logging.getLogger("resolveai.outbox")

TICKET_CREATED = "ticket.created"
TICKET_REVISED = "ticket.revised"  # customer added content: analysis runs again for the new revision
TICKET_ASSIGNED = "ticket.assigned"
TICKET_STATUS = "ticket.status_changed"
TICKET_ESCALATED = "ticket.escalated"
MESSAGE_CREATED = "message.created"
TICKET_ANALYZED = "ticket.analyzed"
ARTICLE_PUBLISHED = "article.published"
ATTACHMENT_UPLOADED = "attachment.uploaded"
REPORT_REQUESTED = "report.requested"
REPORT_READY = "report.ready"
SLA_AT_RISK = "sla.at_risk"


def enqueue(db: Session, event_type: str, payload: dict[str, Any], dedup_key: str) -> None:
    """Insert once per dedup key; a retried request or task cannot create a second event."""
    db.execute(insert(OutboxEvent).values(event_type=event_type, payload=payload, dedup_key=dedup_key)
               .on_conflict_do_nothing(index_elements=["dedup_key"]))


# ---------- live channels ----------
def user_channel(user_id: int) -> str:
    return f"live:user:{user_id}"


def queue_channel(queue_id: int) -> str:
    return f"live:queue:{queue_id}"


STAFF_CHANNEL = "live:staff"


def publish(channels: list[str], payload: dict[str, Any]) -> None:
    try:
        r = get_redis()
        message = json.dumps(payload, default=str)
        for ch in channels:
            r.publish(ch, message)
    except redis.RedisError:
        log.warning("live publish failed; clients fall back to polling")


# ---------- notification fan-out ----------
def _pref(db: Session, user_id: int) -> NotificationPreference | None:
    return db.get(NotificationPreference, user_id)


def _notify(db: Session, user_id: int, *, kind: str, event_type: str, entity_type: str, entity_id: Any, title: str, body: str, dedup: str) -> bool:
    pref = _pref(db, user_id)
    if pref is not None and ((kind == "assignment" and not pref.notify_assignments) or (kind == "reply" and not pref.notify_replies)
                             or (kind == "escalation" and not pref.notify_escalations)):
        return False
    new_id = db.execute(
        insert(Notification).values(recipient_id=user_id, event_type=event_type, entity_type=entity_type, entity_id=str(entity_id),
                                    title=title[:160], body=body[:500], dedup_key=dedup)
        .on_conflict_do_nothing(index_elements=["recipient_id", "dedup_key"]).returning(Notification.id)
    ).scalar_one_or_none()
    return new_id is not None


def _customer_user(db: Session, ticket: Ticket) -> int | None:
    return db.scalar(select(Customer.user_id).where(Customer.id == ticket.customer_id))


def _assigned_agent_user(db: Session, ticket_id: int) -> int | None:
    return db.scalar(select(Agent.user_id).join(TicketAssignment, TicketAssignment.agent_id == Agent.id)
                     .where(TicketAssignment.ticket_id == ticket_id, TicketAssignment.ended_at.is_(None)))


def _queue_agent_users(db: Session, queue_id: int) -> list[int]:
    return list(db.scalars(select(Agent.user_id).join(User, User.id == Agent.user_id)
                           .where(Agent.queue_id == queue_id, Agent.active.is_(True), User.active.is_(True))))


def _admin_users(db: Session) -> list[int]:
    return list(db.scalars(select(User.id).join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id)
                           .where(Role.name == "ADMIN", User.active.is_(True))))


def handle(db: Session, event: OutboxEvent) -> list[tuple[str, tuple[Any, ...]]]:
    """Apply one event: notifications plus live hints. Returns Celery tasks to schedule after commit."""
    p = event.payload
    tasks: list[tuple[str, tuple[Any, ...]]] = []
    live: list[str] = [STAFF_CHANNEL]
    ticket = db.get(Ticket, p["ticket_id"]) if "ticket_id" in p else None
    key = f"{event.event_type}:{event.id}"
    if ticket is not None:
        live.append(queue_channel(ticket.queue_id))
        cust = _customer_user(db, ticket)
        agent_user = _assigned_agent_user(db, ticket.id)
        if cust:
            live.append(user_channel(cust))
        if agent_user:
            live.append(user_channel(agent_user))
        ref = f"Ticket #{ticket.id}"
        if event.event_type in (TICKET_CREATED, TICKET_REVISED):
            tasks.append(("app.workers.tasks.analyze_ticket", (ticket.id, p["revision"])))
        elif event.event_type == TICKET_ASSIGNED:
            if agent_user:
                _notify(db, agent_user, kind="assignment", event_type=event.event_type, entity_type="ticket", entity_id=ticket.id,
                        title=f"{ref} assigned to you", body=ticket.subject, dedup=key)
            if cust and p.get("first_assignment"):
                _notify(db, cust, kind="reply", event_type=event.event_type, entity_type="ticket", entity_id=ticket.id,
                        title=f"{ref}: an agent is on it", body="Your request has been assigned to a support agent.", dedup=key)
        elif event.event_type == MESSAGE_CREATED:
            if p["visibility"] == "PUBLIC" and p["author_role"] != "CUSTOMER" and cust:
                _notify(db, cust, kind="reply", event_type=event.event_type, entity_type="ticket", entity_id=ticket.id,
                        title=f"New reply on {ref}", body=ticket.subject, dedup=key)
            elif p["author_role"] == "CUSTOMER":
                targets = [agent_user] if agent_user else _queue_agent_users(db, ticket.queue_id)
                for uid in targets:
                    if uid:
                        _notify(db, uid, kind="reply", event_type=event.event_type, entity_type="ticket", entity_id=ticket.id,
                                title=f"Customer replied on {ref}", body=ticket.subject, dedup=key)
        elif event.event_type == TICKET_STATUS:
            to = p["to_status"]
            if cust and to in ("WAITING_CUSTOMER", "RESOLVED", "CLOSED"):
                text = {"WAITING_CUSTOMER": "We need more information from you.", "RESOLVED": "Your ticket was resolved. Let us know how we did.",
                        "CLOSED": "Your ticket was closed."}[to]
                _notify(db, cust, kind="reply", event_type=event.event_type, entity_type="ticket", entity_id=ticket.id,
                        title=f"{ref} is {to.replace('_', ' ').lower()}", body=text, dedup=key)
            if to == "OPEN" and p.get("reopened"):
                for uid in _queue_agent_users(db, ticket.queue_id):
                    _notify(db, uid, kind="assignment", event_type=event.event_type, entity_type="ticket", entity_id=ticket.id,
                            title=f"{ref} was reopened", body=ticket.subject, dedup=key)
                tasks.append(("app.workers.tasks.route_ticket", (ticket.id,)))
        elif event.event_type == TICKET_ESCALATED:
            esc_queue = db.scalar(select(Queue.id).where(Queue.code == "ESCALATIONS"))
            for uid in set(_admin_users(db) + (_queue_agent_users(db, esc_queue) if esc_queue else [])):
                _notify(db, uid, kind="escalation", event_type=event.event_type, entity_type="ticket", entity_id=ticket.id,
                        title=f"{ref} escalated", body=p.get("reason", "")[:300], dedup=key)
        elif event.event_type == SLA_AT_RISK:
            for uid in {u for u in [agent_user, *_admin_users(db)] if u}:
                _notify(db, uid, kind="escalation", event_type=event.event_type, entity_type="ticket", entity_id=ticket.id,
                        title=f"{ref}: {p['sla']} SLA at risk", body=f"Due {p['due_at']}", dedup=f"sla:{ticket.id}:{p['sla']}:{uid}")
        elif event.event_type == ATTACHMENT_UPLOADED:
            tasks.append(("app.workers.tasks.scan_attachment", (p["attachment_id"],)))
    elif event.event_type == ARTICLE_PUBLISHED:
        tasks.append(("app.workers.tasks.index_article", (p["article_id"], p["version"])))
    elif event.event_type == REPORT_REQUESTED:
        tasks.append(("app.workers.tasks.generate_report", (p["report_id"],)))
    elif event.event_type == REPORT_READY:
        _notify(db, p["user_id"], kind="report", event_type=event.event_type, entity_type="report", entity_id=p["report_id"],
                title="Your report is ready", body=f"Report #{p['report_id']} can be downloaded for 24 hours.", dedup=key)
        live.append(user_channel(p["user_id"]))
    hint = {"type": event.event_type, "event_id": event.id, "at": datetime.now(UTC).isoformat(),
            **{k: p[k] for k in ("ticket_id", "article_id", "report_id", "to_status") if k in p}}
    event.payload = {**p, "_live": {"channels": sorted(set(live)), "hint": hint}}
    return tasks
