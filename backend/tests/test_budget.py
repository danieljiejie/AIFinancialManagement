from __future__ import annotations

import ast
from decimal import Decimal
from pathlib import Path

import pytest

from app.budget import (
    ZERO,
    BudgetInputs,
    BudgetOrderCommitment,
    BudgetTransaction,
    apply_fill_update,
    calculate_budget,
    calculate_paper_commitments,
    calculate_remaining_allowance,
    format_usd,
    normalize_category,
    quantize_usd,
    release_unused_reservation,
)


def _seed_400_inputs() -> BudgetInputs:
    """Build the Plan Blueprint Section 5 $400 remaining capacity baseline.

    posted_income        = 3000.00
    net_expenses         = 1500.00 (rent 1100 + groceries 400)
    remaining_allowances =  800.00 (groceries 500-400=100, utilities 300-0=300, transport 400-0=400)
    reserve_contribution =  200.00
    paper_commitments    =  100.00 (two prior $50 filled orders)
    remaining_capacity   =  400.00
    """
    return BudgetInputs(
        posted_transactions=[
            BudgetTransaction(type="income", amount=Decimal("3000.00"), category="salary"),
            BudgetTransaction(type="expense", amount=Decimal("1100.00"), category="rent"),
            BudgetTransaction(type="expense", amount=Decimal("400.00"), category="groceries"),
        ],
        category_limits={
            "rent": Decimal("1100.00"),
            "groceries": Decimal("500.00"),
            "utilities": Decimal("300.00"),
            "transport": Decimal("400.00"),
        },
        reserve_contribution=Decimal("200.00"),
        order_commitments=[
            BudgetOrderCommitment(filled_amount=Decimal("50.00"), reserved_amount=ZERO),
            BudgetOrderCommitment(filled_amount=Decimal("50.00"), reserved_amount=ZERO),
        ],
    )


def test_budget_module_has_zero_framework_imports() -> None:
    budget_path = Path(__file__).resolve().parents[1] / "app" / "budget.py"
    tree = ast.parse(budget_path.read_text(encoding="utf-8"))
    forbidden_roots = {
        "fastapi",
        "sqlalchemy",
        "celery",
        "pydantic",
        "pydantic_settings",
        "redis",
        "httpx",
        "alembic",
        "app",
    }
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module.split(".")[0])

    assert imported_roots.isdisjoint(forbidden_roots), (
        f"budget.py must remain pure stdlib; found forbidden imports: "
        f"{imported_roots & forbidden_roots}"
    )


def test_blueprint_400_example() -> None:
    breakdown = calculate_budget(_seed_400_inputs())

    assert breakdown.posted_income == Decimal("3000.00")
    assert breakdown.net_expenses == Decimal("1500.00")
    assert breakdown.remaining_allowances == Decimal("800.00")
    assert breakdown.reserve_contribution == Decimal("200.00")
    assert breakdown.filled_spending == Decimal("100.00")
    assert breakdown.outstanding_reservations == Decimal("0.00")
    assert breakdown.paper_commitments == Decimal("100.00")
    assert breakdown.remaining_capacity == Decimal("400.00")

    by_cat = {c.category: c for c in breakdown.categories}
    assert by_cat["groceries"].limit == Decimal("500.00")
    assert by_cat["groceries"].spent == Decimal("400.00")
    assert by_cat["groceries"].remaining_allowance == Decimal("100.00")
    assert by_cat["groceries"].budgeted is True


def test_budgeted_expense_within_allowance_keeps_capacity_unchanged() -> None:
    base = _seed_400_inputs()
    updated = BudgetInputs(
        posted_transactions=[
            *base.posted_transactions,
            BudgetTransaction(type="expense", amount=Decimal("10.00"), category="Groceries"),
        ],
        category_limits=base.category_limits,
        reserve_contribution=base.reserve_contribution,
        order_commitments=base.order_commitments,
    )

    breakdown = calculate_budget(updated)
    by_cat = {c.category: c for c in breakdown.categories}

    assert breakdown.net_expenses == Decimal("1510.00")
    assert by_cat["groceries"].spent == Decimal("410.00")
    assert by_cat["groceries"].remaining_allowance == Decimal("90.00")
    assert breakdown.remaining_allowances == Decimal("790.00")
    assert breakdown.remaining_capacity == Decimal("400.00")


