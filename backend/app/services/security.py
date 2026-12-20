"""Authentication and authorization.

* Passwords: Argon2id. Access tokens: short-lived HS256 JWTs (kept in memory by the browser).
* Refresh tokens: opaque, stored only as SHA-256 hashes, rotated on every use, sent in an HttpOnly cookie and paired
  with a CSRF token (double submit). Re-use of a rotated token revokes the whole session family.
* RBAC (roles -> permissions) plus object-level checks: customers see their own tickets, agents the tickets of
  their queue or assigned to them, administrators everything. Objects outside scope are reported as 404.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import ColumnElement, and_, exists, func, or_, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.errors import Conflict, Forbidden, NotFound, Unauthorized
from app.models import (
    Agent,
    Customer,
    NotificationPreference,
    Permission,
    RefreshToken,
    Role,
    RolePermission,
    Ticket,
    TicketAssignment,
    User,
    UserRole,
)
from app.services import audit

log = logging.getLogger("resolveai.auth")
_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash("timing-equalizer-not-a-real-password")
ALGORITHM = "HS256"
ESCALATIONS_QUEUE = "ESCALATIONS"


# ---------- primitives ----------
def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """Unknown users are verified against a dummy hash so timing does not reveal which e-mails exist."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def create_access_token(*, user_id: int, family_id: str, roles: list[str]) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    claims = {
        "sub": str(user_id), "sid": family_id, "roles": roles,
        "iat": int(now.timestamp()), "exp": int((now + timedelta(seconds=s.access_token_ttl_seconds)).timestamp()),
        "iss": s.jwt_issuer, "aud": s.jwt_audience, "jti": uuid.uuid4().hex,
    }
    return jwt.encode(claims, s.jwt_secret, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    """Raises jwt.PyJWTError for invalid, expired, tampered or wrong-algorithm tokens."""
    s = get_settings()
    return jwt.decode(token, s.jwt_secret, algorithms=[ALGORITHM], audience=s.jwt_audience, issuer=s.jwt_issuer,
                      options={"require": ["exp", "iat", "sub", "sid", "iss", "aud"]})


def new_opaque_token() -> str:
    return secrets.token_urlsafe(48)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def tokens_match(raw: str | None, expected_hash: str) -> bool:
    return raw is not None and hmac.compare_digest(sha256_hex(raw), expected_hash)


# ---------- authorization context ----------
@dataclass(frozen=True)
class AuthContext:
    user_id: int
    email: str
    display_name: str
    roles: frozenset[str]
    permissions: frozenset[str]
    customer_id: int | None = None
    agent_id: int | None = None
    agent_queue_id: int | None = None
    agent_queue_code: str | None = None
    family_id: str | None = None
    request_id: str | None = None

    @property
    def is_admin(self) -> bool:
        return "ADMIN" in self.roles

    @property
    def is_agent(self) -> bool:
        return "AGENT" in self.roles and self.agent_id is not None

    @property
    def is_customer(self) -> bool:
        return "CUSTOMER" in self.roles and self.customer_id is not None

    @property
    def is_staff(self) -> bool:
        return self.is_admin or self.is_agent

    def has(self, permission: str) -> bool:
        return permission in self.permissions

    def require(self, permission: str) -> None:
        if permission not in self.permissions:
            raise Forbidden("You do not have permission to perform this action")

    @property
    def primary_role(self) -> str:
        return "ADMIN" if self.is_admin else "AGENT" if "AGENT" in self.roles else "CUSTOMER"


def load_context(db: Session, user_id: int, family_id: str | None = None, request_id: str | None = None) -> AuthContext | None:
    user = db.get(User, user_id)
    if user is None or not user.active:
        return None
    if family_id is not None:
        live = db.scalar(select(RefreshToken.id).where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None)).limit(1))
        if live is None:  # logged out, family revoked after token reuse, or account disabled
            return None
    roles = frozenset(db.scalars(select(Role.name).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user.id)))
    perms = frozenset(db.scalars(
        select(Permission.code).join(RolePermission, RolePermission.permission_id == Permission.id)
        .join(UserRole, UserRole.role_id == RolePermission.role_id).where(UserRole.user_id == user.id)
    ))
    customer = db.scalar(select(Customer).where(Customer.user_id == user.id))
    agent = db.scalar(select(Agent).where(Agent.user_id == user.id, Agent.active.is_(True)))
    from app.models import Queue  # noqa: PLC0415

    queue_code = db.scalar(select(Queue.code).where(Queue.id == agent.queue_id)) if agent else None
    name = customer.display_name if customer else agent.display_name if agent else user.email.split("@")[0]
    return AuthContext(
        user_id=user.id, email=user.email, display_name=name, roles=roles, permissions=perms,
        customer_id=customer.id if customer else None, agent_id=agent.id if agent else None,
        agent_queue_id=agent.queue_id if agent else None, agent_queue_code=queue_code,
        family_id=family_id, request_id=request_id,
    )


