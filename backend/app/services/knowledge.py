"""Knowledge-base lifecycle: versioned articles with review, publication, indexing and retirement.

    draft (v1) -> IN_REVIEW -> PUBLISHED -> (new draft v2 -> IN_REVIEW -> PUBLISHED, v1 SUPERSEDED) -> RETIRED
Publishing queues indexing; the new version becomes searchable only when all its chunks are embedded, at which
point `indexed_version` flips in one statement (the authorized_active_chunks view joins on it), so search never
mixes versions. A reviewer cannot approve their own draft (two-person rule).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.models import ArticleChunk, ArticleVersion, Intent, KnowledgeArticle, Queue
from app.services import audit
from app.services.security import AuthContext, visible_article_visibilities
from app.workers import outbox


def _now() -> datetime:
    return datetime.now(UTC)


def _visible(ctx: AuthContext, article: KnowledgeArticle) -> bool:
    vis, rq = visible_article_visibilities(ctx)
    if article.visibility not in vis:
        return False
    if article.visibility == "RESTRICTED" and not ctx.is_admin and article.restricted_queue_id != rq:
        return False
    return article.status == "PUBLISHED" or ctx.is_staff


def get_article(db: Session, ctx: AuthContext, article_id: int) -> tuple[KnowledgeArticle, ArticleVersion]:
    article = db.get(KnowledgeArticle, article_id)
    if article is None or not _visible(ctx, article):
        raise NotFound("Article not found")
    shown = article.version if (article.version and not ctx.is_staff) else (article.latest_version if ctx.is_staff else article.version)
    version = db.scalar(select(ArticleVersion).where(ArticleVersion.article_id == article.id, ArticleVersion.version == shown))
    assert version is not None
    return article, version


def list_articles(db: Session, ctx: AuthContext, *, status: str | None, q: str | None, limit: int, offset: int) -> tuple[list[KnowledgeArticle], int]:
    vis, rq = visible_article_visibilities(ctx)
    stmt = select(KnowledgeArticle).where(KnowledgeArticle.visibility.in_(vis))
    if not ctx.is_admin:
        stmt = stmt.where((KnowledgeArticle.visibility != "RESTRICTED") | (KnowledgeArticle.restricted_queue_id == (rq or -1)))
    if not ctx.is_staff:
        stmt = stmt.where(KnowledgeArticle.status == "PUBLISHED")
    elif status:
        stmt = stmt.where(KnowledgeArticle.status == status)
    if q:
        stmt = stmt.where(func.lower(KnowledgeArticle.title).contains(q.lower()) | func.lower(KnowledgeArticle.article_key).contains(q.lower()))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(KnowledgeArticle.article_key).limit(limit).offset(offset)).all()
    return list(rows), int(total)


def _resolve_refs(db: Session, visibility: str, restricted_queue: str | None, intent: str | None) -> tuple[int | None, int | None]:
    queue_id = None
    if visibility == "RESTRICTED":
        if not restricted_queue:
            raise Unprocessable("Restricted articles need a queue", code="QUEUE_REQUIRED")
        queue_id = db.scalar(select(Queue.id).where(Queue.code == restricted_queue))
        if queue_id is None:
            raise Unprocessable("Unknown queue", code="UNKNOWN_QUEUE")
    elif restricted_queue:
        raise Unprocessable("Only restricted articles have a queue", code="QUEUE_NOT_ALLOWED")
    intent_id = None
    if intent:
        intent_id = db.scalar(select(Intent.id).where(Intent.name == intent))
        if intent_id is None:
            raise Unprocessable("Unknown intent", code="UNKNOWN_INTENT")
    return queue_id, intent_id


def create_article(db: Session, ctx: AuthContext, *, article_key: str, title: str, body: str, visibility: str,
                   restricted_queue: str | None, intent: str | None) -> KnowledgeArticle:
    ctx.require("knowledge.draft")
    if db.scalar(select(KnowledgeArticle.id).where(KnowledgeArticle.article_key == article_key)):
        raise Conflict("An article with this key already exists", code="ARTICLE_KEY_TAKEN")
    queue_id, intent_id = _resolve_refs(db, visibility, restricted_queue, intent)
    article = KnowledgeArticle(article_key=article_key, title=title, visibility=visibility, restricted_queue_id=queue_id,
                               status="DRAFT", author_id=ctx.user_id, intent_id=intent_id, version=0, latest_version=1)
    db.add(article)
    db.flush()
    db.add(ArticleVersion(article_id=article.id, version=1, title=title, body=body, created_by=ctx.user_id))
    audit.record(db, actor_id=ctx.user_id, action="article.created", entity_type="article", entity_id=article.id,
                 metadata={"key": article_key, "visibility": visibility}, request_id=ctx.request_id)
    return article


def update_article(db: Session, ctx: AuthContext, article_id: int, *, expected_version: int, title: str | None, body: str | None,
                   visibility: str | None, restricted_queue: str | None, intent: str | None) -> KnowledgeArticle:
    """Edits go to the latest draft; editing a published article starts a new draft version."""
    ctx.require("knowledge.draft")
    article = db.get(KnowledgeArticle, article_id, with_for_update=True)
    if article is None or not _visible(ctx, article):
        raise NotFound("Article not found")
    if article.latest_version != expected_version:
        raise Conflict("The article changed; reload and try again", code="VERSION_CONFLICT", details={"latest_version": article.latest_version})
    if article.status == "RETIRED":
        raise Conflict("Retired articles cannot be edited", code="ARTICLE_RETIRED")
    latest = db.scalar(select(ArticleVersion).where(ArticleVersion.article_id == article.id, ArticleVersion.version == article.latest_version)
                       .with_for_update())
    assert latest is not None
    if latest.status in ("PUBLISHED", "REJECTED", "SUPERSEDED"):
        latest = ArticleVersion(article_id=article.id, version=article.latest_version + 1, title=latest.title, body=latest.body,
                                created_by=ctx.user_id)
        db.add(latest)
        article.latest_version += 1
    elif latest.status == "IN_REVIEW":
        raise Conflict("This version is in review; wait for the decision", code="IN_REVIEW")
    if title is not None:
        latest.title = title
    if body is not None:
        latest.body = body
    if visibility is not None or restricted_queue is not None or intent is not None:
        ctx.require("knowledge.publish")  # changing who can see an article is an administrator decision
        queue_id, intent_id = _resolve_refs(db, visibility or article.visibility, restricted_queue, intent)
        article.visibility = visibility or article.visibility
        article.restricted_queue_id = queue_id
        if intent is not None:
            article.intent_id = intent_id
    article.updated_at = _now()
    audit.record(db, actor_id=ctx.user_id, action="article.edited", entity_type="article", entity_id=article.id,
                 metadata={"version": latest.version}, request_id=ctx.request_id)
    return article


def submit_for_review(db: Session, ctx: AuthContext, article_id: int) -> ArticleVersion:
    ctx.require("knowledge.draft")
    article = db.get(KnowledgeArticle, article_id, with_for_update=True)
    if article is None or not _visible(ctx, article):
        raise NotFound("Article not found")
    latest = db.scalar(select(ArticleVersion).where(ArticleVersion.article_id == article.id, ArticleVersion.version == article.latest_version))
    assert latest is not None
    if latest.status != "DRAFT":
        raise Conflict(f"Version {latest.version} is {latest.status}, not a draft", code="INVALID_TRANSITION")
    latest.status, latest.submitted_at = "IN_REVIEW", _now()
    if article.status == "DRAFT":
        article.status = "IN_REVIEW"
    audit.record(db, actor_id=ctx.user_id, action="article.submitted", entity_type="article", entity_id=article.id,
                 metadata={"version": latest.version}, request_id=ctx.request_id)
    return latest


def review(db: Session, ctx: AuthContext, article_id: int, *, approve: bool, note: str | None, allow_self_approval: bool = False) -> ArticleVersion:
    """Approve (publish) or reject the version in review."""
    ctx.require("knowledge.publish")
    article = db.get(KnowledgeArticle, article_id, with_for_update=True)
    if article is None:
        raise NotFound("Article not found")
    pending = db.scalar(select(ArticleVersion).where(ArticleVersion.article_id == article.id, ArticleVersion.status == "IN_REVIEW").with_for_update())
    if pending is None:
        raise Conflict("No version is waiting for review", code="NOTHING_TO_REVIEW")
    if pending.created_by == ctx.user_id and not allow_self_approval:
        raise Forbidden("Another administrator must approve your own changes", code="SELF_APPROVAL")
    now = _now()
    pending.reviewed_by = ctx.user_id
    if not approve:
        pending.status = "REJECTED"
        if article.status == "IN_REVIEW":
            article.status = "DRAFT"
        audit.record(db, actor_id=ctx.user_id, action="article.rejected", entity_type="article", entity_id=article.id,
                     metadata={"version": pending.version, "note": note}, request_id=ctx.request_id)
        return pending
    db.execute(update(ArticleVersion).where(ArticleVersion.article_id == article.id, ArticleVersion.status == "PUBLISHED")
               .values(status="SUPERSEDED"))
    pending.status, pending.published_at, pending.index_status = "PUBLISHED", now, "QUEUED"
    article.version, article.status, article.title, article.updated_at = pending.version, "PUBLISHED", pending.title, now
    audit.record(db, actor_id=ctx.user_id, action="article.published", entity_type="article", entity_id=article.id,
                 metadata={"version": pending.version}, request_id=ctx.request_id)
    outbox.enqueue(db, outbox.ARTICLE_PUBLISHED, {"article_id": article.id, "version": pending.version}, f"publish:{article.id}:{pending.version}")
    return pending


def retire(db: Session, ctx: AuthContext, article_id: int, reason: str) -> KnowledgeArticle:
    ctx.require("knowledge.publish")
    article = db.get(KnowledgeArticle, article_id, with_for_update=True)
    if article is None:
        raise NotFound("Article not found")
    if article.status == "RETIRED":
        raise Conflict("Already retired", code="ARTICLE_RETIRED")
    article.status, article.updated_at = "RETIRED", _now()  # leaves the view at once: no longer retrievable
    db.execute(update(ArticleVersion).where(ArticleVersion.article_id == article.id, ArticleVersion.status == "PUBLISHED").values(status="RETIRED"))
    audit.record(db, actor_id=ctx.user_id, action="article.retired", entity_type="article", entity_id=article.id,
                 metadata={"reason": reason}, request_id=ctx.request_id)
    return article


def versions(db: Session, ctx: AuthContext, article_id: int) -> list[ArticleVersion]:
    ctx.require("knowledge.draft")
    article = db.get(KnowledgeArticle, article_id)
    if article is None or not _visible(ctx, article):
        raise NotFound("Article not found")
    return list(db.scalars(select(ArticleVersion).where(ArticleVersion.article_id == article.id).order_by(ArticleVersion.version.desc())))


def index_version(db: Session, article_id: int, version: int, embed: Any, model: str) -> int:
    """Chunk + embed one published version, then atomically make it the searchable version. Idempotent: chunks are
    unique per (article, version, chunk, model) and re-running only fills gaps."""
    from machine_learning.preprocessing.articles import chunk_text  # noqa: PLC0415

    article = db.get(KnowledgeArticle, article_id, with_for_update=True)
    av = db.scalar(select(ArticleVersion).where(ArticleVersion.article_id == article_id, ArticleVersion.version == version).with_for_update())
    if article is None or av is None or av.status not in ("PUBLISHED",) or article.version != version:
        if av is not None and av.status == "SUPERSEDED":
            av.index_status = "NOT_INDEXED"
        return 0
    av.index_status = "INDEXING"
    chunks = chunk_text(av.title, av.body)
    vectors = embed(chunks)
    for i, (txt, vec) in enumerate(zip(chunks, vectors, strict=True)):
        db.execute(insert(ArticleChunk).values(article_id=article_id, article_version=version, chunk_no=i, text=txt,
                                               embedding=vec.tolist(), embedding_model=model)
                   .on_conflict_do_nothing(index_elements=["article_id", "article_version", "chunk_no", "embedding_model"]))
    article.indexed_version = version
    article.updated_at = _now()
    av.index_status, av.index_error = "INDEXED", None
    return len(chunks)
