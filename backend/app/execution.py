from __future__ import annotations

import threading
import uuid
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.brokers.base import (
    BrokerAdapter,
    BrokerOrderResult,
    BrokerRejectedError,
    BrokerThrottledError,
)
from app.budget import (
    ZERO,
    apply_fill_update,
    format_usd,
    quantize_usd,
    release_unused_reservation,
)
from app.ledger import calculate_user_budget, lock_monthly_plan
from app.models import (
    TERMINAL_ORDER_STATUSES,
    ExecutionOrder,
    InvestmentRule,
    OrderEvent,
    OrderStatus,
    User,
    utc_now,
)
from app.schedule import ScheduledOccurrence, find_due_occurrences
from app.settings import get_settings

CLAIMABLE_STATUSES: frozenset[str] = frozenset(
    {OrderStatus.QUEUED.value, OrderStatus.WAITING_MARKET.value}
)
RECONCILABLE_STATUSES: frozenset[str] = frozenset(
    {
        OrderStatus.UNKNOWN.value,
        OrderStatus.SUBMITTING.value,
        OrderStatus.SUBMITTED.value,
        OrderStatus.PARTIAL.value,
    }
)
UNRESOLVED_STATUSES: frozenset[str] = frozenset(
    {OrderStatus.SUBMITTING.value, OrderStatus.UNKNOWN.value}
)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _now_utc(now: datetime | None) -> datetime:
    return _as_utc(now) if now is not None else utc_now()


def _new_correlation_id(correlation_id: str | None = None) -> str:
    if correlation_id and correlation_id.strip():
        return correlation_id.strip()
    return f"exec_{uuid.uuid4().hex[:16]}"


_SQLITE_WRITE_LOCK = threading.RLock()


def _dialect_write_guard(db: Session) -> AbstractContextManager[object]:
    """Serialize critical sections on SQLite where ``SELECT ... FOR UPDATE`` is unavailable.

    On PostgreSQL this is a no-op so real database row locks carry the synchronization.
    """
    if db.bind is not None and db.bind.dialect.name == "sqlite":
        return _SQLITE_WRITE_LOCK
    return nullcontext()


def _lock_order(db: Session, order_id: str) -> ExecutionOrder | None:
    stmt = select(ExecutionOrder).where(ExecutionOrder.id == order_id)
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def _append_event(
    db: Session,
    order: ExecutionOrder,
    *,
    from_status: str | None,
    to_status: str,
    reason_code: str | None = None,
    reason_message: str | None = None,
    correlation_id: str | None = None,
    created_at: datetime | None = None,
) -> OrderEvent:
    event = OrderEvent(
        order_id=order.id,
        from_status=from_status,
        to_status=to_status,
        reason_code=reason_code,
        reason_message=reason_message,
        correlation_id=correlation_id,
        created_at=created_at or utc_now(),
    )
    db.add(event)
    return event


