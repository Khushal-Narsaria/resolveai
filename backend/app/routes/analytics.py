"""/analytics/overview, /analytics/agents, /analytics/bias, /models/evaluation and asynchronous /reports."""

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import cache, rate_limit
from app.core.errors import Conflict, NotFound, Unprocessable
from app.dependencies import get_db, require
from app.repositories import analytics as repo
from app.schemas.analytics import ReportIn, ReportOut
from app.services import reports
from app.services.security import AuthContext

router = APIRouter(tags=["analytics"])


def _period(start: date | None, end: date | None) -> tuple[datetime, datetime]:
    end_d = end or datetime.now(UTC).date()
    start_d = start or end_d - timedelta(days=29)
    if start_d > end_d or (end_d - start_d).days > 366:
        raise Unprocessable("'start' must not be after 'end' and the range is at most 366 days", code="INVALID_RANGE")
    return datetime.combine(start_d, time.min, UTC), datetime.combine(end_d + timedelta(days=1), time.min, UTC)


@router.get("/analytics/overview")
def overview(response: Response, start: date | None = None, end: date | None = None, queue_id: int | None = None,
             ctx: AuthContext = Depends(require("analytics.read")), db: Session = Depends(get_db)) -> dict[str, Any]:
    s, e = _period(start, end)
    value, status = cache.cached("analytics", f"overview:{s.date()}:{e.date()}:{queue_id}", lambda: cache.to_jsonable(repo.overview(db, s, e, queue_id)))
    response.headers["X-Cache"] = status
    return value


@router.get("/analytics/agents")
def agents(response: Response, start: date | None = None, end: date | None = None, queue_id: int | None = None,
           ctx: AuthContext = Depends(require("analytics.read")), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    s, e = _period(start, end)
    value, status = cache.cached("analytics", f"agents:{s.date()}:{e.date()}:{queue_id}", lambda: cache.to_jsonable(repo.agents(db, s, e, queue_id)))
    response.headers["X-Cache"] = status
    return value


@router.get("/analytics/bias")
def bias(start: date | None = None, end: date | None = None, ctx: AuthContext = Depends(require("analytics.read")),
         db: Session = Depends(get_db)) -> dict[str, Any]:
    s, e = _period(start, end)
    return cache.to_jsonable(repo.bias(db, s, e))


@router.get("/models/evaluation")
def model_evaluation(response: Response, ctx: AuthContext = Depends(require("models.read")), db: Session = Depends(get_db)) -> dict[str, Any]:
    def produce() -> dict[str, Any]:
        return cache.to_jsonable({"models": repo.model_evaluation(db), "benchmark": repo.benchmark_evidence()})

    value, status = cache.cached("models", "evaluation", produce, ttl=300)
    response.headers["X-Cache"] = status
    return value


def _report_out(job: Any) -> ReportOut:
    out = ReportOut.model_validate(job)
    if job.status == "DONE":
        out.download_url = f"/api/v1/reports/{job.id}/download"
    return out


@router.post("/reports", response_model=ReportOut, status_code=202)
def create_report(body: ReportIn, ctx: AuthContext = Depends(require("reports.create")), db: Session = Depends(get_db)) -> ReportOut:
    rate_limit.check("reports", str(ctx.user_id))
    job = reports.request_report(db, ctx, report_type=body.report_type, start=body.start, end=body.end, queue_id=body.queue_id)
    return _report_out(job)


@router.get("/reports/{report_id}", response_model=ReportOut)
def get_report(report_id: int, ctx: AuthContext = Depends(require("reports.create")), db: Session = Depends(get_db)) -> ReportOut:
    return _report_out(reports.get_report(db, ctx, report_id))


@router.get("/reports/{report_id}/download")
def download_report(report_id: int, ctx: AuthContext = Depends(require("reports.create")), db: Session = Depends(get_db)) -> FileResponse:
    job = reports.get_report(db, ctx, report_id)
    if job.status != "DONE" or not job.file_path:
        raise Conflict(f"The report is {job.status}", code="REPORT_NOT_READY")
    path = get_settings().report_dir / job.file_path
    if not path.exists():
        raise NotFound("Report file not found")
    return FileResponse(path, media_type="text/csv", filename=f"resolveai-{job.report_type}-{job.id}.csv")


@router.get("/reports", response_model=list[ReportOut])
def list_reports(limit: int = Query(default=20, ge=1, le=100), ctx: AuthContext = Depends(require("reports.create")),
                 db: Session = Depends(get_db)) -> list[ReportOut]:
    from sqlalchemy import select  # noqa: PLC0415

    from app.models import ReportJob  # noqa: PLC0415

    rows = db.scalars(select(ReportJob).where(ReportJob.requested_by == ctx.user_id).order_by(ReportJob.id.desc()).limit(limit))
    return [_report_out(r) for r in rows]
