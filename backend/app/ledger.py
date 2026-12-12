from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, desc, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.budget import (
    ZERO,
    BudgetBreakdown,
    BudgetInputs,
    BudgetOrderCommitment,
    BudgetTransaction,
    calculate_budget,
    format_usd,
    normalize_category,
    quantize_usd,
)
from app.models import (
    Account,
    CategoryLimit,
    ExecutionOrder,
    MonthlyPlan,
    RequestKey,
    Transaction,
    TransactionType,
    User,
    utc_now,
)
from app.schedule import ensure_utc, resolve_budget_month, validate_month
from app.schemas import (
    CategoryBreakdown,
    CategoryLimitResponse,
    DashboardResponse,
    MonthlyPlanPut,
    MonthlyPlanResponse,
    ReversalRequest,
    ReversalResponse,
    TransactionCreate,
    TransactionListResponse,
    TransactionResponse,
    YearlyMonthSummary,
    YearlyOverviewResponse,
)

OP_CREATE_TRANSACTION = "create_transaction"
OP_REVERSE_TRANSACTION = "reverse_transaction"
DEFAULT_ACCOUNT_NAME = "Main Wallet"


class DomainError(Exception):
    """Base domain exception translated into the structured API error envelope."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        field: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.field = field


class ResourceNotFoundError(DomainError):
    def __init__(self, message: str = "Requested resource was not found.") -> None:
        super().__init__("RESOURCE_NOT_FOUND", message, status_code=404)


class IdempotencyConflictError(DomainError):
    def __init__(
        self,
        message: str = "This request key was already used with different input.",
    ) -> None:
        super().__init__("IDEMPOTENCY_CONFLICT", message, status_code=409)


class AlreadyReversedError(DomainError):
    def __init__(self, message: str = "This transaction has already been reversed.") -> None:
        super().__init__("ALREADY_REVERSED", message, status_code=409)


class ValidationDomainError(DomainError):
    def __init__(self, code: str, message: str, *, field: str | None = None) -> None:
        super().__init__(code, message, status_code=422, field=field)


def compute_request_hash(payload: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hash over a canonicalized JSON payload."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate_idempotency_key(idempotency_key: str) -> str:
    cleaned = idempotency_key.strip()
    if not cleaned or len(cleaned) > 128:
        raise ValidationDomainError(
            "INVALID_IDEMPOTENCY_KEY",
            "Idempotency-Key header is required and must be 1-128 characters.",
            field="Idempotency-Key",
        )
    return cleaned


def lock_monthly_plan(db: Session, user_id: str, month: str) -> MonthlyPlan | None:
    """Fetch and row-lock a user's ``MonthlyPlan`` when running on PostgreSQL.

    Acquiring this row lock serializes concurrent capacity-mutating writes
    (transactions, reversals, plan updates, and order reservations) for the
    same ``(user_id, month)``.
    """
    stmt = (
        select(MonthlyPlan)
        .where(MonthlyPlan.user_id == user_id, MonthlyPlan.month == month)
        .options(selectinload(MonthlyPlan.category_limits))
    )
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def get_or_create_default_account(db: Session, user_id: str, currency: str = "USD") -> Account:
    """Return the user's default account, creating one if none exists yet."""
    account = db.scalar(
        select(Account)
        .where(Account.user_id == user_id)
        .order_by(Account.created_at.asc(), Account.id.asc())
    )
    if account is not None:
        return account

    account = Account(user_id=user_id, name=DEFAULT_ACCOUNT_NAME, currency=currency)
    db.add(account)
    db.flush()
    return account


def ensure_account_owned(db: Session, user_id: str, account_id: str | None) -> Account:
    """Resolve an account strictly scoped to ``user_id``."""
    if account_id is None:
        return get_or_create_default_account(db, user_id)
    account = db.scalar(
        select(Account).where(Account.id == account_id, Account.user_id == user_id)
    )
    if account is None:
        raise ResourceNotFoundError("Account not found.")
    return account