def _apply_broker_result(
    db: Session,
    order: ExecutionOrder,
    result: BrokerOrderResult,
    *,
    now: datetime,
    correlation_id: str,
) -> bool:
    """Apply a confirmed broker state & cumulative fill delta idempotently.

    Returns ``True`` if any order state or fill total changed.
    """
    prev_status = order.status
    prev_filled = quantize_usd(order.filled_amount)
    prev_reserved = quantize_usd(order.reserved_amount)

    new_filled, new_reserved = apply_fill_update(
        prev_reserved,
        prev_filled,
        result.filled_amount,
    )

    next_status_enum = result.status
    if next_status_enum in TERMINAL_ORDER_STATUSES:
        new_filled, new_reserved = release_unused_reservation(new_filled)

    next_status = next_status_enum.value

    if result.broker_order_id:
        order.broker_order_id = result.broker_order_id
    order.raw_broker_status = result.raw_status
    order.filled_amount = new_filled
    order.reserved_amount = new_reserved

    if result.filled_qty > Decimal(order.filled_qty):
        order.filled_qty = result.filled_qty
    if result.avg_fill_price is not None:
        order.avg_fill_price = result.avg_fill_price

    order.claimed_by = None
    order.claimed_at = None
    order.claim_expires_at = None
    order.next_check_at = None
    order.status = next_status
    order.updated_at = now

    reason_code: str | None = None
    reason_message: str | None = None
    if next_status_enum == OrderStatus.FILLED:
        reason_message = (
            f"Order filled for ${format_usd(new_filled)} "
            f"(broker order {order.broker_order_id or 'confirmed'})."
        )
    elif next_status_enum == OrderStatus.PARTIAL:
        reason_message = (
            f"Partially filled ${format_usd(new_filled)} of ${format_usd(order.requested_amount)}; "
            f"${format_usd(new_reserved)} remains reserved."
        )
    elif next_status_enum == OrderStatus.SUBMITTED:
        reason_message = (
            f"Broker accepted order {order.broker_order_id or order.client_order_id}; "
            "awaiting fill."
        )
    elif next_status_enum == OrderStatus.CANCELED:
        reason_code = "BROKER_CANCELED"
        reason_message = (
            f"Order canceled by broker. Confirmed fill ${format_usd(new_filled)}; "
            "unused reservation released."
        )
    elif next_status_enum == OrderStatus.EXPIRED:
        reason_code = "BROKER_EXPIRED"
        reason_message = (
            f"Order expired at broker. Confirmed fill ${format_usd(new_filled)}; "
            "unused reservation released."
        )
    elif next_status_enum == OrderStatus.REJECTED:
        reason_code = "BROKER_REJECTED"
        reason_message = (
            f"Order rejected by broker (raw status: {result.raw_status}). "
            "Unused reservation released."
        )

    order.reason_code = reason_code
    order.reason_message = reason_message

    changed = (
        prev_status != next_status
        or prev_filled != new_filled
        or prev_reserved != new_reserved
    )
    if changed:
        _append_event(
            db,
            order,
            from_status=prev_status,
            to_status=next_status,
            reason_code=reason_code,
            reason_message=reason_message,
            correlation_id=correlation_id,
            created_at=now,
        )
    return changed


