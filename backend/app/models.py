from __future__ import annotations

import enum
import secrets
import threading
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def new_uuid() -> str:
    """Return a new UUID4 string."""
    return str(uuid.uuid4())


_UUID7_LOCK = threading.Lock()
_UUID7_LAST_MS = 0
_UUID7_SEQ = 0


def new_sortable_uuid() -> str:
    """Return a monotonic RFC 9562 UUIDv7 string for deterministic chronological tie-breaking."""
    global _UUID7_LAST_MS, _UUID7_SEQ
    with _UUID7_LOCK:
        now_ms = time.time_ns() // 1_000_000
        if now_ms <= _UUID7_LAST_MS:
            _UUID7_SEQ = (_UUID7_SEQ + 1) & 0xFFF
            if _UUID7_SEQ == 0:
                _UUID7_LAST_MS += 1
            ts_ms = _UUID7_LAST_MS
        else:
            _UUID7_LAST_MS = now_ms
            _UUID7_SEQ = 0
            ts_ms = now_ms
        seq = _UUID7_SEQ

    rand_b = secrets.randbits(62)
    value = (
        ((ts_ms & 0xFFFFFFFFFFFF) << 80)
        | (0x7 << 76)
        | ((seq & 0xFFF) << 64)
        | (0x2 << 62)
        | rand_b
    )
    return str(uuid.UUID(int=value))


class TransactionType(enum.StrEnum):
    INCOME = "income"
    EXPENSE = "expense"


class OrderStatus(enum.StrEnum):
    QUEUED = "QUEUED"
    WAITING_MARKET = "WAITING_MARKET"
    SUBMITTING = "SUBMITTING"
    SUBMITTED = "SUBMITTED"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    UNKNOWN = "UNKNOWN"
    REVIEW = "REVIEW"
    CANCELED = "CANCELED"
    EXPIRED = "EXPIRED"
    REJECTED = "REJECTED"
    SKIPPED = "SKIPPED"


TERMINAL_ORDER_STATUSES: frozenset[OrderStatus] = frozenset(
    {
        OrderStatus.FILLED,
        OrderStatus.CANCELED,
        OrderStatus.EXPIRED,
        OrderStatus.REJECTED,
        OrderStatus.SKIPPED,
    }
)

ACTIVE_ORDER_STATUSES: frozenset[OrderStatus] = frozenset(
    {
        OrderStatus.QUEUED,
        OrderStatus.WAITING_MARKET,
        OrderStatus.SUBMITTING,
        OrderStatus.SUBMITTED,
        OrderStatus.PARTIAL,
        OrderStatus.UNKNOWN,
        OrderStatus.REVIEW,
    }
)