def _to_transaction_response(tx: Transaction, *, is_reversed: bool = False) -> TransactionResponse:
    return TransactionResponse(
        id=tx.id,
        account_id=tx.account_id,
        type=TransactionType(tx.type),
        amount=quantize_usd(tx.amount),
        currency=tx.currency,
        category=tx.category,
        budget_month=tx.budget_month,
        occurred_at=_as_utc(tx.occurred_at),
        note=tx.note,
        reason=tx.reason,
        reverses_transaction_id=tx.reverses_transaction_id,
        is_reversed=is_reversed,
        created_at=_as_utc(tx.created_at),
    )


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _lookup_request_key(
    db: Session, user_id: str, operation: str, key: str
) -> RequestKey | None:
    return db.scalar(
        select(RequestKey).where(
            RequestKey.user_id == user_id,
            RequestKey.operation == operation,
            RequestKey.key == key,
        )
    )


def create_transaction(
    db: Session,
    user: User,
    payload: TransactionCreate,
    idempotency_key: str,
) -> tuple[TransactionResponse, int]:
    """Create a manual ledger transaction idempotently within a single DB transaction.

    Returns ``(TransactionResponse, status_code)``. Replaying the same
    ``idempotency_key`` with an identical payload returns the cached original
    response; reusing it with a different payload raises :class:`IdempotencyConflictError`.
    """
    key = _validate_idempotency_key(idempotency_key)
    occurred_utc = ensure_utc(payload.occurred_at)
    canonical_payload = {
        "type": payload.type.value,
        "amount": format_usd(payload.amount),
        "currency": payload.currency.upper(),
        "category": normalize_category(payload.category),
        "occurred_at": occurred_utc.isoformat(),
        "account_id": payload.account_id,
        "note": payload.note,
    }
    request_hash = compute_request_hash(canonical_payload)

    existing_key = _lookup_request_key(db, user.id, OP_CREATE_TRANSACTION, key)
    if existing_key is not None:
        if existing_key.request_hash != request_hash:
            raise IdempotencyConflictError()
        return (
            TransactionResponse.model_validate(existing_key.response_body),
            existing_key.status_code,
        )

    budget_month = resolve_budget_month(occurred_utc, user.timezone)

    try:
        lock_monthly_plan(db, user.id, budget_month)
        account = ensure_account_owned(db, user.id, payload.account_id)

        tx = Transaction(
            user_id=user.id,
            account_id=account.id,
            type=payload.type.value,
            amount=quantize_usd(payload.amount),
            currency=payload.currency.upper(),
            category=normalize_category(payload.category),
            budget_month=budget_month,
            occurred_at=occurred_utc,
            note=payload.note,
            created_at=utc_now(),
        )
        db.add(tx)
        db.flush()

        response = _to_transaction_response(tx, is_reversed=False)
        status_code = 201

        db.add(
            RequestKey(
                user_id=user.id,
                operation=OP_CREATE_TRANSACTION,
                key=key,
                request_hash=request_hash,
                status_code=status_code,
                response_body=response.model_dump(mode="json"),
                created_at=utc_now(),
            )
        )
        db.commit()
        return response, status_code
    except IntegrityError as exc:
        db.rollback()
        raced_key = _lookup_request_key(db, user.id, OP_CREATE_TRANSACTION, key)
        if raced_key is not None:
            if raced_key.request_hash != request_hash:
                raise IdempotencyConflictError() from exc
            return (
                TransactionResponse.model_validate(raced_key.response_body),
                raced_key.status_code,
            )
        raise


