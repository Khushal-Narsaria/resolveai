"""Knowledge base: articles, their versions and the embedded chunks used for retrieval."""

from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

ARTICLE_STATUSES = ("DRAFT", "IN_REVIEW", "PUBLISHED", "RETIRED")
VERSION_STATUSES = ("DRAFT", "IN_REVIEW", "PUBLISHED", "SUPERSEDED", "REJECTED", "RETIRED")
INDEX_STATUSES = ("NOT_INDEXED", "QUEUED", "INDEXING", "INDEXED", "FAILED")
VISIBILITIES = ("PUBLIC", "INTERNAL", "RESTRICTED")


class KnowledgeArticle(Base):
    """`version` is the published (approved) version; `indexed_version` is the version whose chunks are searchable.
    The authorized_active_chunks view joins on indexed_version, so a newly approved version replaces the old one
    atomically once indexing finishes."""

    __tablename__ = "knowledge_articles"
    __table_args__ = (
        CheckConstraint("status IN ('DRAFT','IN_REVIEW','PUBLISHED','RETIRED')", name="status_valid"),
        CheckConstraint("visibility IN ('PUBLIC','INTERNAL','RESTRICTED')", name="visibility_valid"),
        CheckConstraint("(visibility = 'RESTRICTED') = (restricted_queue_id IS NOT NULL)", name="restricted_has_queue"),
        CheckConstraint("version >= 0 AND latest_version >= version", name="versions_ordered"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    article_key: Mapped[str] = mapped_column(String(24), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    visibility: Mapped[str] = mapped_column(String(12))
    restricted_queue_id: Mapped[int | None] = mapped_column(ForeignKey("queues.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(12), default="DRAFT", server_default="DRAFT")
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    intent_id: Mapped[int | None] = mapped_column(ForeignKey("intents.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    latest_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    indexed_version: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ArticleVersion(Base):
    __tablename__ = "article_versions"
    __table_args__ = (
        UniqueConstraint("article_id", "version"),
        CheckConstraint("status IN ('DRAFT','IN_REVIEW','PUBLISHED','SUPERSEDED','REJECTED','RETIRED')", name="status_valid"),
        CheckConstraint("index_status IN ('NOT_INDEXED','QUEUED','INDEXING','INDEXED','FAILED')", name="index_status_valid"),
        CheckConstraint("length(body) BETWEEN 1 AND 20000", name="body_length"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("knowledge_articles.id", ondelete="RESTRICT"))
    version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="DRAFT", server_default="DRAFT")
    index_status: Mapped[str] = mapped_column(String(12), default="NOT_INDEXED", server_default="NOT_INDEXED")
    index_error: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ArticleChunk(Base):
    __tablename__ = "article_chunks"
    __table_args__ = (
        UniqueConstraint("article_id", "article_version", "chunk_no", "embedding_model"),
        Index("chunks_cos_idx", "embedding", postgresql_using="hnsw", postgresql_ops={"embedding": "vector_cosine_ops"}),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("knowledge_articles.id", ondelete="RESTRICT"))
    article_version: Mapped[int] = mapped_column(Integer)
    chunk_no: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(384))
    embedding_model: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
