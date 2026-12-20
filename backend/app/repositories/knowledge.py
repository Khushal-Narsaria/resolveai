"""Data access for retrieval: the authorized_active_chunks view filtered by the caller's visibility scope."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class ChunkHit:
    chunk_id: int
    article_id: int
    article_key: str
    article_version: int
    title: str
    visibility: str
    text: str
    score: float


def _scope_sql(visibilities: set[str], restricted_queue: int | None, admin: bool) -> tuple[str, dict[str, object]]:
    clause = "visibility = ANY(:vis)"
    params: dict[str, object] = {"vis": sorted(visibilities)}
    if "RESTRICTED" in visibilities and not admin:
        clause += " AND (visibility <> 'RESTRICTED' OR restricted_queue_id = :rq)"
        params["rq"] = restricted_queue if restricted_queue is not None else -1
    return clause, params


def vector_candidates(db: Session, vector: np.ndarray, *, model: str, visibilities: set[str], restricted_queue: int | None,
                      admin: bool, limit: int) -> list[ChunkHit]:
    """Nearest chunks by cosine distance (HNSW index on article_chunks.embedding). Visibility is applied in SQL, before
    ranking, so text a caller may not read never enters their candidate set."""
    scope, params = _scope_sql(visibilities, restricted_queue, admin)
    db.execute(text("SET LOCAL hnsw.ef_search = 100"))
    rows = db.execute(
        text(f"""
            SELECT id, article_id, article_key, article_version, title, visibility, text,
                   1 - (embedding <=> CAST(:q AS vector)) AS score
            FROM authorized_active_chunks
            WHERE embedding_model = :model AND {scope}
            ORDER BY embedding <=> CAST(:q AS vector)
            LIMIT :limit
        """),
        {"q": "[" + ",".join(f"{v:.7f}" for v in vector.tolist()) + "]", "model": model, "limit": limit, **params},
    ).all()
    return [_hit(r, float(r[7])) for r in rows]


def _hit(r: Any, score: float) -> ChunkHit:
    return ChunkHit(chunk_id=r[0], article_id=r[1], article_key=r[2], article_version=r[3], title=r[4], visibility=r[5], text=r[6], score=score)


def authorized_chunks(db: Session, *, model: str, visibilities: set[str], restricted_queue: int | None, admin: bool) -> list[ChunkHit]:
    scope, params = _scope_sql(visibilities, restricted_queue, admin)
    rows = db.execute(
        text(f"""SELECT id, article_id, article_key, article_version, title, visibility, text, 0.0
                 FROM authorized_active_chunks WHERE embedding_model = :model AND {scope} ORDER BY id"""),
        {"model": model, **params},
    ).all()
    return [_hit(r, 0.0) for r in rows]


def corpus_signature(db: Session) -> str:
    """Changes whenever an article version is indexed, published or retired (keys the keyword-index cache)."""
    row = db.execute(text("SELECT count(*), coalesce(max(id), 0) FROM authorized_active_chunks")).one()
    status = db.execute(text("SELECT coalesce(max(updated_at)::text, '') FROM knowledge_articles")).scalar()
    return f"{row[0]}:{row[1]}:{status}"
