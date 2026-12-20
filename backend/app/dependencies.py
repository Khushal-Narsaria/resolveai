"""FastAPI dependencies: database session per request and the authenticated principal."""

from collections.abc import Callable, Iterator

import jwt
from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.errors import Unauthorized
from app.database import session_factory
from app.services.security import AuthContext, decode_access_token, load_context


def get_db() -> Iterator[Session]:
    session = session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


def authenticate_token(db: Session, token: str | None, request_id: str | None = None) -> AuthContext:
    if not token:
        raise Unauthorized("Authentication required")
    try:
        claims = decode_access_token(token)
        user_id = int(claims["sub"])
        family_id = str(claims["sid"])
    except (jwt.PyJWTError, ValueError, KeyError):
        raise Unauthorized("Invalid or expired access token", code="TOKEN_INVALID") from None
    # Infrastructure errors (database down) propagate as 500s; they are never disguised as 401.
    ctx = load_context(db, user_id, family_id, request_id)
    if ctx is None:
        raise Unauthorized("Session is no longer valid", code="SESSION_REVOKED")
    return ctx


def current_user(request: Request, db: Session = Depends(get_db)) -> AuthContext:
    return authenticate_token(db, _bearer(request), getattr(request.state, "request_id", None))


def require(permission: str) -> Callable[[AuthContext], AuthContext]:
    def _dependency(ctx: AuthContext = Depends(current_user)) -> AuthContext:
        ctx.require(permission)
        return ctx

    return _dependency


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"
