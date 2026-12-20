"""Knowledge retrieval, ticket recommendations, duplicate detection and match explanations.

The production ranker and every threshold come from machine_learning/artifacts/retrieval_config.json, selected on
the validation split by scripts/evaluate_rankers.py. Results below the confidence threshold are withheld: the API
reports `abstained: true` instead of showing a weak suggestion.
"""

from __future__ import annotations

import threading
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.errors import Conflict, NotFound, Unprocessable
from app.models import ArticleChunk, KnowledgeArticle, SemanticMatch, Ticket, TicketMessage
from app.repositories import knowledge as repo
from app.services import audit, inference
from app.services.security import AuthContext, get_visible_ticket, visible_article_visibilities

REJECT_REASONS = ("IRRELEVANT", "OUTDATED", "PARTIALLY_RELEVANT", "WRONG_POLICY", "ALREADY_TRIED", "OTHER")


@dataclass(frozen=True)
class Result:
    article_id: int
    article_key: str
    article_version: int
    title: str
    visibility: str
    chunk_id: int
    passage: str
    score: float
    rank: int


@dataclass(frozen=True)
class SearchOutcome:
    results: list[Result]
    abstained: bool
    threshold: float
    ranker: str
    model: str


def _scope(ctx: AuthContext | None) -> dict[str, Any]:
    if ctx is None:  # worker context: tickets are matched against everything an agent of any queue may see
        return {"visibilities": {"PUBLIC", "INTERNAL", "RESTRICTED"}, "restricted_queue": None, "admin": True}
    vis, rq = visible_article_visibilities(ctx)
    return {"visibilities": vis, "restricted_queue": rq, "admin": ctx.is_admin}


def _best_per_article(hits: list[repo.ChunkHit], scores: list[float]) -> list[tuple[repo.ChunkHit, float]]:
    best: dict[int, tuple[repo.ChunkHit, float]] = {}
    for hit, score in zip(hits, scores, strict=True):
        if hit.article_id not in best or score > best[hit.article_id][1]:
            best[hit.article_id] = (hit, score)
    return sorted(best.values(), key=lambda hs: (-hs[1], hs[0].article_key))


def _to_results(pairs: list[tuple[repo.ChunkHit, float]], k: int) -> list[Result]:
    return [Result(h.article_id, h.article_key, h.article_version, h.title, h.visibility, h.chunk_id, h.text, round(s, 4), i + 1)
            for i, (h, s) in enumerate(pairs[:k])]


# ---------- keyword index (BM25 over the same chunk text as the offline baseline) ----------
_bm25_lock = threading.Lock()
_bm25_cache: dict[tuple[str, str], tuple[list[repo.ChunkHit], Any]] = {}


def _bm25(db: Session, scope: dict[str, Any], model: str) -> tuple[list[repo.ChunkHit], Any]:
    from machine_learning.retrieval.rankers import BM25Ranker, CorpusChunk  # noqa: PLC0415

    key = (repr(sorted(scope["visibilities"])) + f":{scope['restricted_queue']}:{scope['admin']}", repo.corpus_signature(db))
    with _bm25_lock:
        if key not in _bm25_cache:
            chunks = repo.authorized_chunks(db, model=model, **scope)
            ranker = BM25Ranker([CorpusChunk(str(c.chunk_id), str(c.article_id), c.text) for c in chunks]) if chunks else None
            if len(_bm25_cache) > 32:
                _bm25_cache.clear()
            _bm25_cache[key] = (chunks, ranker)
        return _bm25_cache[key]


def keyword_search(db: Session, ctx: AuthContext | None, query: str, k: int = 5) -> SearchOutcome:
    model = inference.encoder_version()
    chunks, ranker = _bm25(db, _scope(ctx), model)
    if ranker is None:
        return SearchOutcome([], True, 0.0, "bm25", "bm25")
    scores = ranker.chunk_scores([query])[0].tolist()
    pairs = [(h, s) for h, s in _best_per_article(chunks, scores) if s > 0]
    return SearchOutcome(_to_results(pairs, k), not pairs, 0.0, "bm25", "bm25-okapi")


