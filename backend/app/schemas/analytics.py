"""Analytics, reports and notification payloads."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import ORM


class ReportIn(BaseModel):
    report_type: Literal["tickets", "sla", "recommendations"]
    start: date
    end: date
    queue_id: int | None = None


class ReportOut(ORM):
    id: int
    report_type: str
    status: str
    params: dict
    row_count: int | None
    error: str | None
    created_at: datetime
    completed_at: datetime | None
    expires_at: datetime | None
    download_url: str | None = None


class NotificationOut(ORM):
    id: int
    event_type: str
    entity_type: str
    entity_id: str
    title: str
    body: str
    read_at: datetime | None
    created_at: datetime


class RangeQuery(BaseModel):
    start: date | None = None
    end: date | None = None
    queue_id: int | None = Field(default=None)
