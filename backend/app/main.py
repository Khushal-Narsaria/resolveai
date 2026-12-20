"""ResolveAI API: application factory, middleware, health/readiness and metrics."""

from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app import models  # noqa: F401  (register every table)
from app.config import get_settings
from app.core import metrics
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging, request_id_var
from app.core.redis import get_redis
from app.database import session_scope
from app.dependencies import require
from app.routes import admin, analytics, auth, knowledge, notifications, search, tickets
from app.services import inference
from app.services.security import AuthContext

log = logging.getLogger("resolveai.api")
API_PREFIX = "/api/v1"


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(title="ResolveAI API", version="1.0.0",
                  description="Customer support: tickets, routing, SLAs, knowledge base, semantic recommendations and analytics.",
                  docs_url=f"{API_PREFIX}/docs", openapi_url=f"{API_PREFIX}/openapi.json", redoc_url=None)
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.cors_origin_list, allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-CSRF-Token", "Idempotency-Key", "X-Request-ID"],
        expose_headers=["X-Request-ID", "X-Cache", "Retry-After", "Idempotent-Replayed"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
        incoming = request.headers.get("x-request-id", "")
        rid = incoming if 8 <= len(incoming) <= 64 and incoming.replace("-", "").isalnum() else uuid.uuid4().hex
        token = request_id_var.set(rid)
        request.state.request_id = rid
        started = time.perf_counter()
        status = 500
        try:
            response: Response = await call_next(request)
            status = response.status_code
        finally:
            elapsed = (time.perf_counter() - started) * 1000
            route = request.scope.get("route")
            metrics.observe(f"{request.method} {getattr(route, 'path', 'unmatched')}", status, elapsed)
            if request.url.path not in (f"{API_PREFIX}/health", f"{API_PREFIX}/ready"):
                log.info("request", extra={"method": request.method, "path": request.url.path, "status": status, "duration_ms": round(elapsed, 1)})
            request_id_var.reset(token)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-store")
        return response

    install_error_handlers(app)
    api = APIRouter(prefix=API_PREFIX)
    for module in (auth, tickets, knowledge, search, analytics, notifications, admin):
        api.include_router(module.router)

    @api.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        """Liveness: the process is up."""
        return {"status": "ok"}

    @api.get("/ready", tags=["health"])
    def ready(response: Response) -> dict[str, Any]:
        """Readiness: database, Redis and (when ML is enabled) model artifacts. No secrets or versions of infrastructure."""
        checks: dict[str, Any] = {}
        try:
            with session_scope() as db:
                db.execute(text("SELECT 1"))
                oldest = db.execute(text("SELECT EXTRACT(EPOCH FROM (now() - MIN(created_at))) FROM outbox WHERE published_at IS NULL")).scalar()
            checks["database"] = "ok"
            checks["outbox_lag_seconds"] = round(float(oldest), 1) if oldest is not None else 0.0
        except Exception:
            checks["database"] = "unavailable"
        try:
            get_redis().ping()
            checks["redis"] = "ok"
        except Exception:
            checks["redis"] = "unavailable"
        if inference.ml_enabled():
            try:
                inference.load()
                checks["models"] = {"status": "ok", "active": inference.loaded_versions()}
            except Exception:
                checks["models"] = {"status": "unavailable"}
        else:
            checks["models"] = {"status": "disabled"}
        ok = checks["database"] == "ok" and checks["redis"] == "ok" and checks["models"]["status"] in ("ok", "disabled")
        response.status_code = 200 if ok else 503
        return {"status": "ready" if ok else "degraded", "time": datetime.now(UTC).isoformat(), "checks": checks}

    @api.get("/metrics", tags=["health"])
    def get_metrics(ctx: AuthContext = Depends(require("jobs.manage"))) -> dict[str, Any]:
        return metrics.snapshot()

    app.include_router(api)

    @app.get("/", include_in_schema=False)
    def root() -> JSONResponse:
        return JSONResponse({"service": "resolveai-api", "docs": f"{API_PREFIX}/docs", "health": f"{API_PREFIX}/health"})

    return app


app = create_app()
