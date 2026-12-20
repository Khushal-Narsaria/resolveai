"""/tickets: create, list, detail, update, messages, attachments, assignment, transitions, feedback,
recommendations (matches) and duplicates."""

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Header, Query, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import rate_limit
from app.core.errors import NotFound, Unprocessable
from app.dependencies import current_user, get_db
from app.models import Agent, Customer, DuplicateTicket, Role, Ticket, TicketAttachment, TicketHistory, UserRole
from app.repositories import tickets as repo
from app.schemas.common import Page
from app.schemas.tickets import (
    AssignIn,
    AttachmentOut,
    DecisionIn,
    DuplicateDecisionIn,
    FeedbackIn,
    MessageIn,
    MessageOut,
    TicketCreateIn,
    TicketDetailOut,
    TicketOut,
    TicketPatchIn,
    TransitionIn,
)
from app.services import audit, retrieval
from app.services import tickets as service
from app.services.security import AuthContext, can_work_ticket, get_visible_ticket

router = APIRouter(tags=["tickets"])


def _allowed_transitions(db: Session, ctx: AuthContext, ticket: Ticket) -> list[str]:
    """What this caller may do next (the same guards as services.tickets.transition), so the UI offers only real options."""
    allowed = set(service.TRANSITIONS.get(ticket.status, set()))
    owner = ctx.customer_id is not None and ctx.customer_id == ticket.customer_id
    if "OPEN" in allowed:
        window_open = ticket.resolved_at is not None and datetime.now(UTC) - ticket.resolved_at <= timedelta(days=get_settings().reopen_window_days)
        if not (ctx.has("tickets.reopen") and (ctx.is_admin or owner) and window_open):
            allowed.discard("OPEN")
    if not ctx.is_staff:
        return sorted(allowed & {"OPEN", "CLOSED"})
    if not (ctx.is_admin or can_work_ticket(ctx, ticket, db)):
        return []
    if not ctx.has("tickets.escalate"):
        allowed.discard("ESCALATED")
    return sorted(allowed)


def _detail(db: Session, ctx: AuthContext, ticket_id: int, ticket: Ticket | None = None) -> TicketDetailOut:
    """`ticket` is passed after a write the caller was allowed to make (e.g. an escalation that moves the ticket out
    of their queue), so the response describes the result even if they can no longer open the ticket."""
    ticket = ticket or get_visible_ticket(db, ctx, ticket_id)
    base = repo.enrich(db, [ticket], ctx)[0]
    history = [{"from_status": h.from_status, "to_status": h.to_status, "reason": h.reason if ctx.is_staff else None, "created_at": h.created_at}
               for h in db.scalars(select(TicketHistory).where(TicketHistory.ticket_id == ticket.id).order_by(TicketHistory.created_at, TicketHistory.id))]
    attachments = [AttachmentOut.model_validate(a) for a in db.scalars(select(TicketAttachment).where(TicketAttachment.ticket_id == ticket.id)
                                                                         .order_by(TicketAttachment.id))]
    allowed = _allowed_transitions(db, ctx, ticket)
    return TicketDetailOut(**base, history=history, attachments=attachments, feedback=repo.feedback_for(db, ticket.id),
                           prediction=repo.latest_prediction(db, ticket) if ctx.is_staff else None, allowed_transitions=allowed)


@router.post("/tickets", response_model=TicketDetailOut, status_code=201)
def create_ticket(body: TicketCreateIn, response: Response, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db),
                  idempotency_key: str | None = Header(default=None, max_length=100)) -> TicketDetailOut:
    rate_limit.check("tickets_create", str(ctx.user_id))
    ticket, replayed = service.create_ticket(db, ctx, subject=body.subject, description=body.description, queue_code=body.category,
                                             idempotency_key=idempotency_key)
    if replayed:
        response.headers["Idempotent-Replayed"] = "true"
    db.flush()
    return _detail(db, ctx, ticket.id)