def visible_tickets(ctx: AuthContext) -> ColumnElement[bool]:
    """SQL predicate for the tickets this principal may read (object-level authorization)."""
    if ctx.is_admin:
        return Ticket.id.isnot(None)
    clauses: list[ColumnElement[bool]] = []
    if ctx.is_customer:
        clauses.append(Ticket.customer_id == ctx.customer_id)
    if ctx.is_agent:
        assigned = exists().where(TicketAssignment.ticket_id == Ticket.id, TicketAssignment.agent_id == ctx.agent_id,
                                  TicketAssignment.ended_at.is_(None))
        clauses.append(or_(Ticket.queue_id == ctx.agent_queue_id, assigned))
    return or_(*clauses) if clauses else Ticket.id.is_(None)


def get_visible_ticket(db: Session, ctx: AuthContext, ticket_id: int, *, for_update: bool = False) -> Ticket:
    stmt = select(Ticket).where(and_(Ticket.id == ticket_id, visible_tickets(ctx)))
    if for_update:
        stmt = stmt.with_for_update(of=Ticket)
    ticket = db.scalar(stmt)
    if ticket is None:
        raise NotFound("Ticket not found")
    return ticket


def can_work_ticket(ctx: AuthContext, ticket: Ticket, db: Session) -> bool:
    """Agents may act on tickets in their queue or assigned to them; admins on any ticket."""
    if ctx.is_admin:
        return True
    if not ctx.is_agent:
        return False
    if ticket.queue_id == ctx.agent_queue_id:
        return True
    return db.scalar(select(TicketAssignment.id).where(TicketAssignment.ticket_id == ticket.id, TicketAssignment.agent_id == ctx.agent_id,
                                                        TicketAssignment.ended_at.is_(None))) is not None


def visible_article_visibilities(ctx: AuthContext) -> tuple[set[str], int | None]:
    """(visibilities, restricted queue) a principal may retrieve. Customers: PUBLIC only; agents: PUBLIC, INTERNAL and
    RESTRICTED articles of their own queue; administrators: everything."""
    if ctx.is_admin:
        return {"PUBLIC", "INTERNAL", "RESTRICTED"}, None
    if ctx.is_agent:
        return {"PUBLIC", "INTERNAL", "RESTRICTED"}, ctx.agent_queue_id
    return {"PUBLIC"}, None


# ---------- sessions ----------
@dataclass
class IssuedSession:
    access_token: str
    refresh_token: str
    csrf_token: str
    context: AuthContext


def _issue(db: Session, user: User, family_id: str, request_id: str | None) -> IssuedSession:
    s = get_settings()
    refresh, csrf = new_opaque_token(), new_opaque_token()
    db.add(RefreshToken(user_id=user.id, token_hash=sha256_hex(refresh), csrf_hash=sha256_hex(csrf), family_id=family_id,
                        expires_at=datetime.now(UTC) + timedelta(days=s.refresh_token_ttl_days)))
    db.flush()
    ctx = load_context(db, user.id, family_id, request_id)
    assert ctx is not None
    return IssuedSession(create_access_token(user_id=user.id, family_id=family_id, roles=sorted(ctx.roles)), refresh, csrf, ctx)


def register_customer(db: Session, *, email: str, password: str, display_name: str, request_id: str | None) -> IssuedSession:
    if db.scalar(select(User.id).where(func.lower(User.email) == email.lower())):
        raise Conflict("An account with this e-mail already exists", code="EMAIL_TAKEN")
    user = User(email=email.lower(), password_hash=hash_password(password))
    db.add(user)
    db.flush()
    db.add(UserRole(user_id=user.id, role_id=db.scalar(select(Role.id).where(Role.name == "CUSTOMER"))))
    db.add(Customer(user_id=user.id, display_name=display_name))
    db.add(NotificationPreference(user_id=user.id))
    db.flush()
    audit.record(db, actor_id=user.id, action="auth.register", entity_type="user", entity_id=user.id, request_id=request_id)
    return _issue(db, user, uuid.uuid4().hex, request_id)