def reverse_transaction(
    db: Session,
    user: User,
    transaction_id: str,
    payload: ReversalRequest,
    idempotency_key: str,
) -> tuple[ReversalResponse, int]:
    """Append a single full reversal linked to an original transaction.

    The reversal inherits the original transaction's ``budget_month``, ``type``,
    ``category``, and ``account_id`` with a negated ``amount``, while recording
    the current timestamp for when the correction was applied.
    """
    key = _validate_idempotency_key(idempotency_key)
    canonical_payload = {
        "transaction_id": transaction_id,
        "reason": payload.reason.strip(),
    }
    request_hash = compute_request_hash(canonical_payload)

    existing_key = _lookup_request_key(db, user.id, OP_REVERSE_TRANSACTION, key)
    if existing_key is not None:
        if existing_key.request_hash != request_hash:
            raise IdempotencyConflictError()
        return (
            ReversalResponse.model_validate(existing_key.response_body),
            existing_key.status_code,
        )

    original = db.scalar(
        select(Transaction).where(
            Transaction.id == transaction_id,
            Transaction.user_id == user.id,
        )
    )
    if original is None:
        raise ResourceNotFoundError("Transaction not found.")

    if original.reverses_transaction_id is not None:
        raise ValidationDomainError(
            "INVALID_TRANSACTION",
            "Cannot reverse an entry that is already a reversal.",
            field="transaction_id",
        )

    try:
        lock_monthly_plan(db, user.id, original.budget_month)

        existing_reversal = db.scalar(
            select(Transaction.id).where(Transaction.reverses_transaction_id == original.id)
        )
        if existing_reversal is not None:
            raise AlreadyReversedError()

        now = utc_now()
        reversal_tx = Transaction(
            user_id=user.id,
            account_id=original.account_id,
            type=original.type,
            amount=-quantize_usd(original.amount),
            currency=original.currency,
            category=original.category,
            budget_month=original.budget_month,
            occurred_at=now,
            reason=payload.reason.strip(),
            reverses_transaction_id=original.id,
            created_at=now,
        )
        db.add(reversal_tx)
        db.flush()

        tx_response = _to_transaction_response(reversal_tx, is_reversed=False)
        response = ReversalResponse(
            reversal_id=reversal_tx.id,
            original_id=original.id,
            transaction=tx_response,
        )
        status_code = 201

        db.add(
            RequestKey(
                user_id=user.id,
                operation=OP_REVERSE_TRANSACTION,
                key=key,
                request_hash=request_hash,
                status_code=status_code,
                response_body=response.model_dump(mode="json"),
                created_at=now,
            )
        )
        db.commit()
        return response, status_code
    except IntegrityError as exc:
        db.rollback()
        raced_key = _lookup_request_key(db, user.id, OP_REVERSE_TRANSACTION, key)
        if raced_key is not None:
            if raced_key.request_hash != request_hash:
                raise IdempotencyConflictError() from exc
            return (
                ReversalResponse.model_validate(raced_key.response_body),
                raced_key.status_code,
            )
        existing_reversal = db.scalar(
            select(Transaction.id).where(Transaction.reverses_transaction_id == original.id)
        )
        if existing_reversal is not None:
            raise AlreadyReversedError() from exc
        raise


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


def list_transactions(
    db: Session,
    user: User,
    *,
    month: str | None = None,
    cursor: str | None = None,
    limit: int = 50,
) -> TransactionListResponse:
    """List a user's ledger entries ordered newest-first with keyset pagination."""
    page_size = max(1, min(limit, 100))
    stmt = select(Transaction).where(Transaction.user_id == user.id)

    if month is not None:
        try:
            validated_month = validate_month(month)
        except ValueError as exc:
            raise ValidationDomainError("INVALID_MONTH", str(exc), field="month") from exc
        stmt = stmt.where(Transaction.budget_month == validated_month)

    if cursor is not None:
        cursor_dt, cursor_id = _decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                Transaction.created_at < cursor_dt,
                and_(Transaction.created_at == cursor_dt, Transaction.id < cursor_id),
            )
        )

    rows = db.scalars(
        stmt.order_by(desc(Transaction.created_at), desc(Transaction.id)).limit(page_size + 1)
    ).all()

    has_more = len(rows) > page_size
    page_rows = rows[:page_size]

    tx_ids = [row.id for row in page_rows]
    reversed_ids: set[str] = set()
    if tx_ids:
        reversed_ids = set(
            db.scalars(
                select(Transaction.reverses_transaction_id).where(
                    Transaction.reverses_transaction_id.in_(tx_ids)
                )
            ).all()
        )

    items = [
        _to_transaction_response(row, is_reversed=(row.id in reversed_ids))
        for row in page_rows
    ]
    next_cursor = (
        _encode_cursor(page_rows[-1].created_at, page_rows[-1].id)
        if has_more and page_rows
        else None
    )
    return TransactionListResponse(items=items, next_cursor=next_cursor)