_ORDER_STATUS_CHECK_SQL = (
    "status IN ("
    + ", ".join(f"'{status.value}'" for status in OrderStatus)
    + ")"
)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("email", name="uq_users_email"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="UTC", server_default="UTC"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    accounts: Mapped[list[Account]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    refresh_sessions: Mapped[list[RefreshSession]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    monthly_plans: Mapped[list[MonthlyPlan]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    investment_rule: Mapped[InvestmentRule | None] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )


class RefreshSession(Base):
    __tablename__ = "refresh_sessions"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_refresh_sessions_token_hash"),
        Index("ix_refresh_sessions_user_expires", "user_id", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    replaced_by_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("refresh_sessions.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    user: Mapped[User] = relationship(back_populates="refresh_sessions")


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_accounts_user_name"),
        Index("ix_accounts_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="USD", server_default="USD"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    user: Mapped[User] = relationship(back_populates="accounts")
    transactions: Mapped[list[Transaction]] = relationship(back_populates="account")


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("reverses_transaction_id", name="uq_transactions_reverses_transaction_id"),
        CheckConstraint("type IN ('income', 'expense')", name="ck_transactions_type"),
        CheckConstraint(
            "(reverses_transaction_id IS NULL AND amount > 0) "
            "OR (reverses_transaction_id IS NOT NULL AND amount < 0)",
            name="ck_transactions_amount_sign",
        ),
        Index("ix_transactions_user_month_created", "user_id", "budget_month", "created_at", "id"),
        Index("ix_transactions_user_occurred", "user_id", "occurred_at", "id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    account_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False
    )
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="USD", server_default="USD"
    )
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    budget_month: Mapped[str] = mapped_column(String(7), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    reverses_transaction_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("transactions.id", ondelete="RESTRICT"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    account: Mapped[Account] = relationship(back_populates="transactions")
    reversal: Mapped[Transaction | None] = relationship(
        remote_side=[reverses_transaction_id],
        uselist=False,
        viewonly=True,
    )


class MonthlyPlan(Base):
    __tablename__ = "monthly_plans"
    __table_args__ = (
        UniqueConstraint("user_id", "month", name="uq_monthly_plans_user_month"),
        CheckConstraint("reserve_contribution >= 0", name="ck_monthly_plans_reserve_nonneg"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    month: Mapped[str] = mapped_column(String(7), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="USD", server_default="USD"
    )
    reserve_contribution: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    user: Mapped[User] = relationship(back_populates="monthly_plans")
    category_limits: Mapped[list[CategoryLimit]] = relationship(
        back_populates="monthly_plan",
        cascade="all, delete-orphan",
        order_by="CategoryLimit.category",
    )


class CategoryLimit(Base):
    __tablename__ = "category_limits"
    __table_args__ = (
        UniqueConstraint("monthly_plan_id", "category", name="uq_category_limits_plan_category"),
        CheckConstraint("limit_amount >= 0", name="ck_category_limits_amount_nonneg"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    monthly_plan_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("monthly_plans.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    limit_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    monthly_plan: Mapped[MonthlyPlan] = relationship(back_populates="category_limits")


class InvestmentRule(Base):
    __tablename__ = "investment_rules"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_investment_rules_user_id"),
        CheckConstraint("amount > 0", name="ck_investment_rules_amount_pos"),
        CheckConstraint("cap >= 0", name="ck_investment_rules_cap_nonneg"),
        CheckConstraint("weekday >= 0 AND weekday <= 6", name="ck_investment_rules_weekday_range"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    cap: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    symbol: Mapped[str] = mapped_column(
        String(16), nullable=False, default="SPY", server_default="SPY"
    )
    weekday: Mapped[int] = mapped_column(Integer, nullable=False)
    local_time: Mapped[str] = mapped_column(String(5), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    user: Mapped[User] = relationship(back_populates="investment_rule")
    orders: Mapped[list[ExecutionOrder]] = relationship(back_populates="rule")


class ExecutionOrder(Base):
    __tablename__ = "execution_orders"
    __table_args__ = (
        UniqueConstraint("occurrence_key", name="uq_execution_orders_occurrence_key"),
        UniqueConstraint("client_order_id", name="uq_execution_orders_client_order_id"),
        CheckConstraint("requested_amount >= 0", name="ck_execution_orders_requested_nonneg"),
        CheckConstraint("reserved_amount >= 0", name="ck_execution_orders_reserved_nonneg"),
        CheckConstraint("filled_amount >= 0", name="ck_execution_orders_filled_nonneg"),
        CheckConstraint("filled_qty >= 0", name="ck_execution_orders_qty_nonneg"),
        CheckConstraint("attempt_count >= 0", name="ck_execution_orders_attempts_nonneg"),
        CheckConstraint(_ORDER_STATUS_CHECK_SQL, name="ck_execution_orders_status_valid"),
        Index("ix_execution_orders_user_month", "user_id", "budget_month"),
        Index("ix_execution_orders_user_status_created", "user_id", "status", "created_at", "id"),
        Index("ix_execution_orders_status_claim", "status", "claim_expires_at"),
        Index("ix_execution_orders_broker_order_id", "broker_order_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    rule_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("investment_rules.id", ondelete="SET NULL"), nullable=True
    )
    occurrence_key: Mapped[str] = mapped_column(String(128), nullable=False)
    client_order_id: Mapped[str] = mapped_column(String(128), nullable=False)
    budget_month: Mapped[str] = mapped_column(String(7), nullable=False)
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    symbol: Mapped[str] = mapped_column(String(16), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="USD", server_default="USD"
    )
    rule_amount_snapshot: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    rule_cap_snapshot: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    rule_timezone_snapshot: Mapped[str] = mapped_column(String(64), nullable=False)

    requested_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    reserved_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    filled_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    filled_qty: Mapped[Decimal] = mapped_column(
        Numeric(18, 8), nullable=False, default=Decimal("0.00000000"), server_default="0.00000000"
    )
    avg_fill_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)

    status: Mapped[str] = mapped_column(String(32), nullable=False)
    raw_broker_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    broker_order_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason_message: Mapped[str | None] = mapped_column(String(500), nullable=True)

    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    claimed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    rule: Mapped[InvestmentRule | None] = relationship(back_populates="orders")
    events: Mapped[list[OrderEvent]] = relationship(
        back_populates="order",
        cascade="all, delete-orphan",
        order_by="(OrderEvent.created_at, OrderEvent.id)",
    )


class OrderEvent(Base):
    __tablename__ = "order_events"
    __table_args__ = (Index("ix_order_events_order_created", "order_id", "created_at", "id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_sortable_uuid)
    order_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("execution_orders.id", ondelete="CASCADE"), nullable=False
    )
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    order: Mapped[ExecutionOrder] = relationship(back_populates="events")


class RequestKey(Base):
    __tablename__ = "request_keys"
    __table_args__ = (
        UniqueConstraint("user_id", "operation", "key", name="uq_request_keys_user_op_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class FakeBrokerOrder(Base):
    __tablename__ = "fake_broker_orders"
    __table_args__ = (
        UniqueConstraint("client_order_id", name="uq_fake_broker_orders_client_order_id"),
        UniqueConstraint("broker_order_id", name="uq_fake_broker_orders_broker_order_id"),
        CheckConstraint("notional_amount > 0", name="ck_fake_broker_orders_notional_pos"),
        CheckConstraint("filled_amount >= 0", name="ck_fake_broker_orders_filled_nonneg"),
        CheckConstraint("filled_qty >= 0", name="ck_fake_broker_orders_qty_nonneg"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    client_order_id: Mapped[str] = mapped_column(String(128), nullable=False)
    broker_order_id: Mapped[str] = mapped_column(String(128), nullable=False)
    symbol: Mapped[str] = mapped_column(String(16), nullable=False)
    notional_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    filled_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    filled_qty: Mapped[Decimal] = mapped_column(
        Numeric(18, 8), nullable=False, default=Decimal("0.00000000"), server_default="0.00000000"
    )
    avg_fill_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
