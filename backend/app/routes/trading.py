from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import and_, desc, or_, select
from sqlalchemy.orm import Session, selectinload

from app.auth import get_current_user
from app.budget import quantize_usd
from app.db import get_db
from app.ledger import ResourceNotFoundError, ValidationDomainError
from app.models import ExecutionOrder, InvestmentRule, OrderEvent, OrderStatus, User, utc_now
from app.schedule import compute_next_due_at, ensure_utc
from app.schemas import (
    DcaRulePut,
    DcaRuleResponse,
    OrderDetailResponse,
    OrderEventResponse,
    OrderListResponse,
    OrderSummaryResponse,
)
from app.settings import get_settings

router = APIRouter(tags=["trading"])


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _encode_cursor(created_at: datetime, item_id: str) -> str:
    raw = json.dumps({"created_at": _as_utc(created_at).isoformat(), "id": item_id})
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        decoded = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        data = json.loads(decoded)
        return ensure_utc(datetime.fromisoformat(data["created_at"])), str(data["id"])
    except Exception as exc:
        raise ValidationDomainError(
            "INVALID_CURSOR",
            "Pagination cursor is invalid.",
            field="cursor",
        ) from exc


def _to_rule_response(rule: InvestmentRule) -> DcaRuleResponse:
    next_due = (
        compute_next_due_at(
            rule.weekday,
            rule.local_time,
            rule.timezone,
            after=utc_now(),
            inclusive=True,
        )
        if rule.enabled
        else None
    )
    return DcaRuleResponse(
        id=rule.id,
        enabled=rule.enabled,
        amount=quantize_usd(rule.amount),
        cap=quantize_usd(rule.cap),
        symbol=rule.symbol,
        weekday=rule.weekday,
        local_time=rule.local_time,
        timezone=rule.timezone,
        next_due_at=next_due,
        updated_at=_as_utc(rule.updated_at),
    )


def _to_order_summary(order: ExecutionOrder) -> OrderSummaryResponse:
    return OrderSummaryResponse(
        id=order.id,
        occurrence_key=order.occurrence_key,
        client_order_id=order.client_order_id,
        budget_month=order.budget_month,
        scheduled_for=_as_utc(order.scheduled_for),
        symbol=order.symbol,
        currency=order.currency,
        requested_amount=quantize_usd(order.requested_amount),
        reserved_amount=quantize_usd(order.reserved_amount),
        filled_amount=quantize_usd(order.filled_amount),
        filled_qty=Decimal(order.filled_qty),
        avg_fill_price=Decimal(order.avg_fill_price) if order.avg_fill_price is not None else None,
        status=OrderStatus(order.status),
        raw_broker_status=order.raw_broker_status,
        broker_order_id=order.broker_order_id,
        reason_code=order.reason_code,
        reason_message=order.reason_message,
        attempt_count=order.attempt_count,
        created_at=_as_utc(order.created_at),
        updated_at=_as_utc(order.updated_at),
    )


def _to_event_response(event: OrderEvent) -> OrderEventResponse:
    return OrderEventResponse(
        id=event.id,
        from_status=OrderStatus(event.from_status) if event.from_status is not None else None,
        to_status=OrderStatus(event.to_status),
        reason_code=event.reason_code,
        reason_message=event.reason_message,
        correlation_id=event.correlation_id,
        created_at=_as_utc(event.created_at),
    )