def login(db: Session, email: str, password: str, request_id: str | None) -> IssuedSession:
    user = db.scalar(select(User).where(func.lower(User.email) == email.lower()))
    if not verify_password(password, user.password_hash if user else None) or user is None or not user.active:
        raise Unauthorized("Invalid email or password", code="INVALID_CREDENTIALS")
    issued = _issue(db, user, uuid.uuid4().hex, request_id)
    audit.record(db, actor_id=user.id, action="auth.login", entity_type="user", entity_id=user.id, request_id=request_id)
    return issued


def refresh(db: Session, refresh_token: str | None, csrf_token: str | None, request_id: str | None) -> IssuedSession:
    if not refresh_token:
        raise Unauthorized("Missing refresh token", code="REFRESH_MISSING")
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(refresh_token)).with_for_update())
    if row is None:
        raise Unauthorized("Invalid refresh token", code="REFRESH_INVALID")
    if not tokens_match(csrf_token, row.csrf_hash):
        raise Forbidden("CSRF token missing or invalid", code="CSRF_FAILED")
    now = datetime.now(UTC)
    if row.revoked_at is not None:
        db.execute(update(RefreshToken).where(RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None)).values(revoked_at=now))
        audit.record(db, actor_id=row.user_id, action="auth.refresh_reuse_detected", entity_type="user", entity_id=row.user_id, request_id=request_id)
        db.commit()
        raise Unauthorized("Refresh token reuse detected; please sign in again", code="REFRESH_REUSED")
    if row.expires_at <= now:
        raise Unauthorized("Refresh token expired", code="REFRESH_EXPIRED")
    user = db.get(User, row.user_id)
    if user is None or not user.active:
        raise Unauthorized("Account disabled", code="SESSION_REVOKED")
    issued = _issue(db, user, row.family_id, request_id)
    row.revoked_at = now
    row.replaced_by = db.scalar(select(RefreshToken.id).where(RefreshToken.token_hash == sha256_hex(issued.refresh_token)))
    return issued


def logout(db: Session, refresh_token: str | None, csrf_token: str | None, request_id: str | None) -> None:
    if not refresh_token:
        return
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(refresh_token)))
    if row is None:
        return
    if not tokens_match(csrf_token, row.csrf_hash):
        raise Forbidden("CSRF token missing or invalid", code="CSRF_FAILED")
    db.execute(update(RefreshToken).where(RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None))
               .values(revoked_at=datetime.now(UTC)))
    audit.record(db, actor_id=row.user_id, action="auth.logout", entity_type="user", entity_id=row.user_id, request_id=request_id)


def revoke_all_sessions(db: Session, user_id: int) -> None:
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)).values(revoked_at=datetime.now(UTC)))


# ---------- administration ----------
def create_staff_user(db: Session, ctx: AuthContext, *, email: str, password: str, display_name: str, role: str,
                      queue_id: int | None, capacity: int) -> User:
    ctx.require("users.manage")
    if db.scalar(select(User.id).where(func.lower(User.email) == email.lower())):
        raise Conflict("An account with this e-mail already exists", code="EMAIL_TAKEN")
    user = User(email=email.lower(), password_hash=hash_password(password))
    db.add(user)
    db.flush()
    db.add(UserRole(user_id=user.id, role_id=db.scalar(select(Role.id).where(Role.name == role))))
    if role == "AGENT":
        if queue_id is None:
            raise Conflict("Agents need a queue", code="QUEUE_REQUIRED")
        db.add(Agent(user_id=user.id, display_name=display_name, queue_id=queue_id, capacity=capacity))
    db.add(NotificationPreference(user_id=user.id))
    db.flush()
    audit.record(db, actor_id=ctx.user_id, action="user.created", entity_type="user", entity_id=user.id, metadata={"role": role}, request_id=ctx.request_id)
    return user


def set_user_active(db: Session, ctx: AuthContext, user_id: int, active: bool) -> User:
    ctx.require("users.manage")
    user = db.get(User, user_id, with_for_update=True)
    if user is None:
        raise NotFound("User not found")
    if user.id == ctx.user_id and not active:
        raise Conflict("Administrators cannot disable themselves", code="SELF_LOCKOUT")
    user.active = active
    agent = db.scalar(select(Agent).where(Agent.user_id == user.id))
    if agent is not None:
        agent.active = active
    if not active:
        revoke_all_sessions(db, user.id)
    audit.record(db, actor_id=ctx.user_id, action="user.updated", entity_type="user", entity_id=user.id, metadata={"active": active}, request_id=ctx.request_id)
    return user
