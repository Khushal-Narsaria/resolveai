"""/search/semantic, /search/keyword, /predict/category, /predict/sentiment and /detect/duplicates."""

from typing import Any

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import rate_limit
from app.core.errors import Unprocessable
from app.dependencies import current_user, get_db
from app.models import Intent, Queue, TicketEmbedding
from app.schemas.knowledge import DuplicateIn, SearchIn, TextIn
from app.services import inference, retrieval
from app.services.security import AuthContext, get_visible_ticket

router = APIRouter(tags=["search"])


def _scope_permission(ctx: AuthContext) -> None:
    if not (ctx.has("knowledge.search_public") or ctx.has("knowledge.search_internal")):
        ctx.require("knowledge.search_public")


@router.post("/search/semantic")
def semantic(body: SearchIn, response: Response, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Customers search PUBLIC articles; agents also INTERNAL ones and RESTRICTED articles of their queue."""
    _scope_permission(ctx)
    rate_limit.check("search", str(ctx.user_id))
    outcome = retrieval.semantic_search(db, ctx, body.query, body.k, mode=body.mode)
    response.headers["Cache-Control"] = "no-store"
    return retrieval.outcome_dict(outcome)


@router.post("/search/keyword")
def keyword(body: SearchIn, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    _scope_permission(ctx)
    rate_limit.check("search", str(ctx.user_id))
    return retrieval.outcome_dict(retrieval.keyword_search(db, ctx, body.query, body.k))


@router.post("/predict/category")
def predict_category(body: TextIn, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    ctx.require("predict.use")
    rate_limit.check("predict", str(ctx.user_id))
    p = inference.predict_intent(body.text)
    queue = db.execute(select(Queue.code).join(Intent, Intent.queue_id == Queue.id).where(Intent.name == p.intent)).scalar()
    return {"intent": p.intent, "queue": queue, "confidence": p.confidence, "routed": p.routed, "threshold": p.threshold,
            "top_k": p.top_k, "model_version": p.model_version,
            "decision": "automatic routing" if p.routed else "manual triage (confidence below the validation-tuned threshold)"}


@router.post("/predict/sentiment")
def predict_sentiment(body: TextIn, ctx: AuthContext = Depends(current_user)) -> dict[str, Any]:
    ctx.require("predict.use")
    rate_limit.check("predict", str(ctx.user_id))
    s = inference.sentiment(body.text)
    return {"label": s.label, "score": s.score, "cues": s.cues, "version": s.version,
            "note": "Lexicon heuristic for agent attention only; it never changes priority."}


@router.post("/detect/duplicates")
def detect_duplicates(body: DuplicateIn, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Open tickets of the same customer that are probably the same issue (threshold tuned for precision >= 0.90)."""
    ctx.require("duplicates.review")
    rate_limit.check("predict", str(ctx.user_id))
    if body.ticket_id is None:
        raise Unprocessable("Provide ticket_id", code="TICKET_REQUIRED")
    ticket = get_visible_ticket(db, ctx, body.ticket_id)
    model = inference.encoder_version()
    stored = db.scalar(select(TicketEmbedding.embedding).where(TicketEmbedding.ticket_id == ticket.id, TicketEmbedding.embedding_model == model)
                       .order_by(TicketEmbedding.content_revision.desc()).limit(1))
    import numpy as np  # noqa: PLC0415

    vec = np.asarray(stored, dtype=np.float32) if stored is not None else inference.embed([body.text or retrieval.ticket_text(db, ticket)])[0]
    cands = retrieval.duplicate_candidates(db, vector=vec, exclude_ticket=ticket.id, customer_id=ticket.customer_id)
    return {"ticket_id": ticket.id, "threshold": inference.retrieval_config()["duplicate_threshold"], "candidates": cands}
