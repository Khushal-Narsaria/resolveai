"""Authentication and user administration payloads."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.schemas.common import ORM


def _strong(value: str) -> str:
    if len(value) < 10 or value.lower() == value or value.upper() == value or not any(c.isdigit() for c in value):
        raise ValueError("use at least 10 characters with upper- and lower-case letters and a digit")
    return value


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    display_name: str = Field(min_length=1, max_length=120)

    _pw = field_validator("password")(_strong)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class MeOut(BaseModel):
    id: int
    email: str
    display_name: str
    roles: list[str]
    permissions: list[str]
    customer_id: int | None
    agent_id: int | None
    queue_id: int | None
    queue_code: str | None


class SessionOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    csrf_token: str
    user: MeOut


class UserOut(ORM):
    id: int
    email: str
    active: bool
    roles: list[str]
    display_name: str | None = None
    queue_code: str | None = None
    is_synthetic: bool
    created_at: datetime


class UserCreateIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    display_name: str = Field(min_length=1, max_length=120)
    role: Literal["AGENT", "ADMIN"]
    queue_id: int | None = None
    capacity: int = Field(default=8, ge=1, le=100)

    _pw = field_validator("password")(_strong)


class UserUpdateIn(BaseModel):
    active: bool


class PreferencesIO(BaseModel):
    live_updates: bool = True
    notify_assignments: bool = True
    notify_replies: bool = True
    notify_escalations: bool = True
