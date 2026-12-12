from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.budget import quantize_usd
from app.db import get_db
from app.ledger import (
    ResourceNotFoundError,
    ValidationDomainError,
    create_transaction,
    get_dashboard_breakdown,
    get_monthly_plan,
    get_yearly_overview,
    list_transactions,
    reverse_transaction,
    upsert_monthly_plan,
)
from app.models import User
from app.schedule import validate_month
from app.schemas import (
    CategoryLimitResponse,
    DashboardResponse,
    MonthlyPlanPut,
    MonthlyPlanResponse,
    ReversalRequest,
    ReversalResponse,
    TransactionCreate,
    TransactionListResponse,
    TransactionResponse,
    YearlyOverviewResponse,
)

router = APIRouter(tags=["cashflow"])


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _require_idempotency_key(idempotency_key: str | None) -> str:
    if idempotency_key is None or not idempotency_key.strip():
        raise ValidationDomainError(
            "INVALID_IDEMPOTENCY_KEY",
            "Idempotency-Key header is required.",
            field="Idempotency-Key",
        )
    return idempotency_key.strip()


@router.post(
    "/transactions",
    response_model=TransactionResponse,
    status_code=status.HTTP_201_CREATED,
)
def post_transaction(
    payload: TransactionCreate,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TransactionResponse:
    """Create a manual income or expense ledger entry idempotently."""
    key = _require_idempotency_key(idempotency_key)
    tx_response, status_code = create_transaction(db, current_user, payload, key)
    response.status_code = status_code
    return tx_response


@router.get(
    "/transactions",
    response_model=TransactionListResponse,
    status_code=status.HTTP_200_OK,
)
def get_transactions(
    month: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TransactionListResponse:
    """List authenticated user's ledger entries with optional month filter and keyset pagination."""
    return list_transactions(db, current_user, month=month, cursor=cursor, limit=limit)


@router.post(
    "/transactions/{transaction_id}/reverse",
    response_model=ReversalResponse,
    status_code=status.HTTP_201_CREATED,
)
def post_reverse_transaction(
    transaction_id: str,
    payload: ReversalRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReversalResponse:
    """Append a single full reversal entry linked to an original transaction."""
    key = _require_idempotency_key(idempotency_key)
    reversal_response, status_code = reverse_transaction(
        db, current_user, transaction_id, payload, key
    )
    response.status_code = status_code
    return reversal_response


@router.get(
    "/budgets/{month}",
    response_model=MonthlyPlanResponse,
    status_code=status.HTTP_200_OK,
)
def get_budget_plan(
    month: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MonthlyPlanResponse:
    """Fetch the authenticated user's monthly spending plan."""
    try:
        validated_month = validate_month(month)
    except ValueError as exc:
        raise ValidationDomainError("INVALID_MONTH", str(exc), field="month") from exc

    plan = get_monthly_plan(db, current_user.id, validated_month)
    if plan is None:
        raise ResourceNotFoundError(f"Monthly budget plan for {validated_month} was not found.")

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


@router.put(
    "/budgets/{month}",
    response_model=MonthlyPlanResponse,
    status_code=status.HTTP_200_OK,
)
def put_budget_plan(
    month: str,
    payload: MonthlyPlanPut,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MonthlyPlanResponse:
    """Create or replace the authenticated user's monthly spending plan."""
    return upsert_monthly_plan(db, current_user, month, payload)


@router.get(
    "/dashboard",
    response_model=DashboardResponse,
    status_code=status.HTTP_200_OK,
)
def get_dashboard(
    month: str = Query(..., description="Budget month in YYYY-MM format"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DashboardResponse:
    """Return the traceable monthly budget breakdown and remaining paper capacity."""
    return get_dashboard_breakdown(db, current_user, month)


@router.get(
    "/dashboard/yearly",
    response_model=YearlyOverviewResponse,
    status_code=status.HTTP_200_OK,
)
def get_dashboard_yearly(
    year: int = Query(..., description="Calendar year (e.g. 2026)"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> YearlyOverviewResponse:
    """Return a 12-month cashflow, budget, and category overview for charts and AI insights."""
    return get_yearly_overview(db, current_user, year)
