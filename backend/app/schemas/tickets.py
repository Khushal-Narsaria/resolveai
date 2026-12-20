"""Ticket, conversation, assignment and feedback payloads."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORM

Status = Literal["OPEN", "ASSIGNED", "IN_PROGRESS", "WAITING_CUSTOMER", "RESOLVED", "CLOSED", "ESCALATED"]
Priority = Literal["LOW", "MEDIUM", "HIGH", "URGENT"]


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value.strip()


class TicketCreateIn(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=5, max_length=10_000)
    category: str | None = Field(default=None, max_length=24, description="Queue code; omitted = automatic triage")

    _s = field_validator("subject", "description")(_not_blank)


class TicketPatchIn(BaseModel):
    version: int = Field(ge=1)
    subject: str | None = Field(default=None, min_length=3, max_length=200)
    priority: Priority | None = None
    queue_id: int | None = None
    intent_id: int | None = None


class TransitionIn(BaseModel):
    to_status: Status
    version: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=500)
    resolution_summary: str | None = Field(default=None, max_length=4000)
    resolution_article_id: int | None = None


class AssignIn(BaseModel):
    version: int = Field(ge=1)
    agent_id: int | None = Field(default=None, description="Omit to claim the ticket yourself")
    override_reason: str | None = Field(default=None, max_length=300)


class MessageIn(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)
    visibility: Literal["PUBLIC", "INTERNAL"] = "PUBLIC"

    _b = field_validator("body")(_not_blank)


class MessageOut(ORM):
    id: int
    ticket_id: int
    sender_id: int
    sender_name: str | None = None
    sender_role: str | None = None
    body: str
    visibility: str
    created_at: datetime


class AttachmentOut(ORM):
    id: int
    filename: str
    mime: str
    size: int
    scan_status: str
    created_at: datetime


class FeedbackIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    feedback: str | None = Field(default=None, max_length=2000)


class SlaOut(BaseModel):
    first_response: str
    resolution: str
    first_response_due_at: datetime
    resolution_due_at: datetime


class TicketOut(ORM):
    id: int
    subject: str
    status: str
    priority: str
    version: int
    content_revision: int
    queue_id: int
    queue_code: str | None = None
    intent: str | None = None
    customer_id: int
    customer_name: str | None = None
    assignee_agent_id: int | None = None
    assignee_name: str | None = None
    analysis_status: str
    triage_reason: str | None = None
    created_at: datetime
    updated_at: datetime
    first_response_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    resolution_summary: str | None = None
    reopen_count: int
    duplicate_of_id: int | None = None
    sla: SlaOut | None = None
    is_synthetic: bool


class TicketDetailOut(TicketOut):
    history: list[dict[str, Any]] = []
    attachments: list[AttachmentOut] = []
    feedback: dict[str, Any] | None = None
    prediction: dict[str, Any] | None = None
    allowed_transitions: list[str] = []


class DecisionIn(BaseModel):
    decision: Literal["accepted", "rejected"]
    reason: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=500)


class DuplicateDecisionIn(BaseModel):
    decision: Literal["confirmed", "rejected"]