@router.get("/tickets", response_model=Page[TicketOut])
def list_tickets(
    status: list[str] | None = Query(default=None),
    queue_id: int | None = None,
    assigned: Literal["me", "none"] | None = None,
    priority: Literal["LOW", "MEDIUM", "HIGH", "URGENT"] | None = None,
    analysis_status: Literal["PENDING", "COMPLETED", "NEEDS_TRIAGE", "FAILED", "SKIPPED"] | None = None,
    sla: Literal["at_risk", "breached"] | None = None,
    q: str | None = Query(default=None, max_length=100),
    sort: Literal["created", "sla"] = "created",
    cursor: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=25, ge=1, le=100),
    ctx: AuthContext = Depends(current_user),
    db: Session = Depends(get_db),
) -> Page[TicketOut]:
    valid = {"OPEN", "ASSIGNED", "IN_PROGRESS", "WAITING_CUSTOMER", "RESOLVED", "CLOSED", "ESCALATED"}
    if status and not set(status) <= valid:
        raise Unprocessable("Unknown status filter", code="INVALID_FILTER")
    rows, next_cursor = repo.list_tickets(db, ctx, status=status, queue_id=queue_id, assigned=assigned, priority=priority, q=q,
                                          analysis_status=analysis_status, sort=sort, cursor=cursor, limit=limit, sla=sla)
    return Page[TicketOut](items=[TicketOut(**r) for r in repo.enrich(db, rows, ctx)], next_cursor=next_cursor)