def get_monthly_plan(db: Session, user_id: str, month: str) -> MonthlyPlan | None:
    """Load a user's monthly plan with category limits."""
    return db.scalar(
        select(MonthlyPlan)
        .where(MonthlyPlan.user_id == user_id, MonthlyPlan.month == month)
        .options(selectinload(MonthlyPlan.category_limits))
    )


def upsert_monthly_plan(
    db: Session,
    user: User,
    month: str,
    payload: MonthlyPlanPut,
) -> MonthlyPlanResponse:
    """Create or replace a user's monthly spending plan and category limits."""
    try:
        validated_month = validate_month(month)
    except ValueError as exc:
        raise ValidationDomainError("INVALID_MONTH", str(exc), field="month") from exc

    now = utc_now()
    plan = lock_monthly_plan(db, user.id, validated_month)
    if plan is None:
        plan = MonthlyPlan(
            user_id=user.id,
            month=validated_month,
            currency=payload.currency.upper(),
            reserve_contribution=quantize_usd(payload.reserve_contribution),
            created_at=now,
            updated_at=now,
        )
        db.add(plan)
        db.flush()
    else:
        plan.currency = payload.currency.upper()
        plan.reserve_contribution = quantize_usd(payload.reserve_contribution)
        plan.updated_at = now

    existing_by_cat = {item.category: item for item in plan.category_limits}
    desired_by_cat = {
        normalize_category(item.category): quantize_usd(item.limit_amount)
        for item in payload.category_limits
    }

    for cat, existing_row in list(existing_by_cat.items()):
        if cat not in desired_by_cat:
            plan.category_limits.remove(existing_row)

    for cat, limit_amount in sorted(desired_by_cat.items()):
        if cat in existing_by_cat:
            existing_by_cat[cat].limit_amount = limit_amount
            existing_by_cat[cat].updated_at = now
        else:
            plan.category_limits.append(
                CategoryLimit(
                    monthly_plan_id=plan.id,
                    category=cat,
                    limit_amount=limit_amount,
                    created_at=now,
                    updated_at=now,
                )
            )

    db.commit()
    db.refresh(plan)

    sorted_limits = sorted(plan.category_limits, key=lambda c: c.category)
    return MonthlyPlanResponse(
        id=plan.id,
        month=plan.month,
        currency=plan.currency,
        reserve_contribution=quantize_usd(plan.reserve_contribution),
        category_limits=[
            CategoryLimitResponse(
                id=c.id,
                category=c.category,
                limit_amount=quantize_usd(c.limit_amount),
            )
            for c in sorted_limits
        ],
        updated_at=_as_utc(plan.updated_at),
    )


def calculate_user_budget(
    db: Session,
    user_id: str,
    month: str,
) -> tuple[BudgetBreakdown, MonthlyPlan | None, datetime]:
    """Load persisted ledger, plan, and order commitments and run pure ``calculate_budget``.

    Shared by both the dashboard endpoint and worker reservation checks so API
    and worker always compute identical remaining capacity.
    """
    validated_month = validate_month(month)

    tx_rows = db.scalars(
        select(Transaction).where(
            Transaction.user_id == user_id,
            Transaction.budget_month == validated_month,
        )
    ).all()

    plan = get_monthly_plan(db, user_id, validated_month)

    order_rows = db.scalars(
        select(ExecutionOrder).where(
            ExecutionOrder.user_id == user_id,
            ExecutionOrder.budget_month == validated_month,
        )
    ).all()

    budget_txs = [
        BudgetTransaction(
            type="income" if row.type == TransactionType.INCOME.value else "expense",
            amount=quantize_usd(row.amount),
            category=row.category,
            is_reversal=row.reverses_transaction_id is not None,
        )
        for row in tx_rows
    ]

    category_limits: dict[str, Decimal] = {}
    reserve_contribution = ZERO
    if plan is not None:
        reserve_contribution = quantize_usd(plan.reserve_contribution)
        category_limits = {
            lim.category: quantize_usd(lim.limit_amount) for lim in plan.category_limits
        }

    commitments = [
        BudgetOrderCommitment(
            filled_amount=quantize_usd(order.filled_amount),
            reserved_amount=quantize_usd(order.reserved_amount),
        )
        for order in order_rows
    ]

    breakdown = calculate_budget(
        BudgetInputs(
            posted_transactions=budget_txs,
            category_limits=category_limits,
            reserve_contribution=reserve_contribution,
            order_commitments=commitments,
        )
    )

    timestamps: list[datetime] = [_as_utc(row.created_at) for row in tx_rows]
    if plan is not None:
        timestamps.append(_as_utc(plan.updated_at))
    timestamps.extend(_as_utc(order.updated_at) for order in order_rows)
    updated_at = max(timestamps) if timestamps else utc_now()

    return breakdown, plan, updated_at