def create_or_get_intent(
    db: Session,
    user: User,
    rule: InvestmentRule,
    occurrence: ScheduledOccurrence,
    *,
    now: datetime | None = None,
    correlation_id: str | None = None,
) -> ExecutionOrder:
    """Atomically create a unique order intent and reserve budget capacity (or record SKIPPED).

    Enforces:
    - Invariant 1 (One occurrence -> one intent): unique ``occurrence_key`` & ``client_order_id``.
    - Invariant 2 (No double-spend under concurrency): locks ``monthly_plans`` row via
      :func:`lock_monthly_plan` before recalculating capacity and reserving funds in one commit.
    """
    current_time = _now_utc(now)
    corr_id = _new_correlation_id(correlation_id)

    with _dialect_write_guard(db):
        try:
            # Acquire the user+month plan lock FIRST so concurrent reservations for the same
            # budget month serialize before reading commitments and writing a new order.
            plan = lock_monthly_plan(db, user.id, occurrence.budget_month)

            existing = db.scalar(
                select(ExecutionOrder).where(
                    ExecutionOrder.occurrence_key == occurrence.occurrence_key
                )
            )
            if existing is not None:
                db.rollback()
                return existing

            requested_amount = quantize_usd(rule.amount)
            rule_cap = quantize_usd(rule.cap)
            breakdown, plan, _ = calculate_user_budget(db, user.id, occurrence.budget_month)

            status: OrderStatus
            reserved_amount: Decimal
            reason_code: str | None
            reason_message: str | None

            if not rule.enabled:
                status = OrderStatus.SKIPPED
                reserved_amount = ZERO
                reason_code = "RULE_DISABLED"
                reason_message = "Weekly DCA rule is disabled."
            elif plan is None:
                status = OrderStatus.SKIPPED
                reserved_amount = ZERO
                reason_code = "PLAN_MISSING"
                reason_message = (
                    f"No monthly spending plan configured for {occurrence.budget_month}."
                )
            elif breakdown.paper_commitments + requested_amount > rule_cap:
                status = OrderStatus.SKIPPED
                reserved_amount = ZERO
                reason_code = "CAP_EXCEEDED"
                reason_message = (
                    f"Monthly commitments (${format_usd(breakdown.paper_commitments)}) plus "
                    f"${format_usd(requested_amount)} would exceed the monthly cap "
                    f"(${format_usd(rule_cap)})."
                )
            elif breakdown.remaining_capacity < requested_amount:
                status = OrderStatus.SKIPPED
                reserved_amount = ZERO
                reason_code = "BUDGET_LOW"
                reason_message = (
                    f"Remaining paper budget (${format_usd(breakdown.remaining_capacity)}) "
                    f"is below requested purchase amount (${format_usd(requested_amount)})."
                )
            else:
                status = OrderStatus.QUEUED
                reserved_amount = requested_amount
                reason_code = None
                reason_message = (
                    f"Reserved ${format_usd(reserved_amount)} from {occurrence.budget_month} "
                    f"paper budget for {rule.symbol.upper()}."
                )

            order = ExecutionOrder(
                user_id=user.id,
                rule_id=rule.id,
                occurrence_key=occurrence.occurrence_key,
                client_order_id=occurrence.client_order_id,
                budget_month=occurrence.budget_month,
                scheduled_for=_as_utc(occurrence.scheduled_for) or current_time,
                symbol=rule.symbol.strip().upper(),
                currency="USD",
                rule_amount_snapshot=requested_amount,
                rule_cap_snapshot=rule_cap,
                rule_timezone_snapshot=rule.timezone,
                requested_amount=requested_amount,
                reserved_amount=reserved_amount,
                filled_amount=ZERO,
                filled_qty=Decimal("0.00000000"),
                avg_fill_price=None,
                status=status.value,
                reason_code=reason_code,
                reason_message=reason_message,
                attempt_count=0,
                created_at=current_time,
                updated_at=current_time,
            )
            db.add(order)
            db.flush()

            _append_event(
                db,
                order,
                from_status=None,
                to_status=order.status,
                reason_code=reason_code,
                reason_message=reason_message,
                correlation_id=corr_id,
                created_at=current_time,
            )
            db.commit()
            db.refresh(order)
            return order
        except IntegrityError:
            db.rollback()
            raced = db.scalar(
                select(ExecutionOrder).where(
                    ExecutionOrder.occurrence_key == occurrence.occurrence_key
                )
            )
            if raced is not None:
                return raced
            raise


