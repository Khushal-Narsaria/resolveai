"""/knowledge: article list, detail, drafting, review/publication, retirement and version history."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.dependencies import current_user, get_db
from app.models import ArticleVersion, Intent, KnowledgeArticle
from app.schemas.common import Page
from app.schemas.knowledge import ArticleCreateIn, ArticleDetailOut, ArticleOut, ArticlePatchIn, RetireIn, ReviewIn, VersionOut
from app.services import knowledge as service
from app.services.security import AuthContext

router = APIRouter(tags=["knowledge"])


def _out(db: Session, a: KnowledgeArticle) -> ArticleOut:
    intent = db.scalar(select(Intent.name).where(Intent.id == a.intent_id)) if a.intent_id else None
    return ArticleOut(id=a.id, article_key=a.article_key, title=a.title, visibility=a.visibility, status=a.status, version=a.version,
                      latest_version=a.latest_version, indexed_version=a.indexed_version, intent=intent, restricted_queue_id=a.restricted_queue_id,
                      updated_at=a.updated_at)


def _detail(db: Session, ctx: AuthContext, article_id: int) -> ArticleDetailOut:
    a, v = service.get_article(db, ctx, article_id)
    return ArticleDetailOut(**_out(db, a).model_dump(), body=v.body, shown_version=v.version, shown_status=v.status, index_status=v.index_status)


@router.get("/knowledge/articles", response_model=Page[ArticleOut])
def list_articles(status: str | None = Query(default=None, pattern="^(DRAFT|IN_REVIEW|PUBLISHED|RETIRED)$"),
                  q: str | None = Query(default=None, max_length=100), limit: int = Query(default=50, ge=1, le=100),
                  offset: int = Query(default=0, ge=0, le=10_000), ctx: AuthContext = Depends(current_user),
                  db: Session = Depends(get_db)) -> Page[ArticleOut]:
    rows, total = service.list_articles(db, ctx, status=status, q=q, limit=limit, offset=offset)
    return Page[ArticleOut](items=[_out(db, a) for a in rows], total=total)


@router.get("/knowledge/articles/{article_id}", response_model=ArticleDetailOut)
def get_article(article_id: int, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> ArticleDetailOut:
    return _detail(db, ctx, article_id)


@router.post("/knowledge/articles", response_model=ArticleDetailOut, status_code=201)
def create_article(body: ArticleCreateIn, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> ArticleDetailOut:
    a = service.create_article(db, ctx, article_key=body.article_key, title=body.title, body=body.body, visibility=body.visibility,
                               restricted_queue=body.restricted_queue, intent=body.intent)
    db.flush()
    return _detail(db, ctx, a.id)


@router.patch("/knowledge/articles/{article_id}", response_model=ArticleDetailOut)
def patch_article(article_id: int, body: ArticlePatchIn, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> ArticleDetailOut:
    service.update_article(db, ctx, article_id, expected_version=body.latest_version, title=body.title, body=body.body,
                           visibility=body.visibility, restricted_queue=body.restricted_queue, intent=body.intent)
    db.flush()
    return _detail(db, ctx, article_id)


@router.post("/knowledge/articles/{article_id}/submit", response_model=VersionOut)
def submit(article_id: int, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> VersionOut:
    return VersionOut.model_validate(service.submit_for_review(db, ctx, article_id))


@router.post("/knowledge/articles/{article_id}/publish", response_model=VersionOut)
def publish(article_id: int, body: ReviewIn, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> VersionOut:
    """Review decision on the version in review: approve publishes it (and queues indexing), otherwise it is rejected."""
    return VersionOut.model_validate(service.review(db, ctx, article_id, approve=body.approve, note=body.note))


@router.post("/knowledge/articles/{article_id}/retire", response_model=ArticleOut)
def retire(article_id: int, body: RetireIn, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> ArticleOut:
    return _out(db, service.retire(db, ctx, article_id, body.reason))


@router.get("/knowledge/articles/{article_id}/versions", response_model=list[VersionOut])
def versions(article_id: int, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> list[VersionOut]:
    return [VersionOut.model_validate(v) for v in service.versions(db, ctx, article_id)]


@router.get("/knowledge/articles/{article_id}/versions/{version}", response_model=dict)
def version_body(article_id: int, version: int, ctx: AuthContext = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    service.versions(db, ctx, article_id)  # authorization + existence
    v = db.scalar(select(ArticleVersion).where(ArticleVersion.article_id == article_id, ArticleVersion.version == version))
    if v is None:
        from app.core.errors import NotFound  # noqa: PLC0415

        raise NotFound("Version not found")
    return {"version": v.version, "title": v.title, "body": v.body, "status": v.status}
