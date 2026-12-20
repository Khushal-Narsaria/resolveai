"""Audit trail: written in the caller's transaction, so the audit row commits or rolls back with the change.
Metadata is redacted (secrets by key, PII patterns in free text) and the table is append-only (database trigger)."""

from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import redact
from app.models import AuditLog


def record(
    db: Session,
    *,
    actor_id: int | None,
    action: str,
    entity_type: str,
    entity_id: Any,
    metadata: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> None:
    db.add(AuditLog(actor_id=actor_id, action=action, entity_type=entity_type, entity_id=str(entity_id),
                    meta=redact(metadata or {}), request_id=request_id))