def get_dashboard_breakdown(
    db: Session,
    user: User,
    month: str,
) -> DashboardResponse:
    """Build the `/v1/dashboard` response for a user and budget month."""
    try:
        validated_month = validate_month(month)
    except ValueError as exc:
        raise ValidationDomainError("INVALID_MONTH", str(exc), field="month") from exc

    breakdown, plan, updated_at = calculate_user_budget(db, user.id, validated_month)
    currency = plan.currency if plan is not None else "USD"

    return DashboardResponse(
        month=validated_month,
        currency=currency,
        posted_income=breakdown.posted_income,
        net_expenses=breakdown.net_expenses,
        remaining_allowances=breakdown.remaining_allowances,
        reserve_contribution=breakdown.reserve_contribution,
        paper_commitments=breakdown.paper_commitments,
        remaining_capacity=breakdown.remaining_capacity,
        categories=[
            CategoryBreakdown(
                category=cat.category,
                limit=cat.limit,
                spent=cat.spent,
                remaining_allowance=cat.remaining_allowance,
                budgeted=cat.budgeted,
            )
            for cat in breakdown.categories
        ],
        updated_at=updated_at,
    )


def get_yearly_overview(
    db: Session,
    user: User,
    year: int,
) -> YearlyOverviewResponse:
    """Build a 12-month cashflow and budget summary for charts and future AI insights.

    Aggregates all months ``YYYY-01``..``YYYY-12`` in 3 queries using the exact
    same pure ``calculate_budget`` function so monthly and yearly totals match 1:1.
    """
    if year < 2000 or year > 2100:
        raise ValidationDomainError(
            "INVALID_YEAR",
            "Year must be between 2000 and 2100.",
            field="year",
        )

    year_prefix = f"{year:04d}-"
    tx_rows = db.scalars(
        select(Transaction).where(
            Transaction.user_id == user.id,
            Transaction.budget_month.like(f"{year_prefix}%"),
        )
    ).all()
    plan_rows = db.scalars(
        select(MonthlyPlan)
        .where(
            MonthlyPlan.user_id == user.id,
            MonthlyPlan.month.like(f"{year_prefix}%"),
        )
        .options(selectinload(MonthlyPlan.category_limits))
    ).all()
    order_rows = db.scalars(
        select(ExecutionOrder).where(
            ExecutionOrder.user_id == user.id,
            ExecutionOrder.budget_month.like(f"{year_prefix}%"),
        )
    ).all()

    tx_by_month: dict[str, list[Transaction]] = {}
    for tx in tx_rows:
        tx_by_month.setdefault(tx.budget_month, []).append(tx)
    plan_by_month: dict[str, MonthlyPlan] = {p.month: p for p in plan_rows}
    orders_by_month: dict[str, list[ExecutionOrder]] = {}
    for order in order_rows:
        orders_by_month.setdefault(order.budget_month, []).append(order)

    total_income = ZERO
    total_expenses = ZERO
    total_reserve = ZERO
    total_paper = ZERO
    total_remaining = ZERO
    cat_limits_total: dict[str, Decimal] = {}
    cat_spent_total: dict[str, Decimal] = {}
    cat_budgeted: dict[str, bool] = {}

    months: list[YearlyMonthSummary] = []
    currency = "USD"
    timestamps: list[datetime] = [_as_utc(r.created_at) for r in tx_rows]
    timestamps.extend(_as_utc(p.updated_at) for p in plan_rows)
    timestamps.extend(_as_utc(o.updated_at) for o in order_rows)

    for m in range(1, 13):
        month_key = f"{year:04d}-{m:02d}"
        m_txs = tx_by_month.get(month_key, [])
        m_plan = plan_by_month.get(month_key)
        m_orders = orders_by_month.get(month_key, [])
        if m_plan is not None:
            currency = m_plan.currency

        budget_txs = [
            BudgetTransaction(
                type="income" if row.type == TransactionType.INCOME.value else "expense",
                amount=quantize_usd(row.amount),
                category=row.category,
                is_reversal=row.reverses_transaction_id is not None,
            )
            for row in m_txs
        ]
        limits = (
            {lim.category: quantize_usd(lim.limit_amount) for lim in m_plan.category_limits}
            if m_plan is not None
            else {}
        )
        reserve = quantize_usd(m_plan.reserve_contribution) if m_plan is not None else ZERO
        commitments = [
            BudgetOrderCommitment(
                filled_amount=quantize_usd(order.filled_amount),
                reserved_amount=quantize_usd(order.reserved_amount),
            )
            for order in m_orders
        ]
        breakdown = calculate_budget(
            BudgetInputs(
                posted_transactions=budget_txs,
                category_limits=limits,
                reserve_contribution=reserve,
                order_commitments=commitments,
            )
        )

        has_activity = bool(m_txs or m_plan is not None or m_orders)
        months.append(
            YearlyMonthSummary(
                month=month_key,
                posted_income=breakdown.posted_income,
                net_expenses=breakdown.net_expenses,
                remaining_allowances=breakdown.remaining_allowances,
                reserve_contribution=breakdown.reserve_contribution,
                paper_commitments=breakdown.paper_commitments,
                remaining_capacity=breakdown.remaining_capacity,
                has_activity=has_activity,
            )
        )

        total_income += breakdown.posted_income
        total_expenses += breakdown.net_expenses
        total_reserve += breakdown.reserve_contribution
        total_paper += breakdown.paper_commitments
        total_remaining += breakdown.remaining_capacity

        for cat in breakdown.categories:
            cat_limits_total[cat.category] = cat_limits_total.get(cat.category, ZERO) + cat.limit
            cat_spent_total[cat.category] = cat_spent_total.get(cat.category, ZERO) + cat.spent
            cat_budgeted[cat.category] = cat_budgeted.get(cat.category, False) or cat.budgeted

    if total_income > ZERO:
        net_saved = max(ZERO, total_income - total_expenses)
        rate = (net_saved / total_income * Decimal("100")).quantize(Decimal("0.1"))
        savings_rate_pct = f"{rate:.1f}"
    else:
        savings_rate_pct = "0.0"

    top_categories = sorted(
        (
            CategoryBreakdown(
                category=name,
                limit=quantize_usd(cat_limits_total.get(name, ZERO)),
                spent=quantize_usd(cat_spent_total.get(name, ZERO)),
                remaining_allowance=quantize_usd(
                    max(
                        ZERO,
                        cat_limits_total.get(name, ZERO) - cat_spent_total.get(name, ZERO),
                    )
                ),
                budgeted=cat_budgeted.get(name, False),
            )
            for name in sorted(set(cat_limits_total) | set(cat_spent_total))
        ),
        key=lambda c: (c.spent, c.limit),
        reverse=True,
    )

    return YearlyOverviewResponse(
        year=year,
        currency=currency,
        total_income=quantize_usd(total_income),
        total_expenses=quantize_usd(total_expenses),
        total_reserve=quantize_usd(total_reserve),
        total_paper_commitments=quantize_usd(total_paper),
        total_remaining_capacity=quantize_usd(total_remaining),
        savings_rate_pct=savings_rate_pct,
        top_categories=top_categories,
        months=months,
        updated_at=max(timestamps) if timestamps else utc_now(),
    )
