"""Celery application. Redis is the broker; PostgreSQL stays the source of truth (outbox + idempotent tasks)."""

import logging

from celery import Celery
from celery.signals import setup_logging, task_postrun, task_prerun

from app.config import get_settings
from app.core.logging import configure_logging, job_id_var

settings = get_settings()

celery = Celery("resolveai", broker=settings.celery_broker_url, include=["app.workers.tasks"])
celery.conf.update(
    task_acks_late=True,  # a task lost with its worker is redelivered; tasks are idempotent
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_ignore_result=True,
    task_time_limit=300,
    task_soft_time_limit=240,
    broker_transport_options={"visibility_timeout": 300},
    timezone="UTC",
    beat_schedule={
        "dispatch-outbox": {"task": "outbox.dispatch", "schedule": 1.0},
        "check-sla": {"task": "tickets.check_sla", "schedule": 300.0},
        "auto-close-resolved": {"task": "tickets.auto_close", "schedule": 3600.0},
        "housekeeping": {"task": "maintenance.housekeeping", "schedule": 3600.0},
    },
)


@setup_logging.connect
def _logging(**_: object) -> None:
    configure_logging(settings.log_level)


@task_prerun.connect
def _bind_job_id(task_id: str | None = None, **_: object) -> None:
    job_id_var.set(task_id)


@task_postrun.connect
def _unbind_job_id(**_: object) -> None:
    job_id_var.set(None)


log = logging.getLogger("resolveai.worker")
