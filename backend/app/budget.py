"""Pure budget calculation engine.

This module intentionally has ZERO dependencies on FastAPI, SQLAlchemy, Pydantic,
Celery, or brokers so the core money math and invariants can be verified in isolation.

Rounding policy:
    All USD cash values are quantized to 2 decimal places (cents) using
    ``decimal.ROUND_HALF_UP`` via :func:`quantize_usd`.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def quantize_usd(value: Decimal | int | str) -> Decimal:
    """Convert a cash value to a 2-decimal USD Decimal using ROUND_HALF_UP.

    Binary ``float`` and ``bool`` inputs are rejected to prevent floating-point
    representation errors in monetary calculations.
    """
    if isinstance(value, bool | float):
        raise ValueError(
            f"USD amounts must be Decimal, int, or decimal str; got {type(value).__name__}."
        )
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid USD decimal value: {value!r}") from exc
    if not dec.is_finite():
        raise ValueError(f"USD amount must be finite; got {value!r}")
    quantized = dec.quantize(CENT, rounding=ROUND_HALF_UP)
    if quantized == ZERO:
        return ZERO
    return quantized


def format_usd(value: Decimal | int | str) -> str:
    """Format a USD amount as a canonical 2-decimal string such as ``'400.00'``."""
    return f"{quantize_usd(value):.2f}"


def normalize_category(category: str) -> str:
    """Normalize a category identifier to trimmed lowercase."""
    normalized = category.strip().lower()
    if not normalized:
        raise ValueError("Category name must not be blank.")
    return normalized


@dataclass(frozen=True, slots=True)
class BudgetTransaction:
    """Minimal ledger entry input for budget calculations.

    Original entries carry positive ``amount``. Reversal entries carry negative
    ``amount`` with the same ``type`` and ``category`` as the original entry so
    net income and net category expenses reconcile automatically.
    """

    type: Literal["income", "expense"]
    amount: Decimal
    category: str
    is_reversal: bool = False


@dataclass(frozen=True, slots=True)
class BudgetOrderCommitment:
    """Paper-trading order commitment input for a single execution order."""

    filled_amount: Decimal = ZERO
    reserved_amount: Decimal = ZERO

    @property
    def total_commitment(self) -> Decimal:
        return quantize_usd(quantize_usd(self.filled_amount) + quantize_usd(self.reserved_amount))


@dataclass(frozen=True, slots=True)
class BudgetInputs:
    """Complete pure inputs required to compute a user's monthly budget breakdown."""

    posted_transactions: Sequence[BudgetTransaction] = ()
    category_limits: Mapping[str, Decimal] = ()  # type: ignore[assignment]
    reserve_contribution: Decimal = ZERO
    order_commitments: Sequence[BudgetOrderCommitment] = ()


@dataclass(frozen=True, slots=True)
class CategoryAllowanceBreakdown:
    """Per-category spending and remaining allowance breakdown."""

    category: str
    limit: Decimal
    spent: Decimal
    remaining_allowance: Decimal
    budgeted: bool


@dataclass(frozen=True, slots=True)
class BudgetBreakdown:
    """Traceable monthly budget breakdown matching the Plan Blueprint invariant."""

    posted_income: Decimal
    net_expenses: Decimal
    remaining_allowances: Decimal
    reserve_contribution: Decimal
    filled_spending: Decimal
    outstanding_reservations: Decimal
    paper_commitments: Decimal
    remaining_capacity: Decimal
    categories: tuple[CategoryAllowanceBreakdown, ...]


def calculate_remaining_allowance(limit: Decimal, net_category_spending: Decimal) -> Decimal:
    """Compute ``max(0, category_limit - net_category_spending)``."""
    q_limit = quantize_usd(limit)
    if q_limit < ZERO:
        raise ValueError("Category limit must be non-negative.")
    q_spent = quantize_usd(net_category_spending)
    diff = quantize_usd(q_limit - q_spent)
    return diff if diff > ZERO else ZERO


def calculate_paper_commitments(
    commitments: Sequence[BudgetOrderCommitment],
) -> tuple[Decimal, Decimal, Decimal]:
    """Return ``(filled_spending, outstanding_reservations, paper_commitments)``."""
    filled_total = ZERO
    reserved_total = ZERO
    for item in commitments:
        filled = quantize_usd(item.filled_amount)
        reserved = quantize_usd(item.reserved_amount)
        if filled < ZERO:
            raise ValueError("Order filled_amount must be non-negative.")
        if reserved < ZERO:
            raise ValueError("Order reserved_amount must be non-negative.")
        filled_total += filled
        reserved_total += reserved

    filled_q = quantize_usd(filled_total)
    reserved_q = quantize_usd(reserved_total)
    return filled_q, reserved_q, quantize_usd(filled_q + reserved_q)