def claim_and_submit_order(
    db: Session,
    order_id: str,
    broker: BrokerAdapter,
    *,
    worker_id: str = "local-worker",
    now: datetime | None = None,
    correlation_id: str | None = None,
    claim_ttl_seconds: int | None = None,
    execution_window_hours: int | None = None,
) -> ExecutionOrder:
    """Claim a ``QUEUED``/``WAITING_MARKET`` order in a short DB transaction, then submit.

    Two-phase transaction boundary:
    1. Short tx 1: lock order row, run pre-dispatch checks, persist ``SUBMITTING`` + claim
       lease + audit event, and **COMMIT** before any outbound broker order submission.
    2. Outbound call: ``broker.submit_notional_buy(...)`` outside the DB transaction.
    3. Short tx 2: adopt confirmed broker outcome, release reservation on explicit
       ``BrokerRejectedError``, or move to ``UNKNOWN`` **retaining the reservation** on
       timeout or ambiguous failure.
    """
    settings = get_settings()
    current_time = _now_utc(now)
    corr_id = _new_correlation_id(correlation_id)
    ttl_seconds = claim_ttl_seconds if claim_ttl_seconds is not None else settings.claim_ttl_seconds
    window_hours = (
        execution_window_hours
        if execution_window_hours is not None
        else settings.schedule_lookback_hours
    )

    # --- Short Transaction 1: Lock, validate pre-conditions, and claim ---
    with _dialect_write_guard(db):
        order = _lock_order(db, order_id)
        if order is None:
            raise LookupError(f"ExecutionOrder {order_id!r} not found.")

        if order.status not in CLAIMABLE_STATUSES:
            db.rollback()
            return order

        prev_status = order.status

        # Re-check whether the originating rule was disabled before dispatch.
        if order.rule_id is not None:
            rule = db.get(InvestmentRule, order.rule_id)
            if rule is not None and not rule.enabled:
                filled, reserved = release_unused_reservation(order.filled_amount)
                order.filled_amount = filled
                order.reserved_amount = reserved
                order.status = OrderStatus.SKIPPED.value
                order.reason_code = "RULE_DISABLED"
                order.reason_message = "Weekly DCA rule was disabled before broker dispatch."
                order.claimed_by = None
                order.claimed_at = None
                order.claim_expires_at = None
                order.next_check_at = None
                order.updated_at = current_time
                _append_event(
                    db,
                    order,
                    from_status=prev_status,
                    to_status=order.status,
                    reason_code=order.reason_code,
                    reason_message=order.reason_message,
                    correlation_id=corr_id,
                    created_at=current_time,
                )
                db.commit()
                db.refresh(order)
                return order

        # Check whether the scheduled execution window has expired.
        scheduled_utc = _as_utc(order.scheduled_for) or current_time
        if current_time > scheduled_utc + timedelta(hours=window_hours):
            filled, reserved = release_unused_reservation(order.filled_amount)
            order.filled_amount = filled
            order.reserved_amount = reserved
            order.status = OrderStatus.EXPIRED.value
            order.reason_code = "WINDOW_EXPIRED"
            order.reason_message = "Scheduled execution window expired before market dispatch."
            order.claimed_by = None
            order.claimed_at = None
            order.claim_expires_at = None
            order.next_check_at = None
            order.updated_at = current_time
            _append_event(
                db,
                order,
                from_status=prev_status,
                to_status=order.status,
                reason_code=order.reason_code,
                reason_message=order.reason_message,
                correlation_id=corr_id,
                created_at=current_time,
            )
            db.commit()
            db.refresh(order)
            return order

        # Broker pre-dispatch checks (market open, symbol eligibility, paper buying power).
        try:
            market = broker.get_market_status(now=current_time)
        except BrokerThrottledError as exc:
            order.reason_code = "BROKER_THROTTLED"
            order.reason_message = exc.message
            order.next_check_at = current_time + timedelta(
                seconds=max(5, int(exc.retry_after_seconds or 30))
            )
            order.updated_at = current_time
            _append_event(
                db,
                order,
                from_status=prev_status,
                to_status=prev_status,
                reason_code="BROKER_THROTTLED",
                reason_message=exc.message,
                correlation_id=corr_id,
                created_at=current_time,
            )
            db.commit()
            db.refresh(order)
            return order
        except Exception as exc:
            order.reason_code = "BROKER_TRANSIENT"
            order.reason_message = f"Unable to check market status before dispatch: {exc}"
            order.updated_at = current_time
            _append_event(
                db,
                order,
                from_status=prev_status,
                to_status=prev_status,
                reason_code="BROKER_TRANSIENT",
                reason_message=order.reason_message,
                correlation_id=corr_id,
                created_at=current_time,
            )
            db.commit()
            db.refresh(order)
            return order

        if not market.is_open:
            order.status = OrderStatus.WAITING_MARKET.value
            order.reason_code = "MARKET_CLOSED"
            order.reason_message = (
                "Market is closed; waiting for the next eligible trading session."
            )
            order.next_check_at = _as_utc(market.next_open)
            order.updated_at = current_time
            if prev_status != OrderStatus.WAITING_MARKET.value:
                _append_event(
                    db,
                    order,
                    from_status=prev_status,
                    to_status=OrderStatus.WAITING_MARKET.value,
                    reason_code=order.reason_code,
                    reason_message=order.reason_message,
                    correlation_id=corr_id,
                    created_at=current_time,
                )
            db.commit()
            db.refresh(order)
            return order

        try:
            symbol_ok = broker.is_symbol_eligible(order.symbol)
            account = broker.get_account_status()
        except BrokerThrottledError as exc:
            order.reason_code = "BROKER_THROTTLED"
            order.reason_message = exc.message
            order.next_check_at = current_time + timedelta(
                seconds=max(5, int(exc.retry_after_seconds or 30))
            )
            order.updated_at = current_time
            _append_event(
                db,
                order,
                from_status=prev_status,
                to_status=prev_status,
                reason_code="BROKER_THROTTLED",
                reason_message=exc.message,
                correlation_id=corr_id,
                created_at=current_time,
            )
            db.commit()
            db.refresh(order)
            return order
        except Exception as exc:
            order.reason_code = "BROKER_TRANSIENT"
            order.reason_message = f"Pre-dispatch broker eligibility check failed: {exc}"
            order.updated_at = current_time
            _append_event(
                db,
                order,
                from_status=prev_status,
                to_status=prev_status,
                reason_code="BROKER_TRANSIENT",
                reason_message=order.reason_message,
                correlation_id=corr_id,
                created_at=current_time,
            )
            db.commit()
            db.refresh(order)
            return order

        if not symbol_ok:
            filled, reserved = release_unused_reservation(order.filled_amount)
            order.filled_amount = filled
            order.reserved_amount = reserved
            order.status = OrderStatus.SKIPPED.value
            order.reason_code = "SYMBOL_INELIGIBLE"
            order.reason_message = (
                f"Symbol '{order.symbol}' is not eligible for notional paper orders."
            )
            order.next_check_at = None
            order.updated_at = current_time
            _append_event(
                db,
                order,
                from_status=prev_status,
                to_status=order.status,
                reason_code=order.reason_code,
                reason_message=order.reason_message,
                correlation_id=corr_id,
                created_at=current_time,
            )
            db.commit()
            db.refresh(order)
            return order

        requested_amount = quantize_usd(order.requested_amount)
        if account.trading_blocked or quantize_usd(account.buying_power) < requested_amount:
            filled, reserved = release_unused_reservation(order.filled_amount)
            order.filled_amount = filled
            order.reserved_amount = reserved
            order.status = OrderStatus.SKIPPED.value
            order.reason_code = "BUYING_POWER_LOW"
            order.reason_message = (
                f"Broker paper buying power (${format_usd(account.buying_power)}) is below "
                f"requested purchase amount (${format_usd(requested_amount)})."
            )
            order.next_check_at = None
            order.updated_at = current_time
            _append_event(
                db,
                order,
                from_status=prev_status,
                to_status=order.status,
                reason_code=order.reason_code,
                reason_message=order.reason_message,
                correlation_id=corr_id,
                created_at=current_time,
            )
            db.commit()
            db.refresh(order)
            return order

        # Persist the claim and transition to SUBMITTING, then COMMIT before outbound call.
        order.status = OrderStatus.SUBMITTING.value
        order.claimed_by = worker_id
        order.claimed_at = current_time
        order.claim_expires_at = current_time + timedelta(seconds=ttl_seconds)
        order.next_check_at = None
        order.reason_code = None
        order.reason_message = f"Claimed by worker '{worker_id}' for broker submission."
        order.updated_at = current_time
        _append_event(
            db,
            order,
            from_status=prev_status,
            to_status=OrderStatus.SUBMITTING.value,
            reason_code=None,
            reason_message=order.reason_message,
            correlation_id=corr_id,
            created_at=current_time,
        )
        db.commit()

        client_order_id = order.client_order_id
        symbol = order.symbol

    # --- Outbound Broker Call (NO open DB transaction / row lock) ---
    broker_result: BrokerOrderResult | None = None
    submit_error: Exception | None = None
    try:
        broker_result = broker.submit_notional_buy(
            client_order_id=client_order_id,
            symbol=symbol,
            amount_usd=requested_amount,
        )
    except Exception as exc:
        submit_error = exc

    # --- Short Transaction 2: Persist broker outcome ---
    outcome_time = utc_now() if now is None else current_time
    locked_order = _lock_order(db, order_id)
    if locked_order is None:
        raise LookupError(f"ExecutionOrder {order_id!r} disappeared after claim.")

    if broker_result is not None:
        _apply_broker_result(
            db,
            locked_order,
            broker_result,
            now=outcome_time,
            correlation_id=corr_id,
        )
        db.commit()
        db.refresh(locked_order)
        return locked_order

    if isinstance(submit_error, BrokerRejectedError):
        prev = locked_order.status
        filled, reserved = release_unused_reservation(locked_order.filled_amount)
        locked_order.filled_amount = filled
        locked_order.reserved_amount = reserved
        locked_order.status = OrderStatus.REJECTED.value
        locked_order.raw_broker_status = submit_error.raw_status or "rejected"
        locked_order.reason_code = "BROKER_REJECTED"
        locked_order.reason_message = submit_error.message
        locked_order.claimed_by = None
        locked_order.claimed_at = None
        locked_order.claim_expires_at = None
        locked_order.updated_at = outcome_time
        _append_event(
            db,
            locked_order,
            from_status=prev,
            to_status=OrderStatus.REJECTED.value,
            reason_code=locked_order.reason_code,
            reason_message=locked_order.reason_message,
            correlation_id=corr_id,
            created_at=outcome_time,
        )
        db.commit()
        db.refresh(locked_order)
        return locked_order

    # Invariant 4: Timeout or ambiguous error transitions to UNKNOWN and RETAINS reservation.
    prev = locked_order.status
    locked_order.status = OrderStatus.UNKNOWN.value
    locked_order.reason_code = "SUBMISSION_UNKNOWN"
    locked_order.reason_message = (
        str(submit_error)
        if submit_error is not None and str(submit_error)
        else "Submission outcome unknown; queued for broker lookup by client_order_id."
    )
    locked_order.claimed_by = None
    locked_order.claimed_at = None
    locked_order.claim_expires_at = None
    locked_order.updated_at = outcome_time
    _append_event(
        db,
        locked_order,
        from_status=prev,
        to_status=OrderStatus.UNKNOWN.value,
        reason_code=locked_order.reason_code,
        reason_message=locked_order.reason_message,
        correlation_id=corr_id,
        created_at=outcome_time,
    )
    db.commit()
    db.refresh(locked_order)
    return locked_order


