"""Model registry, metrics, recommendation evidence, classification output and fairness results."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ModelRegistry(Base):
    __tablename__ = "model_registry"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    task: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(80), unique=True)
    artifact_uri: Mapped[str] = mapped_column(String(300))
    sha256: Mapped[str | None] = mapped_column(String(64))
    data_hash: Mapped[str | None] = mapped_column(String(64))
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ModelMetric(Base):
    __tablename__ = "model_metrics"
    __table_args__ = (UniqueConstraint("model_id", "metric", "split"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    model_id: Mapped[int] = mapped_column(ForeignKey("model_registry.id", ondelete="CASCADE"))
    metric: Mapped[str] = mapped_column(String(48))
    value: Mapped[float] = mapped_column(Float)
    ci_low: Mapped[float | None] = mapped_column(Float)
    ci_high: Mapped[float | None] = mapped_column(Float)
    split: Mapped[str] = mapped_column(String(24))
    sample_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SemanticMatch(Base):
    """A recommendation shown to an agent and the human decision on it (evidence for evaluation)."""

    __tablename__ = "semantic_matches"
    __table_args__ = (
        UniqueConstraint("ticket_id", "ticket_revision", "model_id", "rank"),
        CheckConstraint("decision IN ('pending','accepted','rejected')", name="decision_valid"),
        CheckConstraint("decision <> 'rejected' OR decision_reason IS NOT NULL", name="rejection_has_reason"),
        CheckConstraint("rank BETWEEN 1 AND 10", name="rank_range"),
        Index("ix_semantic_matches_ticket", "ticket_id", "ticket_revision"),
        Index("ix_semantic_matches_model_decision", "model_id", "decision"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    ticket_revision: Mapped[int] = mapped_column(Integer)
    chunk_id: Mapped[int] = mapped_column(ForeignKey("article_chunks.id", ondelete="RESTRICT"))
    article_id: Mapped[int] = mapped_column(ForeignKey("knowledge_articles.id", ondelete="RESTRICT"))
    article_version: Mapped[int] = mapped_column(Integer)
    model_id: Mapped[int] = mapped_column(ForeignKey("model_registry.id", ondelete="RESTRICT"))
    rank: Mapped[int] = mapped_column(SmallInteger)
    score: Mapped[float] = mapped_column(Float)
    decision: Mapped[str] = mapped_column(String(10), default="pending", server_default="pending")
    decision_reason: Mapped[str | None] = mapped_column(String(40))
    decision_note: Mapped[str | None] = mapped_column(String(500))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ClassificationPrediction(Base):
    __tablename__ = "classification_predictions"
    __table_args__ = (
        UniqueConstraint("ticket_id", "ticket_revision", "model_id"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
        CheckConstraint("sentiment IS NULL OR sentiment IN ('negative','neutral')", name="sentiment_valid"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    ticket_revision: Mapped[int] = mapped_column(Integer)
    model_id: Mapped[int] = mapped_column(ForeignKey("model_registry.id", ondelete="RESTRICT"))
    predicted_intent_id: Mapped[int] = mapped_column(ForeignKey("intents.id", ondelete="RESTRICT"))
    confidence: Mapped[float] = mapped_column(Float)
    top_k: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    sentiment: Mapped[str | None] = mapped_column(String(10))
    sentiment_score: Mapped[float | None] = mapped_column(Float)
    routed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BiasAnalysis(Base):
    __tablename__ = "bias_analysis"
    __table_args__ = (Index("ix_bias_analysis_run", "run_id"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64))
    model_name: Mapped[str] = mapped_column(String(32))
    slice: Mapped[str] = mapped_column(String(40))
    group_name: Mapped[str] = mapped_column(String(80))
    metric: Mapped[str] = mapped_column(String(40))
    sample_count: Mapped[int] = mapped_column(Integer)
    estimate: Mapped[float] = mapped_column(Float)
    ci_low: Mapped[float | None] = mapped_column(Float)
    ci_high: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
