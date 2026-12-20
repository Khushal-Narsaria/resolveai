"""Knowledge-base and search payloads."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import ORM

Visibility = Literal["PUBLIC", "INTERNAL", "RESTRICTED"]


class ArticleCreateIn(BaseModel):
    article_key: str = Field(pattern=r"^KB-[0-9]{3,6}$")
    title: str = Field(min_length=5, max_length=200)
    body: str = Field(min_length=20, max_length=20_000)
    visibility: Visibility = "PUBLIC"
    restricted_queue: str | None = Field(default=None, max_length=24)
    intent: str | None = Field(default=None, max_length=64)


class ArticlePatchIn(BaseModel):
    latest_version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=5, max_length=200)
    body: str | None = Field(default=None, min_length=20, max_length=20_000)
    visibility: Visibility | None = None
    restricted_queue: str | None = Field(default=None, max_length=24)
    intent: str | None = Field(default=None, max_length=64)


class ReviewIn(BaseModel):
    approve: bool
    note: str | None = Field(default=None, max_length=500)


class RetireIn(BaseModel):
    reason: str = Field(min_length=5, max_length=300)


class ArticleOut(ORM):
    id: int
    article_key: str
    title: str
    visibility: str
    status: str
    version: int
    latest_version: int
    indexed_version: int | None
    intent: str | None = None
    restricted_queue_id: int | None
    updated_at: datetime


class ArticleDetailOut(ArticleOut):
    body: str
    shown_version: int
    shown_status: str
    index_status: str


class VersionOut(ORM):
    version: int
    title: str
    status: str
    index_status: str
    created_by: int
    reviewed_by: int | None
    submitted_at: datetime | None
    published_at: datetime | None
    created_at: datetime


class SearchIn(BaseModel):
    query: str = Field(min_length=2, max_length=2000)
    k: int = Field(default=5, ge=1, le=10)
    mode: Literal["semantic", "hybrid"] | None = None


class TextIn(BaseModel):
    text: str = Field(min_length=2, max_length=10_000)


class DuplicateIn(BaseModel):
    ticket_id: int | None = None
    text: str | None = Field(default=None, min_length=2, max_length=10_000)
