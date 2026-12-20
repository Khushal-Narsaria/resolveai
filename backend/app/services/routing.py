"""Skill- and capacity-aware routing.

An agent is eligible when active, in the ticket's queue and below capacity (active assignments on unresolved
tickets). Among eligible agents: highest skill level for the ticket's intent first, then the lowest current load
ratio, then the longest time since their last assignment (fairness), then id. Assignment is protected by a
partial unique index (one active assignment per ticket) and row locks, so two routers cannot double-assign.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import and_, func, literal, select
from sqlalchemy.orm import Session

from app.models import Agent, AgentSkill, Ticket, TicketAssignment, User

ACTIVE_STATUSES = ("ASSIGNED", "IN_PROGRESS", "WAITING_CUSTOMER", "ESCALATED")


@dataclass(frozen=True)
class Candidate:
    agent_id: int
    load: int
    capacity: int
    skill: int
    last_assigned_at: datetime | None


def agent_load(db: Session, agent_id: int) -> int:
    return int(db.scalar(
        select(func.count()).select_from(TicketAssignment).join(Ticket, Ticket.id == TicketAssignment.ticket_id)
        .where(TicketAssignment.agent_id == agent_id, TicketAssignment.ended_at.is_(None), Ticket.status.in_(ACTIVE_STATUSES))
    ) or 0)


def candidates(db: Session, queue_id: int, intent_id: int | None) -> list[Candidate]:
    load = (select(TicketAssignment.agent_id, func.count().label("n")).join(Ticket, Ticket.id == TicketAssignment.ticket_id)
            .where(TicketAssignment.ended_at.is_(None), Ticket.status.in_(ACTIVE_STATUSES)).group_by(TicketAssignment.agent_id).subquery())
    last = select(TicketAssignment.agent_id, func.max(TicketAssignment.assigned_at).label("at")).group_by(TicketAssignment.agent_id).subquery()
    skill = (select(AgentSkill.agent_id, AgentSkill.skill_level).where(AgentSkill.intent_id == intent_id).subquery()
             if intent_id is not None else None)
    stmt = (select(Agent.id, Agent.capacity, func.coalesce(load.c.n, 0), last.c.at,
                   func.coalesce(skill.c.skill_level, 0) if skill is not None else literal(0))
            .join(User, User.id == Agent.user_id)
            .outerjoin(load, load.c.agent_id == Agent.id).outerjoin(last, last.c.agent_id == Agent.id)
            .where(Agent.queue_id == queue_id, Agent.active.is_(True), User.active.is_(True)))
    if skill is not None:
        stmt = stmt.outerjoin(skill, skill.c.agent_id == Agent.id)
    out = [Candidate(agent_id=a, capacity=c, load=int(n), last_assigned_at=at, skill=int(s)) for a, c, n, at, s in db.execute(stmt)]
    return [c for c in out if c.load < c.capacity]


def choose(cands: list[Candidate]) -> Candidate | None:
    if not cands:
        return None
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    return sorted(cands, key=lambda c: (-c.skill, c.load / c.capacity, c.last_assigned_at or epoch, c.agent_id))[0]


def active_assignment(db: Session, ticket_id: int) -> TicketAssignment | None:
    return db.scalar(select(TicketAssignment).where(and_(TicketAssignment.ticket_id == ticket_id, TicketAssignment.ended_at.is_(None))))
