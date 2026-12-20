"""Bulk-import the curated knowledge base (data/curated/articles.jsonl) and index it into pgvector.

Initial import only: each article is created as version 1, published by the given administrator and indexed in
process (the same chunking and encoder as the offline evaluation). Existing articles are skipped, so the script is
safe to re-run. Later edits go through the API (draft -> review -> publish -> background indexing).

    python scripts/ingest_articles.py --admin-email admin@resolveai.demo
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.models import ArticleVersion, Intent, KnowledgeArticle, Queue, User  # noqa: E402
from app.services import audit, inference, knowledge  # noqa: E402
from machine_learning.preprocessing.articles import load_articles, render_body  # noqa: E402


def ingest(db: Session, admin_id: int) -> tuple[int, int]:
    created = chunks = 0
    now = datetime.now(UTC)
    queues = dict(db.execute(select(Queue.code, Queue.id)).all())
    intents = dict(db.execute(select(Intent.name, Intent.id)).all())
    for art in load_articles():
        if db.scalar(select(KnowledgeArticle.id).where(KnowledgeArticle.article_key == art["article_id"])):
            continue
        restricted = queues[art["queue"]] if art["visibility"] == "RESTRICTED" else None
        a = KnowledgeArticle(article_key=art["article_id"], title=art["title"], visibility=art["visibility"], restricted_queue_id=restricted,
                             status="PUBLISHED", author_id=admin_id, intent_id=intents.get(art["intent"]), version=1, latest_version=1)
        db.add(a)
        db.flush()
        db.add(ArticleVersion(article_id=a.id, version=1, title=art["title"], body=render_body(art), status="PUBLISHED", index_status="QUEUED",
                              created_by=admin_id, reviewed_by=admin_id, submitted_at=now, published_at=now))
        db.flush()
        chunks += knowledge.index_version(db, a.id, 1, inference.embed, inference.encoder_version())
        audit.record(db, actor_id=admin_id, action="article.imported", entity_type="article", entity_id=a.id, metadata={"key": art["article_id"]})
        created += 1
    return created, chunks


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--admin-email", default="admin@resolveai.demo")
    args = parser.parse_args()
    from app.database import session_scope  # noqa: PLC0415

    with session_scope() as db:
        admin = db.scalar(select(User).where(func.lower(User.email) == args.admin_email.lower()))
        if admin is None:
            print(f"administrator {args.admin_email} not found; run scripts/seed_demo.py first", file=sys.stderr)
            return 1
        created, chunks = ingest(db, admin.id)
    print(f"imported {created} articles, {chunks} chunks indexed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