def reconcile_order(
    db: Session,
    order_id: str,
    broker: BrokerAdapter,
    *,
    now: datetime | None = None,
    max_attempts: int | None = None,
    correlation_id: str | None = None,
) -> ExecutionOrder:
    """Reconcile an ``UNKNOWN``, expired ``SUBMITTING``, ``SUBMITTED``, or ``PARTIAL`` order.

    Never submits a replacement buy order. Queries the broker solely by
    ``client_order_id`` and escalates unresolved ``UNKNOWN`` orders to ``REVIEW``
    once ``attempt_count >= max_attempts`` while retaining the reservation.
    """
    settings = get_settings()
    current_time = _now_utc(now)
    corr_id = _new_correlation_id(correlation_id)
    attempt_limit = max_attempts if max_attempts is not None else settings.reconcile_max_attempts

    # --- Short Transaction 1: Inspect status & recover expired SUBMITTING lease ---
    order = _lock_order(db, order_id)
    if order is None:
        raise LookupError(f"ExecutionOrder {order_id!r} not found.")

    if (
        order.status == OrderStatus.REVIEW.value
        or OrderStatus(order.status) in TERMINAL_ORDER_STATUSES
    ):
        db.rollback()
        return order

    if order.status == OrderStatus.SUBMITTING.value:
        expires_at = _as_utc(order.claim_expires_at)
        if expires_at is not None and expires_at > current_time:
            # Claim lease is still valid; another worker owns this submission.
            db.rollback()
            return order
        order.status = OrderStatus.UNKNOWN.value
        order.reason_code = "SUBMISSION_UNKNOWN"
        order.reason_message = (
            "Worker claim lease expired before broker outcome was persisted; "
            "reconciling by client_order_id."
        )
        order.claimed_by = None
        order.claimed_at = None
        order.claim_expires_at = None
        order.updated_at = current_time
        _append_event(
            db,
            order,
            from_status=OrderStatus.SUBMITTING.value,
            to_status=OrderStatus.UNKNOWN.value,
            reason_code=order.reason_code,
            reason_message=order.reason_message,
            correlation_id=corr_id,
            created_at=current_time,
        )
        db.commit()

    elif order.status not in RECONCILABLE_STATUSES:
        db.rollback()
        return order
    else:
        # Release lock before making outbound broker lookup.
        db.rollback()

    client_order_id = order.client_order_id

    # --- Outbound Broker Lookup (outside DB transaction) ---
    broker_result: BrokerOrderResult | None = None
    lookup_error: Exception | None = None
    try:
        broker_result = broker.lookup_order_by_client_id(client_order_id)
    except Exception as exc:
        lookup_error = exc

    # --- Short Transaction 2: Apply lookup result ---
    locked_order = _lock_order(db, order_id)
    if locked_order is None:
        raise LookupError(f"ExecutionOrder {order_id!r} disappeared during reconciliation.")

    if (
        locked_order.status == OrderStatus.REVIEW.value
        or OrderStatus(locked_order.status) in TERMINAL_ORDER_STATUSES
    ):
        db.rollback()
        return locked_order

    if isinstance(lookup_error, BrokerThrottledError):
        locked_order.reason_code = "BROKER_THROTTLED"
        locked_order.reason_message = lookup_error.message
        locked_order.next_check_at = current_time + timedelta(
            seconds=max(5, int(lookup_error.retry_after_seconds or 30))
        )
        locked_order.updated_at = current_time
        _append_event(
            db,
            locked_order,
            from_status=locked_order.status,
            to_status=locked_order.status,
            reason_code="BROKER_THROTTLED",
            reason_message=lookup_error.message,
            correlation_id=corr_id,
            created_at=current_time,
        )
        db.commit()
        db.refresh(locked_order)
        return locked_order

    if broker_result is not None:
        _apply_broker_result(
            db,
            locked_order,
            broker_result,
            now=current_time,
            correlation_id=corr_id,
        )
        db.commit()
        db.refresh(locked_order)
        return locked_order

    # Lookup was inconclusive (returned None or transient error).
    detail = (
        str(lookup_error)
        if lookup_error is not None and str(lookup_error)
        else f"No broker record returned for client_order_id '{client_order_id}'."
    )

    if locked_order.status == OrderStatus.UNKNOWN.value:
        locked_order.attempt_count += 1
        locked_order.updated_at = current_time

        if locked_order.attempt_count >= attempt_limit:
            locked_order.status = OrderStatus.REVIEW.value
            locked_order.reason_code = "RECONCILE_EXHAUSTED"
            locked_order.reason_message = (
                f"Broker lookup remained inconclusive after {locked_order.attempt_count} attempts "
                f"({detail}). Reservation of ${format_usd(locked_order.reserved_amount)} is "
                "retained pending manual review."
            )
            _append_event(
                db,
                locked_order,
                from_status=OrderStatus.UNKNOWN.value,
                to_status=OrderStatus.REVIEW.value,
                reason_code=locked_order.reason_code,
                reason_message=locked_order.reason_message,
                correlation_id=corr_id,
                created_at=current_time,
            )
        else:
            locked_order.reason_code = "SUBMISSION_UNKNOWN"
            locked_order.reason_message = (
                f"Reconciliation attempt {locked_order.attempt_count}/{attempt_limit} "
                f"inconclusive: {detail}"
            )
            _append_event(
                db,
                locked_order,
                from_status=OrderStatus.UNKNOWN.value,
                to_status=OrderStatus.UNKNOWN.value,
                reason_code=locked_order.reason_code,
                reason_message=locked_order.reason_message,
                correlation_id=corr_id,
                created_at=current_time,
            )
        db.commit()
        db.refresh(locked_order)
        return locked_order

    # Order is SUBMITTED or PARTIAL and encountered a transient lookup miss/error: retain state.
    locked_order.reason_code = "BROKER_TRANSIENT"
    locked_order.reason_message = f"Temporary broker lookup failure: {detail}"
    locked_order.updated_at = current_time
    _append_event(
        db,
        locked_order,
        from_status=locked_order.status,
        to_status=locked_order.status,
        reason_code=locked_order.reason_code,
        reason_message=locked_order.reason_message,
        correlation_id=corr_id,
        created_at=current_time,
    )
    db.commit()
    db.refresh(locked_order)
    return locked_order


