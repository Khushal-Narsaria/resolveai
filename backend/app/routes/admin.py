"""/users, /queues, /agents, /intents, /audit-logs and failed-job administration."""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound
from app.core.query import like_pattern
from app.dependencies import current_user, get_db, require
from app.models import Agent, AgentSkill, AuditLog, Customer, FailedJob, Intent, Queue, Role, User, UserRole
from app.schemas.auth import UserCreateIn, UserOut, UserUpdateIn
from app.schemas.common import Page
from app.services import audit, routing, security
from app.services.security import AuthContext
from app.workers.celery_app import celery
from app.workers.tasks import REPLAYABLE

router = APIRouter(tags=["admin"])


def _user_out(db: Session, u: User) -> UserOut:
    roles = sorted(db.scalars(select(Role.name).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == u.id)))
    agent = db.scalar(select(Agent).where(Agent.user_id == u.id))
    customer = db.scalar(select(Customer).where(Customer.user_id == u.id))
    queue = db.scalar(select(Queue.code).where(Queue.id == agent.queue_id)) if agent else None
    return UserOut(id=u.id, email=u.email, active=u.active, roles=roles, display_name=person.display_name if (person := agent or customer) else None,
                   queue_code=queue, is_synthetic=u.is_synthetic, created_at=u.created_at)


@router.get("/users", response_model=Page[UserOut])
def list_users(q: str | None = Query(default=None, max_length=100), role: str | None = Query(default=None, pattern="^(CUSTOMER|AGENT|ADMIN)$"),
               limit: int = Query(default=25, ge=1, le=100), offset: int = Query(default=0, ge=0, le=100_000),
               ctx: AuthContext = Depends(require("users.manage")), db: Session = Depends(get_db)) -> Page[UserOut]:
    stmt = select(User)
    if q:
        stmt = stmt.where(User.email.ilike(like_pattern(q), escape="\\"))
    if role:
        stmt = stmt.join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id).where(Role.name == role)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(User.id).limit(limit).offset(offset)).all()
    return Page[UserOut](items=[_user_out(db, u) for u in rows], total=total)


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(body: UserCreateIn, ctx: AuthContext = Depends(require("users.manage")), db: Session = Depends(get_db)) -> UserOut:
    user = security.create_staff_user(db, ctx, email=body.email, password=body.password, display_name=body.display_name, role=body.role,
                                      queue_id=body.queue_id, capacity=body.capacity)
    return _user_out(db, user)


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserUpdateIn, ctx: AuthContext = Depends(require("users.manage")), db: Session = Depends(get_db)) -> UserOut:
    return _user_out(db, security.set_user_active(db, ctx, user_id, body.active))


@router.get("/queues")
def queues(ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """Customers see the categories they can pick; staff see every queue with its SLA policy."""
    stmt = select(Queue).where(Queue.active.is_(True)).order_by(Queue.id)
    if not ctx.is_staff:
        stmt = stmt.where(Queue.customer_selectable.is_(True))
    return [{"id": q.id, "code": q.code, "name": q.name, "first_response_minutes": q.first_response_minutes,
             "resolution_hours": q.resolution_hours, "customer_selectable": q.customer_selectable} for q in db.scalars(stmt)]


@router.get("/intents")
def intents(ctx: AuthContext = Depends(require("tickets.transition")), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return [{"id": i.id, "name": i.name, "queue_id": i.queue_id, "has_articles": i.has_articles} for i in db.scalars(select(Intent).order_by(Intent.name))]


@router.get("/agents")
def agents(queue_id: int | None = None, ctx: AuthContext = Depends(require("tickets.transition")), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    stmt = select(Agent, Queue.code).join(Queue, Queue.id == Agent.queue_id).order_by(Queue.code, Agent.display_name)
    if queue_id is not None:
        stmt = stmt.where(Agent.queue_id == queue_id)
    out = []
    for a, code in db.execute(stmt):
        skills = db.execute(select(Intent.name, AgentSkill.skill_level).join(Intent, Intent.id == AgentSkill.intent_id)
                            .where(AgentSkill.agent_id == a.id)).all()
        out.append({"id": a.id, "name": a.display_name, "queue_id": a.queue_id, "queue": code, "capacity": a.capacity, "active": a.active,
                    "load": routing.agent_load(db, a.id), "skills": [{"intent": n, "level": lvl} for n, lvl in skills]})
    return out


@router.get("/audit-logs")
def audit_logs(entity_type: str | None = Query(default=None, max_length=40), entity_id: str | None = Query(default=None, max_length=64),
               action: str | None = Query(default=None, max_length=64), before_id: int | None = None, limit: int = Query(default=50, ge=1, le=200),
               ctx: AuthContext = Depends(require("audit.read")), db: Session = Depends(get_db)) -> dict[str, Any]:
    stmt = select(AuditLog)
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if before_id:
        stmt = stmt.where(AuditLog.id < before_id)
    rows = list(db.scalars(stmt.order_by(AuditLog.id.desc()).limit(limit)))
    return {"items": [{"id": r.id, "actor_id": r.actor_id, "action": r.action, "entity_type": r.entity_type, "entity_id": r.entity_id,
                       "request_id": r.request_id, "metadata": r.meta, "created_at": r.created_at} for r in rows],
            "next_before_id": rows[-1].id if len(rows) == limit else None}


@router.get("/jobs/failed")
def failed_jobs(ctx: AuthContext = Depends(require("jobs.manage")), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.scalars(select(FailedJob).order_by(FailedJob.id.desc()).limit(100))
    return [{"id": j.id, "task_name": j.task_name, "payload": j.payload, "error": j.error, "attempts": j.attempts, "created_at": j.created_at,
             "replayed_at": j.replayed_at, "replayable": j.task_name in REPLAYABLE} for j in rows]


@router.post("/jobs/failed/{job_id}/replay", status_code=202)
def replay(job_id: int, ctx: AuthContext = Depends(require("jobs.manage")), db: Session = Depends(get_db)) -> dict[str, Any]:
    job = db.get(FailedJob, job_id, with_for_update=True)
    if job is None:
        raise NotFound("Job not found")
    if job.replayed_at is not None or job.task_name not in REPLAYABLE:
        raise Conflict("This job cannot be replayed", code="NOT_REPLAYABLE")
    celery.send_task(job.task_name, args=list(REPLAYABLE[job.task_name](job.payload)))
    job.replayed_at = datetime.now(UTC)
    audit.record(db, actor_id=ctx.user_id, action="job.replayed", entity_type="failed_job", entity_id=job.id, request_id=ctx.request_id)
    return {"id": job.id, "status": "requeued"}
