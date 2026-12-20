"""Background jobs. Delivery is at-least-once, so every task is idempotent: embeddings, predictions and
recommendations are unique per ticket revision and model, notifications per dedup key, reports by status.
Transient failures retry with exponential backoff; permanent ones land in failed_jobs for an administrator."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError

from app.core import cache
from app.core.errors import ServiceUnavailable
from app.database import session_scope
from app.models import (
    ArticleVersion,
    ClassificationPrediction,
    DuplicateTicket,
    FailedJob,
    IdempotencyKey,
    Intent,
    OutboxEvent,
    Queue,
    ReportJob,
    Ticket,
    TicketEmbedding,
)
from app.services import inference, knowledge, reports, retrieval
from app.services import tickets as ticket_service
from app.workers import outbox
from app.workers.celery_app import celery

log = logging.getLogger("resolveai.worker")
MAX_OUTBOX_ATTEMPTS = 10


def record_failure(task_name: str, task_id: str | None, payload: dict[str, Any], error: str, attempts: int) -> None:
    with session_scope() as db:
        db.add(FailedJob(task_name=task_name, task_id=task_id, payload=payload, error=error[:2000], attempts=attempts))
    log.error("job moved to failed_jobs", extra={"task": task_name, "attempts": attempts})


@celery.task(name="outbox.dispatch")
def dispatch_outbox(batch: int = 200) -> int:
    """Claim committed events (SKIP LOCKED: several dispatchers are safe), apply them, then publish live hints and
    schedule follow-up tasks only after the transaction commits."""
    after_commit: list[tuple[str, tuple[Any, ...]]] = []
    live: list[dict[str, Any]] = []
    handled = 0
    with session_scope() as db:
        rows = db.scalars(select(OutboxEvent).where(OutboxEvent.published_at.is_(None), OutboxEvent.attempts < MAX_OUTBOX_ATTEMPTS)
                          .order_by(OutboxEvent.id).limit(batch).with_for_update(skip_locked=True)).all()
        for row in rows:
            try:
                with db.begin_nested():
                    after_commit += outbox.handle(db, row)
                    live.append(row.payload["_live"])
                    row.published_at = datetime.now(UTC)
                    handled += 1
            except Exception as exc:  # keep the row and retry on a later tick
                row.attempts += 1
                row.last_error = f"{type(exc).__name__}: {exc}"[:500]
                if row.attempts >= MAX_OUTBOX_ATTEMPTS:
                    db.add(FailedJob(task_name="outbox.dispatch", task_id=str(row.id), payload={"event_type": row.event_type, **row.payload},
                                     error=row.last_error, attempts=row.attempts))
    if handled:
        cache.invalidate("analytics")
    for item in live:
        outbox.publish(item["channels"], item["hint"])
    for name, args in after_commit:
        celery.send_task(name, args=list(args))
    return handled


@celery.task(name="app.workers.tasks.analyze_ticket", bind=True, max_retries=4)
def analyze_ticket(self, ticket_id: int, revision: int) -> str:  # type: ignore[no-untyped-def]
    """Embed the redacted ticket text, classify intent and sentiment, store recommendations, then route."""
    try:
        with session_scope() as db:
            ticket = db.get(Ticket, ticket_id)
            if ticket is None or ticket.content_revision != revision or ticket.status == "CLOSED":
                return "stale"  # a newer revision has its own event
            text = retrieval.ticket_text(db, ticket)
            model = inference.encoder_version()
            vec = inference.embed([text])[0]
            db.execute(insert(TicketEmbedding).values(ticket_id=ticket.id, content_revision=revision, embedding_model=model, embedding=vec.tolist())
                       .on_conflict_do_nothing())
            pred = inference.predict_intent(text, vector=vec)
            senti = inference.sentiment(text)
            intent = db.scalar(select(Intent).where(Intent.name == pred.intent))
            assert intent is not None, pred.intent
            intent_model = inference.model_id(db, pred.model_version)
            db.execute(insert(ClassificationPrediction).values(
                ticket_id=ticket.id, ticket_revision=revision, model_id=intent_model, predicted_intent_id=intent.id,
                confidence=pred.confidence, top_k=pred.top_k, sentiment=senti.label, sentiment_score=senti.score, routed=pred.routed,
            ).on_conflict_do_nothing())
            outcome = retrieval.semantic_search(db, None, text, vector=vec)
            embed_model = inference.model_id(db, model)
            retrieval.store_recommendations(db, ticket, revision, outcome, embed_model)
            for cand in retrieval.duplicate_candidates(db, vector=vec, exclude_ticket=ticket.id, customer_id=ticket.customer_id):
                db.execute(insert(DuplicateTicket).values(ticket_id=ticket.id, candidate_id=cand["ticket_id"], score=cand["score"], model_id=embed_model)
                           .on_conflict_do_nothing(index_elements=["ticket_id", "candidate_id"]))
            ticket = db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
            assert ticket is not None
            unassigned_open = ticket.status == "OPEN"
            if pred.routed:
                ticket.analysis_status, ticket.triage_reason = "COMPLETED", None
                if unassigned_open and ticket.intent_id is None:
                    ticket.intent_id = intent.id
                    if intent.queue_id != ticket.queue_id:
                        queue = db.get(Queue, intent.queue_id)
                        assert queue is not None
                        ticket.queue_id = queue.id
                        ticket.first_response_due_at = ticket.created_at + timedelta(minutes=queue.first_response_minutes)
                        ticket.resolution_due_at = ticket.created_at + timedelta(hours=queue.resolution_hours)
                    ticket.version += 1
            else:
                ticket.analysis_status = "NEEDS_TRIAGE"
                ticket.triage_reason = f"low intent confidence ({pred.confidence:.2f} < {pred.threshold:.2f})"
            outbox.enqueue(db, outbox.TICKET_ANALYZED, {"ticket_id": ticket.id, "revision": revision}, f"analyzed:{ticket.id}:{revision}")
            if unassigned_open and pred.routed:
                ticket_service.auto_route(db, ticket.id)
            return ticket.analysis_status
    except ServiceUnavailable as exc:  # ML disabled or artifacts missing: manual triage fallback, no retry
        with session_scope() as db:
            db.execute(update(Ticket).where(Ticket.id == ticket_id).values(analysis_status="SKIPPED", triage_reason=f"ML unavailable: {exc.code}"))
        return "skipped"
    except OperationalError as exc:
        if self.request.retries >= self.max_retries:
            record_failure(self.name, self.request.id, {"ticket_id": ticket_id, "revision": revision}, str(exc), self.request.retries + 1)
            with session_scope() as db:
                db.execute(update(Ticket).where(Ticket.id == ticket_id).values(analysis_status="FAILED", triage_reason="analysis failed; manual triage"))
            return "failed"
        raise self.retry(exc=exc, countdown=2 ** (self.request.retries + 1)) from None
    except Exception as exc:
        record_failure(self.name, self.request.id, {"ticket_id": ticket_id, "revision": revision}, f"{type(exc).__name__}: {exc}", self.request.retries + 1)
        with session_scope() as db:
            db.execute(update(Ticket).where(Ticket.id == ticket_id).values(analysis_status="FAILED", triage_reason="analysis failed; manual triage"))
        return "failed"


@celery.task(name="app.workers.tasks.route_ticket")
def route_ticket(ticket_id: int) -> int | None:
    with session_scope() as db:
        return ticket_service.auto_route(db, ticket_id)


@celery.task(name="app.workers.tasks.index_article", bind=True, max_retries=4)
def index_article(self, article_id: int, version: int) -> int:  # type: ignore[no-untyped-def]
    try:
        with session_scope() as db:
            return knowledge.index_version(db, article_id, version, inference.embed, inference.encoder_version())
    except Exception as exc:
        if isinstance(exc, OperationalError) and self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=2 ** (self.request.retries + 1)) from None
        with session_scope() as db:
            db.execute(update(ArticleVersion).where(ArticleVersion.article_id == article_id, ArticleVersion.version == version)
                       .values(index_status="FAILED", index_error=f"{type(exc).__name__}"[:500]))
        record_failure(self.name, self.request.id, {"article_id": article_id, "version": version}, f"{type(exc).__name__}: {exc}", self.request.retries + 1)
        return 0


@celery.task(name="app.workers.tasks.scan_attachment")
def scan_attachment(attachment_id: int) -> str:
    with session_scope() as db:
        return ticket_service.scan_attachment(db, attachment_id)


@celery.task(name="app.workers.tasks.generate_report", bind=True, max_retries=2)
def generate_report(self, report_id: int) -> str:  # type: ignore[no-untyped-def]
    try:
        with session_scope() as db:
            job = reports.generate(db, report_id)
            return job.status if job else "skipped"
    except Exception as exc:
        if isinstance(exc, OperationalError) and self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=5) from None
        with session_scope() as db:
            db.execute(update(ReportJob).where(ReportJob.id == report_id).values(status="FAILED", error=type(exc).__name__))
        record_failure(self.name, self.request.id, {"report_id": report_id}, f"{type(exc).__name__}: {exc}", self.request.retries + 1)
        return "failed"


@celery.task(name="tickets.check_sla")
def check_sla() -> int:
    """Warn once per ticket and SLA when 75% of the window has elapsed without the milestone."""
    now = datetime.now(UTC)
    n = 0
    with session_scope() as db:
        active = db.scalars(select(Ticket).where(Ticket.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS", "WAITING_CUSTOMER", "ESCALATED")))).all()
        for t in active:
            state = ticket_service.sla_state(t, now)
            checks = (("first_response", state.first_response, t.first_response_due_at), ("resolution", state.resolution, t.resolution_due_at))
            for sla, value, due in checks:
                if value in ("AT_RISK", "BREACHED") and t.status != "WAITING_CUSTOMER":
                    outbox.enqueue(db, outbox.SLA_AT_RISK, {"ticket_id": t.id, "sla": sla, "state": value, "due_at": due.isoformat()},
                                   f"sla:{t.id}:{sla}:{value}")
                    n += 1
    return n


@celery.task(name="tickets.auto_close")
def auto_close() -> int:
    """Resolved tickets close automatically after the reopen window (system actor)."""
    from app.config import get_settings  # noqa: PLC0415
    from app.services.tickets import _history  # noqa: PLC0415

    cutoff = datetime.now(UTC) - timedelta(days=get_settings().auto_close_after_days)
    n = 0
    with session_scope() as db:
        due = select(Ticket).where(Ticket.status == "RESOLVED", Ticket.resolved_at < cutoff).with_for_update(skip_locked=True)
        for t in db.scalars(due):
            t.status, t.closed_at, t.version = "CLOSED", datetime.now(UTC), t.version + 1
            _history(db, t, "RESOLVED", "CLOSED", None, "auto-closed after the reopen window")
            outbox.enqueue(db, outbox.TICKET_STATUS, {"ticket_id": t.id, "from_status": "RESOLVED", "to_status": "CLOSED"},
                           f"status:{t.id}:{t.version}")
            n += 1
    return n


@celery.task(name="maintenance.housekeeping")
def housekeeping() -> dict[str, int]:
    """Expire reports (files removed), drop expired idempotency keys and old published outbox rows."""
    from app.config import get_settings  # noqa: PLC0415

    now = datetime.now(UTC)
    out = {"reports": 0, "idempotency": 0, "outbox": 0}
    with session_scope() as db:
        for job in db.scalars(select(ReportJob).where(ReportJob.status == "DONE", ReportJob.expires_at < now)):
            if job.file_path:
                (get_settings().report_dir / job.file_path).unlink(missing_ok=True)
            job.status = "EXPIRED"
            out["reports"] += 1
        out["idempotency"] = db.execute(delete(IdempotencyKey).where(IdempotencyKey.expires_at < now)).rowcount or 0
        out["outbox"] = db.execute(delete(OutboxEvent).where(OutboxEvent.published_at < now - timedelta(days=7))).rowcount or 0
    return out


REPLAYABLE = {
    "app.workers.tasks.analyze_ticket": lambda p: (p["ticket_id"], p["revision"]),
    "app.workers.tasks.index_article": lambda p: (p["article_id"], p["version"]),
    "app.workers.tasks.generate_report": lambda p: (p["report_id"],),
}
