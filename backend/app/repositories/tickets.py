"""Ticket read models: list queries with keyset pagination and the enriched ticket representation."""

from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, func, literal, or_, select, tuple_
from sqlalchemy.orm import Session

from app.core.errors import Unprocessable
from app.core.query import like_pattern
from app.models import Agent, ClassificationPrediction, Customer, CustomerFeedback, Intent, Queue, Ticket, TicketAssignment
from app.services.security import AuthContext, visible_tickets
from app.services.tickets import sla_state


def encode_cursor(sort_value: datetime, ticket_id: int) -> str:
    return base64.urlsafe_b64encode(json.dumps([sort_value.isoformat(), ticket_id]).encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, int]:
    try:
        raw, tid = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        return datetime.fromisoformat(raw), int(tid)
    except (ValueError, TypeError, json.JSONDecodeError):
        raise Unprocessable("Invalid cursor", code="INVALID_CURSOR") from None


def list_tickets(db: Session, ctx: AuthContext, *, status: list[str] | None, queue_id: int | None, assigned: str | None, priority: str | None,
                 q: str | None, analysis_status: str | None, sort: str, cursor: str | None, limit: int,
                 sla: str | None = None) -> tuple[list[Ticket], str | None]:
    active = select(TicketAssignment.agent_id).where(TicketAssignment.ticket_id == Ticket.id, TicketAssignment.ended_at.is_(None)).scalar_subquery()
    stmt = select(Ticket).where(visible_tickets(ctx))
    if status:
        stmt = stmt.where(Ticket.status.in_(status))
    if queue_id is not None:
        stmt = stmt.where(Ticket.queue_id == queue_id)
    if priority:
        stmt = stmt.where(Ticket.priority == priority)
    if analysis_status:
        stmt = stmt.where(Ticket.analysis_status == analysis_status)
    if sla:
        # resolution SLA of unresolved tickets, same definition as services.tickets.sla_state
        now = func.now()
        open_ = Ticket.resolved_at.is_(None)
        if sla == "breached":
            stmt = stmt.where(open_, Ticket.resolution_due_at < now)
        else:  # at_risk: inside the last 25% of the resolution window and not yet breached
            stmt = stmt.where(open_, Ticket.resolution_due_at >= now,
                              Ticket.resolution_due_at - (Ticket.resolution_due_at - Ticket.created_at) * 0.25 <= now)
    if assigned == "me" and ctx.agent_id is not None:
        stmt = stmt.where(active == ctx.agent_id)
    elif assigned == "none":
        stmt = stmt.where(active.is_(None))
    if q:
        pattern = like_pattern(q)
        cond: ColumnElement[bool] = Ticket.subject.ilike(pattern, escape="\\")
        if q.isdigit():
            cond = or_(cond, Ticket.id == int(q))
        stmt = stmt.where(cond)
    key = Ticket.resolution_due_at if sort == "sla" else Ticket.created_at
    if cursor:
        value, tid = decode_cursor(cursor)
        stmt = stmt.where(tuple_(key, Ticket.id) > tuple_(literal(value), literal(tid))) if sort == "sla" else stmt.where(
            or_(key < value, and_(key == value, Ticket.id < tid)))
    stmt = stmt.order_by(key.asc(), Ticket.id.asc()) if sort == "sla" else stmt.order_by(key.desc(), Ticket.id.desc())
    rows = list(db.scalars(stmt.limit(limit + 1)))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = encode_cursor(last.resolution_due_at if sort == "sla" else last.created_at, last.id)
    return rows, next_cursor


def enrich(db: Session, tickets: list[Ticket], ctx: AuthContext) -> list[dict[str, Any]]:
    """Batch-load names and assignment for a page of tickets (no N+1 queries)."""
    if not tickets:
        return []
    ids = [t.id for t in tickets]
    queues = {q.id: q.code for q in db.scalars(select(Queue))}
    intents: dict[int, str] = {i: n for i, n in db.execute(select(Intent.id, Intent.name))}
    customers: dict[int, str] = {i: n for i, n in db.execute(select(Customer.id, Customer.display_name).where(Customer.id.in_({t.customer_id for t in tickets})))}
    assigned = {tid: (aid, name) for tid, aid, name in db.execute(
        select(TicketAssignment.ticket_id, Agent.id, Agent.display_name).join(Agent, Agent.id == TicketAssignment.agent_id)
        .where(TicketAssignment.ticket_id.in_(ids), TicketAssignment.ended_at.is_(None)))}
    out = []
    for t in tickets:
        sla = sla_state(t)
        aid, aname = assigned.get(t.id, (None, None))
        out.append({
            **{c: getattr(t, c) for c in ("id", "subject", "status", "priority", "version", "content_revision", "queue_id", "customer_id",
                                          "analysis_status", "triage_reason", "created_at", "updated_at", "first_response_at", "resolved_at",
                                          "closed_at", "resolution_summary", "reopen_count", "duplicate_of_id", "is_synthetic")},
            "queue_code": queues.get(t.queue_id), "intent": intents.get(t.intent_id) if t.intent_id else None,
            "customer_name": customers.get(t.customer_id) if ctx.is_staff else None,
            "assignee_agent_id": aid, "assignee_name": aname,
            "triage_reason": t.triage_reason if ctx.is_staff else None,
            "sla": {"first_response": sla.first_response, "resolution": sla.resolution,
                    "first_response_due_at": t.first_response_due_at, "resolution_due_at": t.resolution_due_at},
        })
    return out


def latest_prediction(db: Session, ticket: Ticket) -> dict[str, Any] | None:
    row = db.execute(select(ClassificationPrediction, Intent.name).join(Intent, Intent.id == ClassificationPrediction.predicted_intent_id)
                     .where(ClassificationPrediction.ticket_id == ticket.id)
                     .order_by(ClassificationPrediction.ticket_revision.desc(), ClassificationPrediction.id.desc()).limit(1)).first()
    if row is None:
        return None
    p, name = row
    return {"revision": p.ticket_revision, "intent": name, "confidence": p.confidence, "top_k": p.top_k, "routed": p.routed,
            "sentiment": p.sentiment, "sentiment_score": p.sentiment_score, "created_at": p.created_at}


def feedback_for(db: Session, ticket_id: int) -> dict[str, Any] | None:
    f = db.scalar(select(CustomerFeedback).where(CustomerFeedback.ticket_id == ticket_id))
    return {"rating": f.rating, "feedback": f.feedback, "created_at": f.created_at} if f else None