def run_due_rules(
    db: Session,
    broker: BrokerAdapter,
    *,
    now: datetime | None = None,
    worker_id: str = "local-worker",
    correlation_id: str | None = None,
    lookback_hours: int | None = None,
) -> list[ExecutionOrder]:
    """Scan all enabled weekly DCA rules for due occurrences and execute claimable orders."""
    settings = get_settings()
    current_time = _now_utc(now)
    corr_id = _new_correlation_id(correlation_id)
    window = lookback_hours if lookback_hours is not None else settings.schedule_lookback_hours

    processed: dict[str, ExecutionOrder] = {}

    enabled_rules = db.scalars(
        select(InvestmentRule)
        .where(InvestmentRule.enabled.is_(True))
        .order_by(InvestmentRule.id.asc())
    ).all()

    for rule in enabled_rules:
        user = db.get(User, rule.user_id)
        if user is None:
            continue
        existing_keys = set(
            db.scalars(
                select(ExecutionOrder.occurrence_key).where(ExecutionOrder.rule_id == rule.id)
            ).all()
        )
        due_occurrences = find_due_occurrences(
            rule.id,
            rule.weekday,
            rule.local_time,
            rule.timezone,
            now=current_time,
            lookback_hours=window,
            existing_keys=existing_keys,
        )
        for occurrence in due_occurrences:
            intent = create_or_get_intent(
                db,
                user,
                rule,
                occurrence,
                now=current_time,
                correlation_id=corr_id,
            )
            processed[intent.id] = intent

    claimable_orders = db.scalars(
        select(ExecutionOrder)
        .where(ExecutionOrder.status.in_(CLAIMABLE_STATUSES))
        .order_by(ExecutionOrder.scheduled_for.asc(), ExecutionOrder.created_at.asc())
    ).all()

    for order in claimable_orders:
        next_check = _as_utc(order.next_check_at)
        if next_check is not None and next_check > current_time:
            continue
        updated = claim_and_submit_order(
            db,
            order.id,
            broker,
            worker_id=worker_id,
            now=current_time,
            correlation_id=corr_id,
            execution_window_hours=window,
        )
        processed[updated.id] = updated

    return list(processed.values())