def test_unbudgeted_expense_reduces_capacity_dollar_for_dollar() -> None:
    base = _seed_400_inputs()
    updated = BudgetInputs(
        posted_transactions=[
            *base.posted_transactions,
            BudgetTransaction(type="expense", amount=Decimal("10.00"), category="entertainment"),
        ],
        category_limits=base.category_limits,
        reserve_contribution=base.reserve_contribution,
        order_commitments=base.order_commitments,
    )

    breakdown = calculate_budget(updated)
    by_cat = {c.category: c for c in breakdown.categories}

    assert breakdown.net_expenses == Decimal("1510.00")
    assert breakdown.remaining_allowances == Decimal("800.00")
    assert breakdown.remaining_capacity == Decimal("390.00")
    assert by_cat["entertainment"].budgeted is False
    assert by_cat["entertainment"].limit == Decimal("0.00")
    assert by_cat["entertainment"].spent == Decimal("10.00")
    assert by_cat["entertainment"].remaining_allowance == Decimal("0.00")


def test_overspending_budgeted_category_only_reduces_capacity_by_excess() -> None:
    base = _seed_400_inputs()
    # Groceries has $100 allowance left; spending $125 absorbs $100 and reduces capacity by $25.
    updated = BudgetInputs(
        posted_transactions=[
            *base.posted_transactions,
            BudgetTransaction(type="expense", amount=Decimal("125.00"), category="groceries"),
        ],
        category_limits=base.category_limits,
        reserve_contribution=base.reserve_contribution,
        order_commitments=base.order_commitments,
    )

    breakdown = calculate_budget(updated)
    by_cat = {c.category: c for c in breakdown.categories}

    assert breakdown.net_expenses == Decimal("1625.00")
    assert by_cat["groceries"].spent == Decimal("525.00")
    assert by_cat["groceries"].remaining_allowance == Decimal("0.00")
    assert breakdown.remaining_allowances == Decimal("700.00")
    assert breakdown.remaining_capacity == Decimal("375.00")


def test_reversals_restore_totals_for_budgeted_unbudgeted_and_income() -> None:
    base = _seed_400_inputs()
    with_expenses_and_reversals = BudgetInputs(
        posted_transactions=[
            *base.posted_transactions,
            BudgetTransaction(type="expense", amount=Decimal("10.00"), category="groceries"),
            BudgetTransaction(
                type="expense", amount=Decimal("-10.00"), category="groceries", is_reversal=True
            ),
            BudgetTransaction(type="expense", amount=Decimal("25.00"), category="dining"),
            BudgetTransaction(
                type="expense", amount=Decimal("-25.00"), category="dining", is_reversal=True
            ),
            BudgetTransaction(type="income", amount=Decimal("150.00"), category="bonus"),
            BudgetTransaction(
                type="income", amount=Decimal("-150.00"), category="bonus", is_reversal=True
            ),
        ],
        category_limits=base.category_limits,
        reserve_contribution=base.reserve_contribution,
        order_commitments=base.order_commitments,
    )

    breakdown = calculate_budget(with_expenses_and_reversals)
    assert breakdown.posted_income == Decimal("3000.00")
    assert breakdown.net_expenses == Decimal("1500.00")
    assert breakdown.remaining_allowances == Decimal("800.00")
    assert breakdown.remaining_capacity == Decimal("400.00")