@router.get("/tickets/{ticket_id}", response_model=TicketDetailOut)
def get_ticket(ticket_id: int, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> TicketDetailOut:
    return _detail(db, ctx, ticket_id)


@router.patch("/tickets/{ticket_id}", response_model=TicketDetailOut)
def patch_ticket(ticket_id: int, body: TicketPatchIn, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> TicketDetailOut:
    rate_limit.check("write", str(ctx.user_id))
    service.update_ticket(db, ctx, ticket_id, version=body.version, subject=body.subject, priority=body.priority, queue_id=body.queue_id,
                          intent_id=body.intent_id)
    db.flush()
    return _detail(db, ctx, ticket_id)


@router.post("/tickets/{ticket_id}/transition", response_model=TicketDetailOut)
def transition(ticket_id: int, body: TransitionIn, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> TicketDetailOut:
    rate_limit.check("write", str(ctx.user_id))
    ticket = service.transition(db, ctx, ticket_id, to_status=body.to_status, version=body.version, reason=body.reason,
                                resolution_summary=body.resolution_summary, resolution_article_id=body.resolution_article_id)
    db.flush()
    return _detail(db, ctx, ticket_id, ticket)


@router.post("/tickets/{ticket_id}/assign", response_model=TicketDetailOut)
def assign(ticket_id: int, body: AssignIn, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> TicketDetailOut:
    rate_limit.check("write", str(ctx.user_id))
    service.assign(db, ctx, ticket_id, agent_id=body.agent_id, version=body.version, override_reason=body.override_reason)
    db.flush()
    return _detail(db, ctx, ticket_id)


def _message_out(db: Session, rows: list[Any]) -> list[MessageOut]:
    senders = {m.sender_id for m in rows}
    names: dict[int, tuple[str, str]] = {}
    for uid, name in db.execute(select(Customer.user_id, Customer.display_name).where(Customer.user_id.in_(senders))):
        names[uid] = (name, "CUSTOMER")
    for uid, name in db.execute(select(Agent.user_id, Agent.display_name).where(Agent.user_id.in_(senders))):
        names[uid] = (name, "AGENT")
    for uid in senders - set(names):
        is_admin = db.scalar(select(Role.id).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == uid, Role.name == "ADMIN"))
        names[uid] = ("Support team", "ADMIN") if is_admin else ("Former user", "USER")
    return [MessageOut(id=m.id, ticket_id=m.ticket_id, sender_id=m.sender_id, sender_name=names[m.sender_id][0], sender_role=names[m.sender_id][1],
                       body=m.body, visibility=m.visibility, created_at=m.created_at) for m in rows]


@router.get("/tickets/{ticket_id}/messages", response_model=list[MessageOut])
def messages(ticket_id: int, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> list[MessageOut]:
    return _message_out(db, service.list_messages(db, ctx, ticket_id))


@router.post("/tickets/{ticket_id}/messages", response_model=MessageOut, status_code=201)
def post_message(ticket_id: int, body: MessageIn, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> MessageOut:
    rate_limit.check("write", str(ctx.user_id))
    msg = service.add_message(db, ctx, ticket_id, body=body.body, visibility=body.visibility)
    return _message_out(db, [msg])[0]


@router.post("/tickets/{ticket_id}/attachments", response_model=AttachmentOut, status_code=201)
async def upload(ticket_id: int, file: UploadFile = File(...), ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> AttachmentOut:
    from app.config import get_settings  # noqa: PLC0415

    rate_limit.check("upload", str(ctx.user_id))
    data = await file.read(get_settings().attachment_max_bytes + 1)
    att = service.add_attachment(db, ctx, ticket_id, filename=file.filename or "attachment", mime=(file.content_type or "").split(";")[0].strip(),
                                 data=data)
    return AttachmentOut.model_validate(att)


@router.get("/attachments/{attachment_id}/url")
def attachment_url(attachment_id: int, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    url, expires = service.signed_url(db, ctx, attachment_id)
    return {"url": url, "expires_at": expires}


@router.get("/attachments/{attachment_id}/download", include_in_schema=False)
def attachment_download(attachment_id: int, expires: int, sig: str = Query(max_length=64), db: Session = Depends(get_db)) -> FileResponse:
    att, path = service.verify_signed(db, attachment_id, expires, sig)
    if not path.exists():
        raise NotFound("Attachment not found")
    return FileResponse(path, media_type=att.mime, filename=att.filename,
                        headers={"Content-Disposition": f'attachment; filename="{att.filename}"', "X-Content-Type-Options": "nosniff",
                                 "Content-Security-Policy": "default-src 'none'; sandbox"})


@router.post("/tickets/{ticket_id}/feedback", status_code=201)
def feedback(ticket_id: int, body: FeedbackIn, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    row = service.submit_feedback(db, ctx, ticket_id, rating=body.rating, feedback=body.feedback)
    return {"ticket_id": ticket_id, "rating": row.rating, "feedback": row.feedback}


# ---------- recommendations ----------
@router.get("/tickets/{ticket_id}/matches", tags=["recommendations"])
def matches(ticket_id: int, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return retrieval.ticket_matches(db, ctx, ticket_id)


@router.get("/matches/{match_id}/explain", tags=["recommendations"])
def explain(match_id: int, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return retrieval.explain(db, ctx, match_id)


@router.post("/matches/{match_id}/decision", tags=["recommendations"])
def decision(match_id: int, body: DecisionIn, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    m = retrieval.decide(db, ctx, match_id, decision=body.decision, reason=body.reason, note=body.note)
    return {"id": m.id, "decision": m.decision, "decision_reason": m.decision_reason, "decided_at": m.decided_at}


@router.get("/tickets/{ticket_id}/duplicates", tags=["recommendations"])
def ticket_duplicates(ticket_id: int, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    ctx.require("duplicates.review")
    ticket = get_visible_ticket(db, ctx, ticket_id)
    rows = db.execute(select(DuplicateTicket).where(DuplicateTicket.ticket_id == ticket.id).order_by(DuplicateTicket.score.desc())).scalars()
    out = []
    for d in rows:
        try:  # candidates outside the viewer's scope are not disclosed
            cand = get_visible_ticket(db, ctx, d.candidate_id)
        except NotFound:
            continue
        out.append({"id": d.id, "candidate_id": d.candidate_id, "candidate_subject": cand.subject, "candidate_status": cand.status,
                    "score": d.score, "decision": d.decision})
    return out


@router.post("/duplicates/{duplicate_id}/decision", tags=["recommendations"])
def duplicate_decision(duplicate_id: int, body: DuplicateDecisionIn, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    from app.core.errors import Conflict  # noqa: PLC0415

    ctx.require("duplicates.review")
    dup = db.get(DuplicateTicket, duplicate_id, with_for_update=True)
    if dup is None:
        raise NotFound("Duplicate candidate not found")
    ticket = get_visible_ticket(db, ctx, dup.ticket_id, for_update=True)
    get_visible_ticket(db, ctx, dup.candidate_id)
    if not can_work_ticket(ctx, ticket, db):
        raise NotFound("Duplicate candidate not found")
    if dup.decision != "pending":
        raise Conflict("Already reviewed", code="ALREADY_DECIDED")
    dup.decision, dup.reviewed_by, dup.reviewed_at = body.decision, ctx.user_id, datetime.now(UTC)
    if body.decision == "confirmed":
        ticket.duplicate_of_id = dup.candidate_id
        ticket.version += 1
    audit.record(db, actor_id=ctx.user_id, action=f"duplicate.{body.decision}", entity_type="ticket", entity_id=ticket.id,
                 metadata={"candidate_id": dup.candidate_id, "score": dup.score}, request_id=ctx.request_id)
    return {"id": dup.id, "decision": dup.decision}
