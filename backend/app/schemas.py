from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    field_validator,
    model_validator,
)

from app.budget import ZERO, format_usd, normalize_category, quantize_usd
from app.models import OrderStatus, TransactionType
from app.schedule import parse_local_time, validate_month, validate_timezone


def _parse_usd_decimal(value: Any, *, allow_zero: bool, allow_negative: bool = False) -> Decimal:
    if isinstance(value, bool | float):
        raise ValueError("Amount must be provided as a decimal string, integer, or Decimal.")
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Invalid decimal amount.") from exc
    if not dec.is_finite():
        raise ValueError("Amount must be finite.")
    normalized = dec.normalize()
    exponent = normalized.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise ValueError("USD amount must have at most 2 decimal places.")
    quantized = quantize_usd(dec)
    if not allow_negative:
        if allow_zero and quantized < ZERO:
            raise ValueError("Amount must be greater than or equal to 0.00.")
        if not allow_zero and quantized <= ZERO:
            raise ValueError("Amount must be greater than 0.00.")
    return quantized


def _format_qty(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.00000001')):.8f}"


def _format_price(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return f"{value.quantize(Decimal('0.000001')):.6f}"


UsdMoney = Annotated[
    Decimal,
    PlainSerializer(lambda v: format_usd(v), return_type=str, when_used="json"),
]

QtyDecimal = Annotated[
    Decimal,
    PlainSerializer(_format_qty, return_type=str, when_used="json"),
]

PriceDecimal = Annotated[
    Decimal | None,
    PlainSerializer(_format_price, return_type=str | None, when_used="json"),
]


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


# --- Error envelope ---


class ErrorDetail(ApiModel):
    code: str
    message: str
    request_id: str
    field: str | None = None


class ErrorEnvelope(ApiModel):
    error: ErrorDetail


# --- Auth ---


class UserInfo(ApiModel):
    id: str
    email: str
    timezone: str


class LoginRequest(ApiModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@", 1)[-1]:
            raise ValueError("Invalid email address.")
        return cleaned


class TokenPairResponse(ApiModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    expires_at: datetime
    user: UserInfo | None = None


class RefreshRequest(ApiModel):
    refresh_token: str = Field(min_length=16, max_length=512)


class LogoutRequest(ApiModel):
    refresh_token: str = Field(min_length=16, max_length=512)


# --- Transactions ---


class TransactionCreate(ApiModel):
    type: TransactionType
    amount: UsdMoney
    currency: str = Field(default="USD", min_length=3, max_length=3)
    category: str = Field(min_length=1, max_length=80)
    occurred_at: datetime
    account_id: str | None = Field(default=None, max_length=36)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, value: Any) -> Decimal:
        return _parse_usd_decimal(value, allow_zero=False)

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if cleaned != "USD":
            raise ValueError("Only USD currency is supported in this release.")
        return cleaned

    @field_validator("category")
    @classmethod
    def _validate_category(cls, value: str) -> str:
        return normalize_category(value)

    @field_validator("occurred_at")
    @classmethod
    def _validate_occurred_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("occurred_at must include a timezone offset or 'Z'.")
        return value

    @field_validator("note")
    @classmethod
    def _clean_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None


class TransactionResponse(ApiModel):
    id: str
    account_id: str
    type: TransactionType
    amount: UsdMoney
    currency: str
    category: str
    budget_month: str
    occurred_at: datetime
    note: str | None = None
    reason: str | None = None
    reverses_transaction_id: str | None = None
    is_reversed: bool = False
    created_at: datetime


class TransactionListResponse(ApiModel):
    items: list[TransactionResponse]
    next_cursor: str | None = None


class ReversalRequest(ApiModel):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _validate_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Reversal reason must not be blank.")
        return cleaned


class ReversalResponse(ApiModel):
    reversal_id: str
    original_id: str
    transaction: TransactionResponse


# --- Budgets / Monthly Plans ---


class CategoryLimitInput(ApiModel):
    category: str = Field(min_length=1, max_length=80)
    limit_amount: UsdMoney

    @field_validator("category")
    @classmethod
    def _validate_category(cls, value: str) -> str:
        return normalize_category(value)

    @field_validator("limit_amount", mode="before")
    @classmethod
    def _validate_limit(cls, value: Any) -> Decimal:
        return _parse_usd_decimal(value, allow_zero=True)


class CategoryLimitResponse(ApiModel):
    id: str
    category: str
    limit_amount: UsdMoney


class MonthlyPlanPut(ApiModel):
    currency: str = Field(default="USD", min_length=3, max_length=3)
    reserve_contribution: UsdMoney = Field(default=ZERO)
    category_limits: list[CategoryLimitInput] = Field(default_factory=list)

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if cleaned != "USD":
            raise ValueError("Only USD currency is supported in this release.")
        return cleaned

    @field_validator("reserve_contribution", mode="before")
    @classmethod
    def _validate_reserve(cls, value: Any) -> Decimal:
        return _parse_usd_decimal(value, allow_zero=True)

    @model_validator(mode="after")
    def _validate_unique_categories(self) -> MonthlyPlanPut:
        seen: set[str] = set()
        for item in self.category_limits:
            if item.category in seen:
                raise ValueError(f"Duplicate category limit for '{item.category}'.")
            seen.add(item.category)
        return self


class MonthlyPlanResponse(ApiModel):
    id: str
    month: str
    currency: str
    reserve_contribution: UsdMoney
    category_limits: list[CategoryLimitResponse]
    updated_at: datetime

    @field_validator("month")
    @classmethod
    def _check_month(cls, value: str) -> str:
        return validate_month(value)


# --- Dashboard ---


class CategoryBreakdown(ApiModel):
    category: str
    limit: UsdMoney
    spent: UsdMoney
    remaining_allowance: UsdMoney
    budgeted: bool


class DashboardResponse(ApiModel):
    month: str
    currency: str
    posted_income: UsdMoney
    net_expenses: UsdMoney
    remaining_allowances: UsdMoney
    reserve_contribution: UsdMoney
    paper_commitments: UsdMoney
    remaining_capacity: UsdMoney
    categories: list[CategoryBreakdown]
    updated_at: datetime


class YearlyMonthSummary(ApiModel):
    month: str
    posted_income: UsdMoney
    net_expenses: UsdMoney
    remaining_allowances: UsdMoney
    reserve_contribution: UsdMoney
    paper_commitments: UsdMoney
    remaining_capacity: UsdMoney
    has_activity: bool


class YearlyOverviewResponse(ApiModel):
    year: int
    currency: str
    total_income: UsdMoney
    total_expenses: UsdMoney
    total_reserve: UsdMoney
    total_paper_commitments: UsdMoney
    total_remaining_capacity: UsdMoney
    savings_rate_pct: str
    top_categories: list[CategoryBreakdown]
    months: list[YearlyMonthSummary]
    updated_at: datetime


# --- Investment Rules ---


class DcaRulePut(ApiModel):
    enabled: bool
    amount: UsdMoney
    cap: UsdMoney
    symbol: str = Field(default="SPY", min_length=1, max_length=16)
    weekday: int = Field(ge=0, le=6)
    local_time: str = Field(min_length=5, max_length=5)
    timezone: str = Field(min_length=1, max_length=64)

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, value: Any) -> Decimal:
        return _parse_usd_decimal(value, allow_zero=False)

    @field_validator("cap", mode="before")
    @classmethod
    def _validate_cap(cls, value: Any) -> Decimal:
        return _parse_usd_decimal(value, allow_zero=True)

    @field_validator("symbol")
    @classmethod
    def _validate_symbol(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned or not cleaned.replace(".", "").isalnum():
            raise ValueError("Invalid symbol.")
        return cleaned

    @field_validator("local_time")
    @classmethod
    def _validate_local_time(cls, value: str) -> str:
        parsed = parse_local_time(value)
        return parsed.strftime("%H:%M")

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        validate_timezone(value)
        return value.strip()


class DcaRuleResponse(ApiModel):
    id: str
    enabled: bool
    amount: UsdMoney
    cap: UsdMoney
    symbol: str
    weekday: int
    local_time: str
    timezone: str
    next_due_at: datetime | None
    updated_at: datetime


# --- Orders & Order Events ---


class OrderEventResponse(ApiModel):
    id: str
    from_status: OrderStatus | None = None
    to_status: OrderStatus
    reason_code: str | None = None
    reason_message: str | None = None
    correlation_id: str | None = None
    created_at: datetime


class OrderSummaryResponse(ApiModel):
    id: str
    occurrence_key: str
    client_order_id: str
    budget_month: str
    scheduled_for: datetime
    symbol: str
    currency: str
    requested_amount: UsdMoney
    reserved_amount: UsdMoney
    filled_amount: UsdMoney
    filled_qty: QtyDecimal
    avg_fill_price: PriceDecimal = None
    status: OrderStatus
    raw_broker_status: str | None = None
    broker_order_id: str | None = None
    reason_code: str | None = None
    reason_message: str | None = None
    attempt_count: int
    created_at: datetime
    updated_at: datetime


class OrderDetailResponse(OrderSummaryResponse):
    events: list[OrderEventResponse]


class OrderListResponse(ApiModel):
    items: list[OrderSummaryResponse]
    next_cursor: str | None = None