@router.get("/rules/dca", response_model=DcaRuleResponse, status_code=status.HTTP_200_OK)
def get_dca_rule(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DcaRuleResponse:
    """Return the authenticated user's weekly DCA rule, or 404 if unset."""
    rule = db.scalar(select(InvestmentRule).where(InvestmentRule.user_id == current_user.id))
    if rule is None:
        raise ResourceNotFoundError("No weekly DCA rule configured.")
    return _to_rule_response(rule)


@router.put("/rules/dca", response_model=DcaRuleResponse, status_code=status.HTTP_200_OK)
def put_dca_rule(
    payload: DcaRulePut,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DcaRuleResponse:
    """Create or update the authenticated user's single weekly DCA rule."""
    settings = get_settings()
    allowed = settings.allowed_symbol.strip().upper()
    symbol = payload.symbol.strip().upper()
    if symbol != allowed:
        raise ValidationDomainError(
            "INVALID_RULE",
            f"Only '{allowed}' is eligible for simulated weekly purchases in this release.",
            field="symbol",
        )

    now = utc_now()
    rule = db.scalar(select(InvestmentRule).where(InvestmentRule.user_id == current_user.id))
    if rule is None:
        rule = InvestmentRule(
            user_id=current_user.id,
            enabled=payload.enabled,
            amount=quantize_usd(payload.amount),
            cap=quantize_usd(payload.cap),
            symbol=symbol,
            weekday=payload.weekday,
            local_time=payload.local_time,
            timezone=payload.timezone,
            created_at=now,
            updated_at=now,
        )
        db.add(rule)
    else:
        rule.enabled = payload.enabled
        rule.amount = quantize_usd(payload.amount)
        rule.cap = quantize_usd(payload.cap)
        rule.symbol = symbol
        rule.weekday = payload.weekday
        rule.local_time = payload.local_time
        rule.timezone = payload.timezone
        rule.updated_at = now

    db.commit()
    db.refresh(rule)
    return _to_rule_response(rule)


@router.get("/orders", response_model=OrderListResponse, status_code=status.HTTP_200_OK)
def list_orders(
    order_status: str | None = Query(default=None, alias="status"),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderListResponse:
    """List the authenticated user's execution orders newest-first with keyset pagination."""
    page_size = max(1, min(limit, 100))
    stmt = select(ExecutionOrder).where(ExecutionOrder.user_id == current_user.id)

    if order_status is not None and order_status.strip():
        normalized_status = order_status.strip().upper()
        try:
            validated_status = OrderStatus(normalized_status)
        except ValueError as exc:
            raise ValidationDomainError(
                "INVALID_STATUS",
                f"Unknown order status filter: {order_status!r}.",
                field="status",
            ) from exc
        stmt = stmt.where(ExecutionOrder.status == validated_status.value)

    if cursor is not None:
        cursor_dt, cursor_id = _decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                ExecutionOrder.created_at < cursor_dt,
                and_(ExecutionOrder.created_at == cursor_dt, ExecutionOrder.id < cursor_id),
            )
        )

    rows = db.scalars(
        stmt.order_by(desc(ExecutionOrder.created_at), desc(ExecutionOrder.id)).limit(page_size + 1)
    ).all()

    has_more = len(rows) > page_size
    page_rows = rows[:page_size]

    items = [_to_order_summary(row) for row in page_rows]
    next_cursor = (
        _encode_cursor(page_rows[-1].created_at, page_rows[-1].id)
        if has_more and page_rows
        else None
    )
    return OrderListResponse(items=items, next_cursor=next_cursor)


@router.get(
    "/orders/{order_id}",
    response_model=OrderDetailResponse,
    status_code=status.HTTP_200_OK,
)
def get_order_detail(
    order_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderDetailResponse:
    """Return owner-scoped execution order details and its chronological audit timeline."""
    order = db.scalar(
        select(ExecutionOrder)
        .where(ExecutionOrder.id == order_id, ExecutionOrder.user_id == current_user.id)
        .options(selectinload(ExecutionOrder.events))
    )
    if order is None:
        raise ResourceNotFoundError("Execution order was not found.")

    summary = _to_order_summary(order)
    ordered_events = sorted(order.events, key=lambda ev: (_as_utc(ev.created_at), ev.id))
    return OrderDetailResponse(
        **summary.model_dump(),
        events=[_to_event_response(ev) for ev in ordered_events],
    )