def test_partial_fill_idempotency_and_cancellation_commitment_math() -> None:
    # Start from $400 capacity and reserve a $50 scheduled purchase.
    base = _seed_400_inputs()
    filled, reserved = Decimal("0.00"), Decimal("50.00")

    queued = calculate_budget(
        BudgetInputs(
            posted_transactions=base.posted_transactions,
            category_limits=base.category_limits,
            reserve_contribution=base.reserve_contribution,
            order_commitments=[
                *base.order_commitments,
                BudgetOrderCommitment(filled_amount=filled, reserved_amount=reserved),
            ],
        )
    )
    assert queued.remaining_capacity == Decimal("350.00")
    assert queued.outstanding_reservations == Decimal("50.00")

    # Apply a $20 partial fill twice and an out-of-order $15 update: never double charges.
    filled, reserved = apply_fill_update(reserved, filled, Decimal("20.00"))
    assert (filled, reserved) == (Decimal("20.00"), Decimal("30.00"))

    filled, reserved = apply_fill_update(reserved, filled, Decimal("20.00"))
    assert (filled, reserved) == (Decimal("20.00"), Decimal("30.00"))

    filled, reserved = apply_fill_update(reserved, filled, Decimal("15.00"))
    assert (filled, reserved) == (Decimal("20.00"), Decimal("30.00"))

    # Cancel remaining $30 reservation: $20 stays spent, $0 reserved, $380 remaining from $400.
    filled, reserved = release_unused_reservation(filled)
    assert (filled, reserved) == (Decimal("20.00"), Decimal("0.00"))

    canceled = calculate_budget(
        BudgetInputs(
            posted_transactions=base.posted_transactions,
            category_limits=base.category_limits,
            reserve_contribution=base.reserve_contribution,
            order_commitments=[
                *base.order_commitments,
                BudgetOrderCommitment(filled_amount=filled, reserved_amount=reserved),
            ],
        )
    )
    assert canceled.filled_spending == Decimal("120.00")
    assert canceled.outstanding_reservations == Decimal("0.00")
    assert canceled.paper_commitments == Decimal("120.00")
    assert canceled.remaining_capacity == Decimal("380.00")


def test_remaining_capacity_floors_at_zero() -> None:
    breakdown = calculate_budget(
        BudgetInputs(
            posted_transactions=[
                BudgetTransaction(type="income", amount=Decimal("100.00"), category="salary"),
                BudgetTransaction(type="expense", amount=Decimal("250.00"), category="emergency"),
            ],
            category_limits={"groceries": Decimal("100.00")},
            reserve_contribution=Decimal("50.00"),
            order_commitments=[BudgetOrderCommitment(reserved_amount=Decimal("50.00"))],
        )
    )
    assert breakdown.remaining_capacity == Decimal("0.00")


def test_quantize_usd_round_half_up_and_validation() -> None:
    assert quantize_usd(Decimal("10.005")) == Decimal("10.01")
    assert quantize_usd(Decimal("10.004")) == Decimal("10.00")
    assert quantize_usd(Decimal("10.015")) == Decimal("10.02")
    assert quantize_usd(Decimal("10.025")) == Decimal("10.03")
    assert quantize_usd("0.005") == Decimal("0.01")
    assert quantize_usd(Decimal("-0.001")) == Decimal("0.00")
    assert format_usd(Decimal("-0.001")) == "0.00"
    assert format_usd(Decimal("400")) == "400.00"
    assert format_usd(Decimal("-12.5")) == "-12.50"

    for invalid in (12.34, True, False, "NaN", "Infinity", "abc"):
        with pytest.raises(ValueError):
            quantize_usd(invalid)  # type: ignore[arg-type]


def test_validation_guards() -> None:
    with pytest.raises(ValueError):
        normalize_category("   ")
    with pytest.raises(ValueError):
        calculate_remaining_allowance(Decimal("-1.00"), ZERO)
    with pytest.raises(ValueError):
        calculate_paper_commitments([BudgetOrderCommitment(filled_amount=Decimal("-1.00"))])
    with pytest.raises(ValueError):
        calculate_paper_commitments([BudgetOrderCommitment(reserved_amount=Decimal("-1.00"))])
    with pytest.raises(ValueError):
        calculate_budget(BudgetInputs(reserve_contribution=Decimal("-10.00")))
    with pytest.raises(ValueError):
        calculate_budget(
            BudgetInputs(category_limits={"Groceries": Decimal("100"), "groceries": Decimal("200")})
        )