def apply_fill_update(
    reserved_amount: Decimal,
    prev_filled_amount: Decimal,
    new_cumulative_filled: Decimal,
) -> tuple[Decimal, Decimal]:
    """Apply a cumulative broker fill update idempotently.

    Repeated or out-of-order cumulative fill updates never double-charge the
    budget because only the positive delta above ``prev_filled_amount`` is
    transferred from ``reserved_amount`` to ``filled_amount``.

    Returns:
        ``(updated_filled_amount, updated_reserved_amount)``
    """
    q_reserved = quantize_usd(reserved_amount)
    q_prev_filled = quantize_usd(prev_filled_amount)
    q_new_filled = quantize_usd(new_cumulative_filled)
    if q_reserved < ZERO or q_prev_filled < ZERO or q_new_filled < ZERO:
        raise ValueError("Fill and reservation amounts must be non-negative.")

    delta = quantize_usd(q_new_filled - q_prev_filled)
    if delta <= ZERO:
        return q_prev_filled, q_reserved

    updated_filled = quantize_usd(q_prev_filled + delta)
    remaining_reserved = quantize_usd(q_reserved - delta)
    updated_reserved = remaining_reserved if remaining_reserved > ZERO else ZERO
    return updated_filled, updated_reserved


def release_unused_reservation(filled_amount: Decimal) -> tuple[Decimal, Decimal]:
    """Release any remaining reservation on a terminal order while preserving confirmed fills."""
    q_filled = quantize_usd(filled_amount)
    if q_filled < ZERO:
        raise ValueError("Filled amount must be non-negative.")
    return q_filled, ZERO


def calculate_budget(inputs: BudgetInputs) -> BudgetBreakdown:
    """Compute the monthly budget breakdown and remaining investing capacity.

    Invariant:
        ``remaining_allowance(cat) = max(0, limit - net_cat_spending)``
        ``paper_commitments = filled_spending + outstanding_reservations``
        ``remaining_capacity = max(0, posted_income - net_expenses
                                      - remaining_allowances
                                      - reserve_contribution
                                      - paper_commitments)``
    """
    reserve = quantize_usd(inputs.reserve_contribution)
    if reserve < ZERO:
        raise ValueError("Reserve contribution must be non-negative.")

    normalized_limits: dict[str, Decimal] = {}
    if inputs.category_limits:
        for raw_cat, raw_limit in inputs.category_limits.items():
            cat = normalize_category(raw_cat)
            limit = quantize_usd(raw_limit)
            if limit < ZERO:
                raise ValueError(f"Category limit for '{cat}' must be non-negative.")
            if cat in normalized_limits:
                raise ValueError(f"Duplicate category limit for '{cat}'.")
            normalized_limits[cat] = limit

    posted_income = ZERO
    net_expenses = ZERO
    expense_by_category: dict[str, Decimal] = defaultdict(lambda: ZERO)

    for tx in inputs.posted_transactions:
        amt = quantize_usd(tx.amount)
        if tx.type == "income":
            posted_income += amt
        elif tx.type == "expense":
            cat = normalize_category(tx.category)
            net_expenses += amt
            expense_by_category[cat] += amt
        else:
            raise ValueError(f"Unsupported transaction type: {tx.type!r}")

    posted_income = quantize_usd(posted_income)
    net_expenses = quantize_usd(net_expenses)

    all_categories = sorted(set(normalized_limits.keys()) | set(expense_by_category.keys()))
    category_rows: list[CategoryAllowanceBreakdown] = []
    remaining_allowances_total = ZERO

    for cat in all_categories:
        spent = quantize_usd(expense_by_category.get(cat, ZERO))
        if cat in normalized_limits:
            limit = normalized_limits[cat]
            rem_allowance = calculate_remaining_allowance(limit, spent)
            remaining_allowances_total += rem_allowance
            category_rows.append(
                CategoryAllowanceBreakdown(
                    category=cat,
                    limit=limit,
                    spent=spent,
                    remaining_allowance=rem_allowance,
                    budgeted=True,
                )
            )
        else:
            category_rows.append(
                CategoryAllowanceBreakdown(
                    category=cat,
                    limit=ZERO,
                    spent=spent,
                    remaining_allowance=ZERO,
                    budgeted=False,
                )
            )

    remaining_allowances = quantize_usd(remaining_allowances_total)
    filled_spending, outstanding_reservations, paper_commitments = calculate_paper_commitments(
        inputs.order_commitments
    )

    raw_capacity = quantize_usd(
        posted_income
        - net_expenses
        - remaining_allowances
        - reserve
        - paper_commitments
    )
    remaining_capacity = raw_capacity if raw_capacity > ZERO else ZERO

    return BudgetBreakdown(
        posted_income=posted_income,
        net_expenses=net_expenses,
        remaining_allowances=remaining_allowances,
        reserve_contribution=reserve,
        filled_spending=filled_spending,
        outstanding_reservations=outstanding_reservations,
        paper_commitments=paper_commitments,
        remaining_capacity=remaining_capacity,
        categories=tuple(category_rows),
    )