def reconcile_unfinished_orders(
    db: Session,
    broker: BrokerAdapter,
    *,
    now: datetime | None = None,
    max_attempts: int | None = None,
    correlation_id: str | None = None,
) -> list[ExecutionOrder]:
    """Scan PostgreSQL for unfinished orders and reconcile each via ``client_order_id``."""
    current_time = _now_utc(now)
    corr_id = _new_correlation_id(correlation_id)

    candidates = db.scalars(
        select(ExecutionOrder)
        .where(ExecutionOrder.status.in_(RECONCILABLE_STATUSES))
        .order_by(ExecutionOrder.created_at.asc(), ExecutionOrder.id.asc())
    ).all()

    reconciled: list[ExecutionOrder] = []
    for order in candidates:
        if order.status == OrderStatus.SUBMITTING.value:
            expires_at = _as_utc(order.claim_expires_at)
            if expires_at is not None and expires_at > current_time:
                continue
        next_check = _as_utc(order.next_check_at)
        if next_check is not None and next_check > current_time:
            continue
        updated = reconcile_order(
            db,
            order.id,
            broker,
            now=current_time,
            max_attempts=max_attempts,
            correlation_id=corr_id,
        )
        reconciled.append(updated)

    return reconciled


def get_execution_telemetry(db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """Compute operational signals for unresolved orders (Blueprint Section 9)."""
    current_time = _now_utc(now)
    unresolved = db.scalars(
        select(ExecutionOrder)
        .where(ExecutionOrder.status.in_(UNRESOLVED_STATUSES))
        .order_by(ExecutionOrder.created_at.asc())
    ).all()
    review_orders = db.scalars(
        select(ExecutionOrder.id).where(ExecutionOrder.status == OrderStatus.REVIEW.value)
    ).all()

    oldest = unresolved[0] if unresolved else None
    oldest_age_seconds: int | None = None
    if oldest is not None:
        oldest_created = _as_utc(oldest.created_at) or current_time
        oldest_age_seconds = max(0, int((current_time - oldest_created).total_seconds()))

    return {
        "unresolved_order_count": len(unresolved),
        "oldest_unresolved_order_id": oldest.id if oldest is not None else None,
        "oldest_unresolved_order_age_seconds": oldest_age_seconds,
        "review_order_count": len(review_orders),
    }
