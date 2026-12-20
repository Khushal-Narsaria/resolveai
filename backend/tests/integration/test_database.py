"""Database guarantees: constraints, the append-only audit log, the retrieval view and the vector index."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

pytestmark = pytest.mark.integration


@pytest.fixture
def db(database):
    from app.database import session_factory  # noqa: PLC0415

    session = session_factory()()
    yield session
    session.rollback()
    session.close()


def test_one_active_assignment_per_ticket(db) -> None:
    tid, agent = db.execute(text("SELECT ticket_id, agent_id FROM ticket_assignments WHERE ended_at IS NULL LIMIT 1")).one()
    with pytest.raises(IntegrityError):
        db.execute(text("INSERT INTO ticket_assignments (ticket_id, agent_id, method) VALUES (:t, :a, 'MANAGER')"), {"t": tid, "a": agent})
        db.flush()


@pytest.mark.parametrize("sql", [
    "UPDATE tickets SET status = 'DONE' WHERE id = (SELECT min(id) FROM tickets)",
    "UPDATE tickets SET resolved_at = created_at - interval '1 hour' WHERE id = (SELECT min(id) FROM tickets)",
    "UPDATE customer_feedback SET rating = 6 WHERE id = (SELECT min(id) FROM customer_feedback)",
    "UPDATE ticket_messages SET visibility = 'SECRET' WHERE id = (SELECT min(id) FROM ticket_messages)",
    "UPDATE knowledge_articles SET restricted_queue_id = NULL WHERE visibility = 'RESTRICTED'",
    "UPDATE semantic_matches SET decision = 'rejected', decision_reason = NULL WHERE id = (SELECT min(id) FROM semantic_matches)",
])
def test_check_constraints(db, sql: str) -> None:
    with pytest.raises(IntegrityError):
        db.execute(text(sql))
        db.flush()


def test_audit_log_is_append_only(db) -> None:
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("UPDATE audit_logs SET action = 'tampered' WHERE id = (SELECT min(id) FROM audit_logs)"))
    db.rollback()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("DELETE FROM audit_logs"))


def test_view_exposes_only_published_indexed_versions(db) -> None:
    stale = db.execute(text("""
        SELECT count(*) FROM authorized_active_chunks v JOIN knowledge_articles a ON a.id = v.article_id
        WHERE a.status <> 'PUBLISHED' OR v.article_version <> a.indexed_version""")).scalar()
    assert stale == 0
    retired = db.execute(text("SELECT count(*) FROM authorized_active_chunks v JOIN knowledge_articles a ON a.id = v.article_id WHERE a.status = 'RETIRED'")).scalar()
    assert retired == 0


def test_vector_search_uses_hnsw_index(db) -> None:
    db.execute(text("SET LOCAL enable_seqscan = off"))
    vec = db.execute(text("SELECT embedding::text FROM article_chunks LIMIT 1")).scalar()
    plan = "\n".join(r[0] for r in db.execute(text("EXPLAIN SELECT id FROM article_chunks ORDER BY embedding <=> CAST(:q AS vector) LIMIT 5"), {"q": vec}))
    assert "chunks_cos_idx" in plan


def test_embeddings_are_unit_length_and_384_dimensional(db) -> None:
    row = db.execute(text("SELECT vector_dims(embedding), round(vector_norm(embedding)::numeric, 3) FROM article_chunks LIMIT 1")).one()
    assert row[0] == 384 and float(row[1]) == pytest.approx(1.0, abs=1e-3)