def semantic_search(db: Session, ctx: AuthContext | None, query: str, k: int | None = None, *, vector: np.ndarray | None = None,
                    mode: str | None = None) -> SearchOutcome:
    cfg = inference.retrieval_config()
    k = k or int(cfg["top_k"])
    mode = mode or get_settings().retrieval_mode
    model = inference.encoder_version()
    vec = vector if vector is not None else inference.embed([query])[0]
    scope = _scope(ctx)
    hits = repo.vector_candidates(db, vec, model=model, limit=int(cfg["candidate_k"]), **scope)
    semantic = _best_per_article(hits, [h.score for h in hits])
    if mode == "hybrid":
        from machine_learning.retrieval.rankers import Ranked, reciprocal_rank_fusion  # noqa: PLC0415

        chunks, ranker = _bm25(db, scope, model)
        lexical = _best_per_article(chunks, ranker.chunk_scores([query])[0].tolist()) if ranker else []
        to_ranked = lambda pairs: [Ranked(str(h.article_id), s, str(h.chunk_id), i + 1) for i, (h, s) in enumerate(pairs)]  # noqa: E731
        hcfg = cfg["hybrid"]
        fused = reciprocal_rank_fusion([to_ranked(lexical), to_ranked(semantic)], int(hcfg["k"]), [1.0, float(hcfg["semantic_weight"])])
        by_article = {h.article_id: h for h, _ in semantic} | {h.article_id: h for h, _ in lexical if h.article_id not in {x.article_id for x, _ in semantic}}
        threshold = float(hcfg["threshold"])
        pairs = [(by_article[int(r.article_id)], r.score) for r in fused if r.score >= threshold]
        return SearchOutcome(_to_results(pairs, k), not pairs, threshold, "hybrid", f"bm25+{model}")
    threshold = float(cfg["semantic_threshold"])
    pairs = [(h, s) for h, s in semantic if s >= threshold]
    return SearchOutcome(_to_results(pairs, k), not pairs, threshold, "sbert", model)


# ---------- tickets ----------
def ticket_text(db: Session, ticket: Ticket, max_messages: int = 3) -> str:
    """Subject plus the customer's first public messages (internal notes and agent replies are excluded)."""
    from app.models import Customer  # noqa: PLC0415

    customer_user = db.scalar(select(Customer.user_id).where(Customer.id == ticket.customer_id))
    bodies = db.scalars(select(TicketMessage.body).where(TicketMessage.ticket_id == ticket.id, TicketMessage.visibility == "PUBLIC",
                                                         TicketMessage.sender_id == customer_user)
                        .order_by(TicketMessage.created_at, TicketMessage.id).limit(max_messages)).all()
    return "\n".join([ticket.subject, *bodies])


def store_recommendations(db: Session, ticket: Ticket, revision: int, outcome: SearchOutcome, model_db_id: int) -> int:
    """Persist the shown recommendations once per (ticket, revision, model, rank)."""
    from sqlalchemy.dialects.postgresql import insert  # noqa: PLC0415

    for r in outcome.results:
        db.execute(insert(SemanticMatch).values(ticket_id=ticket.id, ticket_revision=revision, chunk_id=r.chunk_id, article_id=r.article_id,
                                                article_version=r.article_version, model_id=model_db_id, rank=r.rank, score=r.score)
                   .on_conflict_do_nothing(index_elements=["ticket_id", "ticket_revision", "model_id", "rank"]))
    return len(outcome.results)


def ticket_matches(db: Session, ctx: AuthContext, ticket_id: int) -> dict[str, Any]:
    ctx.require("matches.read")
    ticket = get_visible_ticket(db, ctx, ticket_id)
    revision = db.scalar(select(SemanticMatch.ticket_revision).where(SemanticMatch.ticket_id == ticket.id)
                         .order_by(SemanticMatch.ticket_revision.desc()).limit(1))
    rows = []
    if revision is not None:
        stmt = (select(SemanticMatch, KnowledgeArticle, ArticleChunk).join(KnowledgeArticle, KnowledgeArticle.id == SemanticMatch.article_id)
                .join(ArticleChunk, ArticleChunk.id == SemanticMatch.chunk_id)
                .where(SemanticMatch.ticket_id == ticket.id, SemanticMatch.ticket_revision == revision).order_by(SemanticMatch.rank))
        vis, rq = visible_article_visibilities(ctx)
        for m, a, c in db.execute(stmt):
            if a.visibility not in vis or (a.visibility == "RESTRICTED" and not ctx.is_admin and a.restricted_queue_id != rq):
                continue  # recommendations are re-filtered for the viewer, e.g. after a reassignment
            rows.append({"id": m.id, "rank": m.rank, "score": m.score, "decision": m.decision, "decision_reason": m.decision_reason,
                         "article_id": a.id, "article_key": a.article_key, "title": a.title, "visibility": a.visibility,
                         "article_version": m.article_version, "current_version": a.version, "stale": a.version != m.article_version
                         or a.status != "PUBLISHED", "passage": c.text})
    return {"ticket_id": ticket.id, "revision": revision, "current_revision": ticket.content_revision, "analysis_status": ticket.analysis_status,
            "abstained": ticket.analysis_status == "COMPLETED" and not rows, "matches": rows}


def _match_for(db: Session, ctx: AuthContext, match_id: int, *, for_update: bool = False) -> tuple[SemanticMatch, Ticket]:
    match = db.get(SemanticMatch, match_id, with_for_update=for_update)
    if match is None:
        raise NotFound("Recommendation not found")
    ticket = get_visible_ticket(db, ctx, match.ticket_id)
    return match, ticket


