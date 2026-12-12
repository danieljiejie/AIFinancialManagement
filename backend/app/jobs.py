from __future__ import annotations

import logging
import os
import socket
import uuid
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from celery import Celery

from app.brokers.base import get_broker_adapter
from app.db import get_session_factory
from app.execution import (
    get_execution_telemetry,
    reconcile_unfinished_orders,
    run_due_rules,
)
from app.models import utc_now
from app.settings import get_settings

logger = logging.getLogger("cashflow.jobs")

_settings = get_settings()

celery_app = Celery(
    "cashflow_paper",
    broker=_settings.redis_url,
    backend=_settings.redis_url,
)

celery_app.conf.update(
    timezone="UTC",
    enable_utc=True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "scan-due-rules-every-minute": {
            "task": "app.jobs.scan_due_rules_task",
            "schedule": 60.0,
        },
        "reconcile-orders-every-30s": {
            "task": "app.jobs.reconcile_orders_task",
            "schedule": 30.0,
        },
        "scheduler-heartbeat-every-minute": {
            "task": "app.jobs.scheduler_heartbeat_task",
            "schedule": 60.0,
        },
    },
)

# In-process fallback telemetry store mirrored into Redis when reachable.
_TELEMETRY_STATE: dict[str, Any] = {
    "last_scheduler_heartbeat_at": None,
    "last_reconciliation_success_at": None,
    "oldest_unresolved_order_id": None,
    "oldest_unresolved_order_age_seconds": None,
    "unresolved_order_count": 0,
    "review_order_count": 0,
}

_REDIS_TELEMETRY_PREFIX = "cashflow:ops:"


def _write_redis_metric(key: str, value: str) -> None:
    # Redis telemetry is best-effort; PostgreSQL remains the source of truth.
    with suppress(Exception):
        import redis

        client = redis.Redis.from_url(
            get_settings().redis_url,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        client.set(f"{_REDIS_TELEMETRY_PREFIX}{key}", value)
        client.close()


def _read_redis_metric(key: str) -> str | None:
    try:
        import redis

        client = redis.Redis.from_url(
            get_settings().redis_url,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        raw = client.get(f"{_REDIS_TELEMETRY_PREFIX}{key}")
        client.close()
        if raw is None:
            return None
        return raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
    except Exception:
        return None


def _default_worker_id() -> str:
    return f"celery-{socket.gethostname()}-{os.getpid()}"


def get_operational_telemetry(now: datetime | None = None) -> dict[str, Any]:
    """Return the three operational signals from Blueprint Section 9.

    1. ``last_scheduler_heartbeat_at``
    2. ``oldest_unresolved_order_id`` / ``oldest_unresolved_order_age_seconds``
    3. ``last_reconciliation_success_at`` / ``seconds_since_last_reconciliation``
    """
    current_time = now or utc_now()
    session_factory = get_session_factory()
    with session_factory() as db:
        db_telemetry = get_execution_telemetry(db, now=current_time)

    heartbeat_iso = (
        _read_redis_metric("last_scheduler_heartbeat_at")
        or _TELEMETRY_STATE["last_scheduler_heartbeat_at"]
    )
    reconcile_iso = (
        _read_redis_metric("last_reconciliation_success_at")
        or _TELEMETRY_STATE["last_reconciliation_success_at"]
    )

    seconds_since_reconcile: int | None = None
    if reconcile_iso:
        try:
            dt = datetime.fromisoformat(reconcile_iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            seconds_since_reconcile = max(0, int((current_time - dt).total_seconds()))
        except ValueError:
            seconds_since_reconcile = None

    return {
        "last_scheduler_heartbeat_at": heartbeat_iso,
        "last_reconciliation_success_at": reconcile_iso,
        "seconds_since_last_reconciliation": seconds_since_reconcile,
        **db_telemetry,
    }


@celery_app.task(name="app.jobs.scan_due_rules_task")
def scan_due_rules_task(
    *,
    worker_id: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Periodic task: scan due weekly DCA rules, reserve funds, and dispatch eligible orders."""
    corr_id = correlation_id or f"due_{uuid.uuid4().hex[:12]}"
    resolved_worker = worker_id or _default_worker_id()
    session_factory = get_session_factory()
    broker = get_broker_adapter(session_factory=session_factory)

    with session_factory() as db:
        orders = run_due_rules(
            db,
            broker,
            worker_id=resolved_worker,
            correlation_id=corr_id,
        )
        summary = {
            "correlation_id": corr_id,
            "worker_id": resolved_worker,
            "processed_count": len(orders),
            "order_statuses": {order.id: order.status for order in orders},
        }
    logger.info("scan_due_rules completed: %s", summary)
    return summary


@celery_app.task(name="app.jobs.reconcile_orders_task")
def reconcile_orders_task(
    *,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Periodic task: reconcile UNKNOWN, expired SUBMITTING, SUBMITTED, and PARTIAL orders."""
    corr_id = correlation_id or f"rec_{uuid.uuid4().hex[:12]}"
    session_factory = get_session_factory()
    broker = get_broker_adapter(session_factory=session_factory)
    now = utc_now()

    with session_factory() as db:
        orders = reconcile_unfinished_orders(
            db,
            broker,
            now=now,
            correlation_id=corr_id,
        )
        telemetry = get_execution_telemetry(db, now=now)

    completed_iso = utc_now().isoformat()
    _TELEMETRY_STATE["last_reconciliation_success_at"] = completed_iso
    _TELEMETRY_STATE.update(telemetry)
    _write_redis_metric("last_reconciliation_success_at", completed_iso)

    summary = {
        "correlation_id": corr_id,
        "reconciled_count": len(orders),
        "order_statuses": {order.id: order.status for order in orders},
        "last_reconciliation_success_at": completed_iso,
        **telemetry,
    }
    logger.info("reconcile_orders completed: %s", summary)
    return summary


@celery_app.task(name="app.jobs.scheduler_heartbeat_task")
def scheduler_heartbeat_task() -> dict[str, Any]:
    """Periodic task: record Beat scheduler heartbeat and snapshot unresolved order age."""
    now = utc_now()
    heartbeat_iso = now.isoformat()
    session_factory = get_session_factory()
    with session_factory() as db:
        telemetry = get_execution_telemetry(db, now=now)

    _TELEMETRY_STATE["last_scheduler_heartbeat_at"] = heartbeat_iso
    _TELEMETRY_STATE.update(telemetry)
    _write_redis_metric("last_scheduler_heartbeat_at", heartbeat_iso)

    payload = {
        "heartbeat_at": heartbeat_iso,
        **telemetry,
    }
    logger.info("scheduler_heartbeat: %s", payload)
    return payload
