"""/auth/register, /auth/login, /auth/refresh, /auth/logout and /me."""

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import rate_limit
from app.dependencies import client_ip, current_user, get_db
from app.schemas.auth import LoginIn, MeOut, RegisterIn, SessionOut
from app.services import security
from app.services.security import AuthContext

router = APIRouter(tags=["auth"])
REFRESH_COOKIE = "ra_refresh"
COOKIE_PATH = "/api/v1/auth"


def me_out(ctx: AuthContext) -> MeOut:
    return MeOut(id=ctx.user_id, email=ctx.email, display_name=ctx.display_name, roles=sorted(ctx.roles), permissions=sorted(ctx.permissions),
                 customer_id=ctx.customer_id, agent_id=ctx.agent_id, queue_id=ctx.agent_queue_id, queue_code=ctx.agent_queue_code)


def _session(response: Response, issued: security.IssuedSession) -> SessionOut:
    s = get_settings()
    response.set_cookie(REFRESH_COOKIE, issued.refresh_token, max_age=s.refresh_token_ttl_days * 86400, httponly=True,
                        secure=s.cookie_secure, samesite=s.cookie_samesite, path=COOKIE_PATH)  # type: ignore[arg-type]
    response.headers["Cache-Control"] = "no-store"
    return SessionOut(access_token=issued.access_token, expires_in=s.access_token_ttl_seconds, csrf_token=issued.csrf_token,
                      user=me_out(issued.context))


@router.post("/auth/register", response_model=SessionOut, status_code=201)
def register(body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)) -> SessionOut:
    """Self-service sign-up creates a CUSTOMER account only; staff accounts are created by administrators."""
    rate_limit.check("register", client_ip(request))
    issued = security.register_customer(db, email=body.email, password=body.password, display_name=body.display_name.strip(),
                                        request_id=request.state.request_id)
    return _session(response, issued)


@router.post("/auth/login", response_model=SessionOut)
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)) -> SessionOut:
    rate_limit.check("login_ip", client_ip(request))
    rate_limit.check("login_email", body.email.lower())
    return _session(response, security.login(db, body.email, body.password, request.state.request_id))


@router.post("/auth/refresh", response_model=SessionOut)
def refresh(request: Request, response: Response, db: Session = Depends(get_db)) -> SessionOut:
    rate_limit.check("refresh", client_ip(request))
    issued = security.refresh(db, request.cookies.get(REFRESH_COOKIE), request.headers.get("x-csrf-token"), request.state.request_id)
    return _session(response, issued)


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> Response:
    security.logout(db, request.cookies.get(REFRESH_COOKIE), request.headers.get("x-csrf-token"), request.state.request_id)
    response.delete_cookie(REFRESH_COOKIE, path=COOKIE_PATH)
    response.status_code = 204
    return response


@router.get("/me", response_model=MeOut)
def me(ctx: AuthContext = Depends(current_user)) -> MeOut:
    return me_out(ctx)