def explain(db: Session, ctx: AuthContext, match_id: int) -> dict[str, Any]:
    """Why was this article recommended? Score vs threshold, shared issue concepts, the passage, and the lexical
    score for comparison. These are descriptive signals, not a causal explanation of the embedding model."""
    ctx.require("matches.read")
    from machine_learning.preprocessing.text import concept_terms, lexical_tokens  # noqa: PLC0415

    match, ticket = _match_for(db, ctx, match_id)
    article = db.get(KnowledgeArticle, match.article_id)
    chunk = db.get(ArticleChunk, match.chunk_id)
    assert article is not None and chunk is not None
    vis, rq = visible_article_visibilities(ctx)
    if article.visibility not in vis or (article.visibility == "RESTRICTED" and not ctx.is_admin and article.restricted_queue_id != rq):
        raise NotFound("Recommendation not found")
    query = ticket_text(db, ticket)
    shared = sorted(concept_terms(query) & concept_terms(chunk.text))
    from rank_bm25 import BM25Okapi  # noqa: PLC0415

    bm = BM25Okapi([lexical_tokens(chunk.text) or ["_"]]).get_scores(lexical_tokens(query))[0]
    cfg = inference.retrieval_config()
    from app.models import ModelRegistry  # noqa: PLC0415

    model = db.get(ModelRegistry, match.model_id)
    return {
        "match_id": match.id, "rank": match.rank, "score": round(match.score, 4), "threshold": cfg["semantic_threshold"],
        "margin": round(match.score - float(cfg["semantic_threshold"]), 4), "model_version": model.version if model else None,
        "article": {"id": article.id, "key": article.article_key, "title": article.title, "version": match.article_version,
                    "current_version": article.version},
        "passage": chunk.text, "shared_concepts": shared, "lexical_overlap": len(shared), "bm25_passage_score": round(float(bm), 4),
        "note": "Similarity is computed by Sentence-BERT on redacted text; shared concepts are stemmed terms present in both texts "
                "and are shown as supporting evidence only.",
    }


def decide(db: Session, ctx: AuthContext, match_id: int, *, decision: str, reason: str | None, note: str | None) -> SemanticMatch:
    ctx.require("matches.decide")
    match, ticket = _match_for(db, ctx, match_id, for_update=True)
    from app.services.security import can_work_ticket  # noqa: PLC0415

    if not can_work_ticket(ctx, ticket, db):
        raise NotFound("Recommendation not found")
    if match.decision != "pending":
        raise Conflict("A decision was already recorded for this recommendation", code="ALREADY_DECIDED")
    if decision == "rejected" and reason not in REJECT_REASONS:
        raise Unprocessable("Rejections need a reason", code="REASON_REQUIRED", details={"allowed": list(REJECT_REASONS)})
    match.decision, match.decision_reason, match.decision_note = decision, reason if decision == "rejected" else None, note
    match.decided_by, match.decided_at = ctx.user_id, datetime.now(UTC)
    audit.record(db, actor_id=ctx.user_id, action=f"recommendation.{decision}", entity_type="ticket", entity_id=ticket.id,
                 metadata={"match_id": match.id, "reason": reason}, request_id=ctx.request_id)
    return match


# ---------- duplicates ----------
def duplicate_candidates(db: Session, *, vector: np.ndarray, exclude_ticket: int | None, customer_id: int | None,
                         k: int = 5) -> list[dict[str, Any]]:
    """Open tickets of the same customer whose latest embedding is above the duplicate threshold (validation-tuned for
    precision >= 0.90). Scoping to the customer keeps one customer's text from surfacing on another's ticket."""
    threshold = float(inference.retrieval_config()["duplicate_threshold"])
    model = inference.encoder_version()
    params: dict[str, Any] = {"q": "[" + ",".join(f"{v:.7f}" for v in vector.tolist()) + "]", "model": model, "k": k * 4,
                              "exclude": exclude_ticket or -1}
    where = "t.status NOT IN ('CLOSED') AND t.id <> :exclude AND t.duplicate_of_id IS NULL"
    if customer_id is not None:
        where += " AND t.customer_id = :customer"
        params["customer"] = customer_id
    rows = db.execute(text(f"""
        SELECT t.id, t.subject, t.status, t.created_at, 1 - (e.embedding <=> CAST(:q AS vector)) AS score
        FROM ticket_embeddings e
        JOIN tickets t ON t.id = e.ticket_id
        WHERE e.embedding_model = :model AND {where}
          AND e.content_revision = (SELECT max(content_revision) FROM ticket_embeddings x
                                    WHERE x.ticket_id = e.ticket_id AND x.embedding_model = :model)
        ORDER BY e.embedding <=> CAST(:q AS vector)
        LIMIT :k
    """), params).all()
    out = [{"ticket_id": r[0], "subject": r[1], "status": r[2], "created_at": r[3].isoformat(), "score": round(float(r[4]), 4)}
           for r in rows if float(r[4]) >= threshold]
    return out[:k]


def outcome_dict(outcome: SearchOutcome) -> dict[str, Any]:
    return {"results": [asdict(r) for r in outcome.results], "abstained": outcome.abstained, "threshold": outcome.threshold,
            "ranker": outcome.ranker, "model": outcome.model}
