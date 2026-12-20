"""Ticket lifecycle: creation, the state machine, assignment, conversation, attachments and feedback.

State machine (anything else is rejected with 409 INVALID_TRANSITION):
    OPEN -> ASSIGNED (assignment only)          ASSIGNED -> IN_PROGRESS
    IN_PROGRESS -> WAITING_CUSTOMER | RESOLVED  WAITING_CUSTOMER -> IN_PROGRESS
    RESOLVED -> CLOSED | OPEN (reopen)          any active state -> ESCALATED (reason required)
    ESCALATED -> ASSIGNED (assignment in the escalations queue)
Writes that change a ticket take the row lock and compare the client's `version` (optimistic concurrency): a stale
version returns 409 VERSION_CONFLICT instead of silently overwriting someone else's change.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.models import (
    Agent,
    CustomerFeedback,
    IdempotencyKey,
    Intent,
    KnowledgeArticle,
    Queue,
    Ticket,
    TicketAssignment,
    TicketAttachment,
    TicketHistory,
    TicketMessage,
)
from app.services import audit, routing
from app.services.security import AuthContext, can_work_ticket, get_visible_ticket
from app.workers import outbox

TRANSITIONS: dict[str, set[str]] = {
    "OPEN": {"ESCALATED"},
    "ASSIGNED": {"IN_PROGRESS", "ESCALATED"},
    "IN_PROGRESS": {"WAITING_CUSTOMER", "RESOLVED", "ESCALATED"},
    "WAITING_CUSTOMER": {"IN_PROGRESS", "ESCALATED"},
    "RESOLVED": {"CLOSED", "OPEN"},
    "ESCALATED": set(),
    "CLOSED": set(),
}
ACTIVE = {"OPEN", "ASSIGNED", "IN_PROGRESS", "WAITING_CUSTOMER", "ESCALATED"}
ALLOWED_MIME = {
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "application/pdf": (b"%PDF-",),
    "text/plain": (),
}
EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


def _now() -> datetime:
    return datetime.now(UTC)


def _check_version(ticket: Ticket, version: int) -> None:
    if ticket.version != version:
        raise Conflict("The ticket was changed by someone else; reload and try again", code="VERSION_CONFLICT",
                       details={"current_version": ticket.version})


def _history(db: Session, ticket: Ticket, from_status: str | None, to_status: str, actor_id: int | None, reason: str | None = None) -> None:
    db.add(TicketHistory(ticket_id=ticket.id, from_status=from_status, to_status=to_status, actor_id=actor_id, reason=reason))


def _bump(ticket: Ticket) -> None:
    ticket.version += 1
    ticket.updated_at = _now()


# ---------- idempotency ----------
def _request_hash(body: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def idempotent_replay(db: Session, actor_id: int, key: str | None, body: dict[str, Any]) -> str | None:
    """Returns the stored response reference for a repeated key, None for a new key; 409 if the key was used with
    a different body."""
    if not key:
        return None
    row = db.scalar(select(IdempotencyKey).where(IdempotencyKey.actor_id == actor_id, IdempotencyKey.key == key))
    if row is None or row.expires_at <= _now():
        return None
    if row.request_hash != _request_hash(body):
        raise Conflict("Idempotency-Key was already used with a different request", code="IDEMPOTENCY_KEY_REUSED")
    return row.response_ref


def remember_idempotency(db: Session, actor_id: int, key: str | None, body: dict[str, Any], response_ref: str, status_code: int) -> None:
    if not key:
        return
    db.add(IdempotencyKey(actor_id=actor_id, key=key, request_hash=_request_hash(body), response_ref=response_ref,
                          status_code=status_code, expires_at=_now() + timedelta(hours=24)))


# ---------- creation ----------
def create_ticket(db: Session, ctx: AuthContext, *, subject: str, description: str, queue_code: str | None, idempotency_key: str | None) -> tuple[Ticket, bool]:
    """Returns (ticket, replayed)."""
    ctx.require("tickets.create")
    if ctx.customer_id is None:
        raise Forbidden("Only customers can open tickets")
    body = {"subject": subject, "description": description, "queue": queue_code}
    ref = idempotent_replay(db, ctx.user_id, idempotency_key, body)
    if ref is not None:
        ticket = db.get(Ticket, int(ref))
        assert ticket is not None
        return ticket, True
    queue = db.scalar(select(Queue).where(Queue.code == (queue_code or "TRIAGE"), Queue.active.is_(True)))
    if queue is None or (queue_code is not None and not queue.customer_selectable):
        raise Unprocessable("Unknown support category", code="UNKNOWN_QUEUE")
    now = _now()
    ml = get_settings().ml_enabled
    ticket = Ticket(customer_id=ctx.customer_id, queue_id=queue.id, subject=subject, status="OPEN", priority="MEDIUM",
                    analysis_status="PENDING" if ml else "SKIPPED",
                    triage_reason=None if ml else "ML disabled: manual triage",
                    first_response_due_at=now + timedelta(minutes=queue.first_response_minutes),
                    resolution_due_at=now + timedelta(hours=queue.resolution_hours), created_at=now, updated_at=now)
    db.add(ticket)
    db.flush()
    db.add(TicketMessage(ticket_id=ticket.id, sender_id=ctx.user_id, body=description, visibility="PUBLIC"))
    _history(db, ticket, None, "OPEN", ctx.user_id)
    audit.record(db, actor_id=ctx.user_id, action="ticket.created", entity_type="ticket", entity_id=ticket.id,
                 metadata={"queue": queue.code}, request_id=ctx.request_id)
    if ml:
        outbox.enqueue(db, outbox.TICKET_CREATED, {"ticket_id": ticket.id, "revision": 1}, f"ticket-created:{ticket.id}")
    remember_idempotency(db, ctx.user_id, idempotency_key, body, str(ticket.id), 201)
    try:
        db.flush()
    except IntegrityError:  # the same key raced in another request
        db.rollback()
        raise Conflict("A request with this Idempotency-Key is already being processed", code="IDEMPOTENCY_IN_PROGRESS") from None
    return ticket, False


# ---------- updates ----------
def update_ticket(db: Session, ctx: AuthContext, ticket_id: int, *, version: int, subject: str | None, priority: str | None,
                  queue_id: int | None, intent_id: int | None) -> Ticket:
    ticket = get_visible_ticket(db, ctx, ticket_id, for_update=True)
    _check_version(ticket, version)
    changes: dict[str, Any] = {}
    if ctx.is_customer and not ctx.is_staff:
        if priority is not None or queue_id is not None or intent_id is not None:
            raise Forbidden("Customers can only edit the subject")
        if subject is not None and ticket.status not in ("OPEN", "ASSIGNED", "WAITING_CUSTOMER"):
            raise Conflict("The subject can no longer be changed", code="TICKET_LOCKED")
    elif not can_work_ticket(ctx, ticket, db):
        raise Forbidden("You can only update tickets in your queue or assigned to you")
    if ticket.status == "CLOSED":
        raise Conflict("Closed tickets cannot be changed", code="TICKET_CLOSED")
    if subject is not None and subject != ticket.subject:
        ticket.subject = subject
        ticket.content_revision += 1
        changes["subject"] = True
    if priority is not None and priority != ticket.priority:
        changes["priority"] = [ticket.priority, priority]
        ticket.priority = priority
    if intent_id is not None and intent_id != ticket.intent_id:
        if db.get(Intent, intent_id) is None:
            raise Unprocessable("Unknown intent", code="UNKNOWN_INTENT")
        changes["intent_id"] = [ticket.intent_id, intent_id]
        ticket.intent_id = intent_id
        if ticket.analysis_status == "NEEDS_TRIAGE":
            ticket.analysis_status = "COMPLETED"
            ticket.triage_reason = None
    if queue_id is not None and queue_id != ticket.queue_id:
        ctx.require("tickets.assign")  # moving between queues is a manager action
        if db.get(Queue, queue_id) is None:
            raise Unprocessable("Unknown queue", code="UNKNOWN_QUEUE")
        changes["queue_id"] = [ticket.queue_id, queue_id]
        ticket.queue_id = queue_id
    if not changes:
        return ticket
    _bump(ticket)
    audit.record(db, actor_id=ctx.user_id, action="ticket.updated", entity_type="ticket", entity_id=ticket.id, metadata=changes, request_id=ctx.request_id)
    if "subject" in changes and get_settings().ml_enabled:
        ticket.analysis_status = "PENDING"
        outbox.enqueue(db, outbox.TICKET_REVISED, {"ticket_id": ticket.id, "revision": ticket.content_revision},
                       f"ticket-revised:{ticket.id}:{ticket.content_revision}")
    return ticket


def transition(db: Session, ctx: AuthContext, ticket_id: int, *, to_status: str, version: int, reason: str | None,
               resolution_summary: str | None = None, resolution_article_id: int | None = None) -> Ticket:
    ticket = get_visible_ticket(db, ctx, ticket_id, for_update=True)
    _check_version(ticket, version)
    current = ticket.status
    if to_status not in TRANSITIONS.get(current, set()):
        raise Conflict(f"Cannot move a ticket from {current} to {to_status}", code="INVALID_TRANSITION",
                       details={"from": current, "to": to_status, "allowed": sorted(TRANSITIONS.get(current, set()))})
    now = _now()
    payload: dict[str, Any] = {"ticket_id": ticket.id, "from_status": current, "to_status": to_status}
    if to_status == "OPEN":  # reopen
        if not (ctx.has("tickets.reopen") and (ctx.is_admin or ctx.customer_id == ticket.customer_id)):
            raise Forbidden("Only the customer or an administrator can reopen a ticket")
        if ticket.resolved_at and now - ticket.resolved_at > timedelta(days=get_settings().reopen_window_days):
            raise Conflict("The reopen window has passed; please open a new ticket", code="REOPEN_WINDOW_EXPIRED")
        current_assignment = routing.active_assignment(db, ticket.id)
        if current_assignment:
            current_assignment.ended_at, current_assignment.end_reason = now, "REOPENED"
        ticket.resolved_at, ticket.reopen_count = None, ticket.reopen_count + 1
        payload["reopened"] = True
    elif to_status == "CLOSED":
        if not (ctx.is_admin or ctx.customer_id == ticket.customer_id or can_work_ticket(ctx, ticket, db)):
            raise Forbidden("You cannot close this ticket")
        ticket.closed_at = now
        assignment = routing.active_assignment(db, ticket.id)
        if assignment:
            assignment.ended_at, assignment.end_reason = now, "CLOSED"
    else:
        ctx.require("tickets.transition")
        if not can_work_ticket(ctx, ticket, db):
            raise Forbidden("You can only work tickets in your queue or assigned to you")
        if to_status == "ESCALATED":
            if not reason or len(reason.strip()) < 5:
                raise Unprocessable("Escalation needs a reason", code="REASON_REQUIRED")
            esc = db.scalar(select(Queue).where(Queue.code == "ESCALATIONS"))
            assert esc is not None
            assignment = routing.active_assignment(db, ticket.id)
            if assignment:
                assignment.ended_at, assignment.end_reason = now, "ESCALATED"
            payload["from_queue_id"] = ticket.queue_id
            ticket.queue_id = esc.id
            payload["reason"] = reason
        elif to_status == "RESOLVED":
            if not resolution_summary or len(resolution_summary.strip()) < 10:
                raise Unprocessable("Describe the resolution (at least 10 characters)", code="RESOLUTION_REQUIRED")
            ticket.resolution_summary = resolution_summary.strip()
            if resolution_article_id is not None:
                article = db.get(KnowledgeArticle, resolution_article_id)
                if article is None or article.status != "PUBLISHED":
                    raise Unprocessable("Unknown or unpublished article", code="UNKNOWN_ARTICLE")
                ticket.resolution_article_id, ticket.resolution_article_version = article.id, article.version
            ticket.resolved_at = now
    ticket.status = to_status
    _bump(ticket)
    _history(db, ticket, current, to_status, ctx.user_id, reason)
    audit.record(db, actor_id=ctx.user_id, action=f"ticket.{to_status.lower()}", entity_type="ticket", entity_id=ticket.id,
                 metadata={"from": current, "reason": reason}, request_id=ctx.request_id)
    event = outbox.TICKET_ESCALATED if to_status == "ESCALATED" else outbox.TICKET_STATUS
    outbox.enqueue(db, event, payload, f"status:{ticket.id}:{ticket.version}")
    return ticket


def assign(db: Session, ctx: AuthContext, ticket_id: int, *, agent_id: int | None, version: int, override_reason: str | None) -> Ticket:
    """agent_id None = claim for yourself. Managers may exceed capacity only with an override reason."""
    ticket = get_visible_ticket(db, ctx, ticket_id, for_update=True)
    _check_version(ticket, version)
    if ticket.status not in ACTIVE:
        raise Conflict(f"A {ticket.status} ticket cannot be assigned", code="INVALID_TRANSITION")
    claim = agent_id is None or (ctx.agent_id is not None and agent_id == ctx.agent_id and not ctx.is_admin)
    if claim:
        ctx.require("tickets.claim")
        if ticket.queue_id != ctx.agent_queue_id:
            raise Forbidden("You can only claim tickets in your own queue")
        agent_id = ctx.agent_id
    else:
        ctx.require("tickets.assign")
    agent = db.get(Agent, agent_id, with_for_update=True)
    if agent is None or not agent.active:
        raise Unprocessable("Unknown or inactive agent", code="UNKNOWN_AGENT")
    if agent.queue_id != ticket.queue_id:
        raise Unprocessable("The agent does not work this ticket's queue", code="AGENT_NOT_IN_QUEUE")
    current = routing.active_assignment(db, ticket.id)
    if current is not None and current.agent_id == agent.id:
        return ticket
    load = routing.agent_load(db, agent.id)
    if load >= agent.capacity:
        if claim or not override_reason:
            raise Conflict("The agent is at capacity", code="AGENT_AT_CAPACITY", details={"load": load, "capacity": agent.capacity})
    now = _now()
    first = db.scalar(select(func.count()).select_from(TicketAssignment).where(TicketAssignment.ticket_id == ticket.id)) == 0
    if current is not None:
        current.ended_at, current.end_reason = now, "REASSIGNED"
        db.flush()
    method = "CLAIM" if claim else ("OVERRIDE" if load >= agent.capacity else "MANAGER")
    db.add(TicketAssignment(ticket_id=ticket.id, agent_id=agent.id, assigned_by=ctx.user_id, method=method, assigned_at=now))
    previous = ticket.status
    if ticket.status in ("OPEN", "ESCALATED"):
        ticket.status = "ASSIGNED"
        _history(db, ticket, previous, "ASSIGNED", ctx.user_id, override_reason)
    _bump(ticket)
    try:
        db.flush()
    except IntegrityError:
        raise Conflict("The ticket was assigned concurrently; reload and try again", code="ASSIGNMENT_CONFLICT") from None
    audit.record(db, actor_id=ctx.user_id, action="ticket.assigned", entity_type="ticket", entity_id=ticket.id,
                 metadata={"agent_id": agent.id, "method": method, "override_reason": override_reason}, request_id=ctx.request_id)
    outbox.enqueue(db, outbox.TICKET_ASSIGNED, {"ticket_id": ticket.id, "agent_id": agent.id, "first_assignment": first},
                   f"assigned:{ticket.id}:{ticket.version}")
    return ticket


def auto_route(db: Session, ticket_id: int) -> int | None:
    """Assign an OPEN, unassigned ticket to the best eligible agent of its queue. Used by the worker."""
    if not get_settings().auto_assign:
        return None
    ticket = db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
    if ticket is None or ticket.status != "OPEN" or routing.active_assignment(db, ticket.id) is not None:
        return None
    choice = routing.choose(routing.candidates(db, ticket.queue_id, ticket.intent_id))
    if choice is None:
        return None  # nobody has capacity: the ticket waits in the queue (visible to every agent of the queue)
    first = db.scalar(select(func.count()).select_from(TicketAssignment).where(TicketAssignment.ticket_id == ticket.id)) == 0
    db.add(TicketAssignment(ticket_id=ticket.id, agent_id=choice.agent_id, method="ROUTING"))
    ticket.status = "ASSIGNED"
    _history(db, ticket, "OPEN", "ASSIGNED", None, "automatic routing")
    _bump(ticket)
    db.flush()
    audit.record(db, actor_id=None, action="ticket.assigned", entity_type="ticket", entity_id=ticket.id,
                 metadata={"agent_id": choice.agent_id, "method": "ROUTING", "skill": choice.skill, "load": choice.load})
    outbox.enqueue(db, outbox.TICKET_ASSIGNED, {"ticket_id": ticket.id, "agent_id": choice.agent_id, "first_assignment": first},
                   f"assigned:{ticket.id}:{ticket.version}")
    return choice.agent_id


# ---------- conversation ----------
def add_message(db: Session, ctx: AuthContext, ticket_id: int, *, body: str, visibility: str) -> TicketMessage:
    ticket = get_visible_ticket(db, ctx, ticket_id, for_update=True)
    if ticket.status == "CLOSED":
        raise Conflict("This ticket is closed; open a new ticket instead", code="TICKET_CLOSED")
    author_is_customer = ctx.customer_id is not None and ctx.customer_id == ticket.customer_id
    if author_is_customer:
        if visibility != "PUBLIC":
            raise Forbidden("Customers cannot write internal notes")
        if ticket.status == "RESOLVED":
            raise Conflict("Reopen the ticket to continue the conversation", code="TICKET_RESOLVED")
    else:
        ctx.require("tickets.reply")
        if visibility == "INTERNAL":
            ctx.require("tickets.reply_internal")
        if not can_work_ticket(ctx, ticket, db):
            raise Forbidden("You can only reply on tickets in your queue or assigned to you")
    now = _now()
    message = TicketMessage(ticket_id=ticket.id, sender_id=ctx.user_id, body=body, visibility=visibility, created_at=now)
    db.add(message)
    if author_is_customer:
        ticket.content_revision += 1
        if ticket.status == "WAITING_CUSTOMER":  # the customer answered: back to the agent
            _history(db, ticket, ticket.status, "IN_PROGRESS", ctx.user_id, "customer replied")
            ticket.status = "IN_PROGRESS"
        if get_settings().ml_enabled:
            ticket.analysis_status = "PENDING"
            outbox.enqueue(db, outbox.TICKET_REVISED, {"ticket_id": ticket.id, "revision": ticket.content_revision},
                           f"ticket-revised:{ticket.id}:{ticket.content_revision}")
    elif visibility == "PUBLIC" and ticket.first_response_at is None:
        ticket.first_response_at = now
    _bump(ticket)
    db.flush()
    outbox.enqueue(db, outbox.MESSAGE_CREATED, {"ticket_id": ticket.id, "message_id": message.id, "visibility": visibility,
                                                "author_role": "CUSTOMER" if author_is_customer else ctx.primary_role}, f"message:{message.id}")
    return message


def list_messages(db: Session, ctx: AuthContext, ticket_id: int) -> list[TicketMessage]:
    ticket = get_visible_ticket(db, ctx, ticket_id)
    stmt = select(TicketMessage).where(TicketMessage.ticket_id == ticket.id).order_by(TicketMessage.created_at, TicketMessage.id)
    if not ctx.is_staff:
        stmt = stmt.where(TicketMessage.visibility == "PUBLIC")  # internal notes never reach customers
    return list(db.scalars(stmt))


# ---------- attachments ----------
def _sniff_ok(mime: str, data: bytes) -> bool:
    magic = ALLOWED_MIME.get(mime)
    if magic is None:
        return False
    if mime == "text/plain":
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return False
        return b"\x00" not in data
    return any(data.startswith(m) for m in magic)


def add_attachment(db: Session, ctx: AuthContext, ticket_id: int, *, filename: str, mime: str, data: bytes) -> TicketAttachment:
    s = get_settings()
    ticket = get_visible_ticket(db, ctx, ticket_id)
    if ticket.status == "CLOSED":
        raise Conflict("This ticket is closed", code="TICKET_CLOSED")
    if not (ctx.customer_id == ticket.customer_id or can_work_ticket(ctx, ticket, db)):
        raise Forbidden("You cannot add files to this ticket")
    if not data:
        raise Unprocessable("The file is empty", code="EMPTY_FILE")
    if len(data) > s.attachment_max_bytes:
        raise Unprocessable(f"Files are limited to {s.attachment_max_bytes // (1024 * 1024)} MB", code="FILE_TOO_LARGE")
    if not _sniff_ok(mime, data):
        raise Unprocessable("Only PNG, JPEG, PDF and plain-text files are accepted, and the content must match the type",
                            code="UNSUPPORTED_FILE_TYPE")
    safe_name = "".join(c for c in Path(filename).name if c.isalnum() or c in "._- ")[:120] or "attachment"
    key = secrets.token_hex(16)
    s.attachment_dir.mkdir(parents=True, exist_ok=True)
    (s.attachment_dir / key).write_bytes(data)  # stored outside the web root under a random name
    att = TicketAttachment(ticket_id=ticket.id, uploaded_by=ctx.user_id, storage_key=key, filename=safe_name, mime=mime,
                           size=len(data), sha256=hashlib.sha256(data).hexdigest(), scan_status="PENDING")
    db.add(att)
    db.flush()
    audit.record(db, actor_id=ctx.user_id, action="attachment.uploaded", entity_type="ticket", entity_id=ticket.id,
                 metadata={"attachment_id": att.id, "mime": mime, "size": len(data)}, request_id=ctx.request_id)
    outbox.enqueue(db, outbox.ATTACHMENT_UPLOADED, {"ticket_id": ticket.id, "attachment_id": att.id}, f"attachment:{att.id}")
    return att


def scan_attachment(db: Session, attachment_id: int) -> str:
    """Signature scan (the EICAR test string stands in for an antivirus engine in this demo). Infected files are
    deleted from storage and can never be downloaded."""
    att = db.get(TicketAttachment, attachment_id, with_for_update=True)
    if att is None or att.scan_status != "PENDING":
        return att.scan_status if att else "MISSING"
    path = get_settings().attachment_dir / att.storage_key
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        att.scan_status = "FAILED"
        return att.scan_status
    if EICAR in data:
        att.scan_status = "INFECTED"
        path.unlink(missing_ok=True)
        audit.record(db, actor_id=None, action="attachment.infected", entity_type="ticket", entity_id=att.ticket_id, metadata={"attachment_id": att.id})
    else:
        att.scan_status = "CLEAN"
    return att.scan_status


def _sign(attachment_id: int, expires: int) -> str:
    secret = get_settings().attachment_signing_secret.encode()
    return hmac.new(secret, f"att:{attachment_id}:{expires}".encode(), hashlib.sha256).hexdigest()


def signed_url(db: Session, ctx: AuthContext, attachment_id: int) -> tuple[str, int]:
    att = db.get(TicketAttachment, attachment_id)
    if att is None:
        raise NotFound("Attachment not found")
    get_visible_ticket(db, ctx, att.ticket_id)  # object-level check before a URL is ever issued
    if att.scan_status != "CLEAN":
        raise Conflict(f"The file is not available (scan status {att.scan_status})", code="ATTACHMENT_NOT_AVAILABLE")
    expires = int(time.time()) + get_settings().attachment_url_ttl_seconds
    return f"/api/v1/attachments/{att.id}/download?expires={expires}&sig={_sign(att.id, expires)}", expires


def verify_signed(db: Session, attachment_id: int, expires: int, sig: str) -> tuple[TicketAttachment, Path]:
    if expires < int(time.time()) or not hmac.compare_digest(_sign(attachment_id, expires), sig):
        raise Forbidden("The download link is invalid or has expired", code="LINK_EXPIRED")
    att = db.get(TicketAttachment, attachment_id)
    if att is None or att.scan_status != "CLEAN":
        raise NotFound("Attachment not found")
    return att, get_settings().attachment_dir / att.storage_key


# ---------- feedback ----------
def submit_feedback(db: Session, ctx: AuthContext, ticket_id: int, *, rating: int, feedback: str | None) -> CustomerFeedback:
    ctx.require("feedback.submit")
    ticket = get_visible_ticket(db, ctx, ticket_id)
    if ctx.customer_id != ticket.customer_id:
        raise NotFound("Ticket not found")
    if ticket.status not in ("RESOLVED", "CLOSED"):
        raise Conflict("Feedback can be given once the ticket is resolved", code="NOT_RESOLVED")
    row = CustomerFeedback(ticket_id=ticket.id, rating=rating, feedback=feedback)
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise Conflict("Feedback was already submitted for this ticket", code="FEEDBACK_EXISTS") from None
    audit.record(db, actor_id=ctx.user_id, action="feedback.submitted", entity_type="ticket", entity_id=ticket.id,
                 metadata={"rating": rating}, request_id=ctx.request_id)
    return row


@dataclass
class SlaState:
    first_response: str
    resolution: str


def sla_state(ticket: Ticket, now: datetime | None = None) -> SlaState:
    now = now or _now()

    def judge(done_at: datetime | None, due: datetime, total: timedelta) -> str:
        if done_at is not None:
            return "MET" if done_at <= due else "BREACHED"
        if now > due:
            return "BREACHED"
        return "AT_RISK" if (due - now) <= total * 0.25 else "ON_TRACK"

    first_total = ticket.first_response_due_at - ticket.created_at
    res_total = ticket.resolution_due_at - ticket.created_at
    return SlaState(judge(ticket.first_response_at, ticket.first_response_due_at, first_total),
                    judge(ticket.resolved_at, ticket.resolution_due_at, res_total))
