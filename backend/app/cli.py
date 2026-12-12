from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.auth import hash_password, normalize_email
from app.brokers.base import get_broker_adapter
from app.brokers.fake import FakeBrokerAdapter, FakeBrokerConfig
from app.budget import ZERO, format_usd
from app.db import get_session_factory
from app.execution import (
    claim_and_submit_order,
    create_or_get_intent,
    reconcile_unfinished_orders,
    run_due_rules,
)
from app.ledger import calculate_user_budget, get_or_create_default_account
from app.models import (
    CategoryLimit,
    ExecutionOrder,
    FakeBrokerOrder,
    InvestmentRule,
    MonthlyPlan,
    OrderEvent,
    OrderStatus,
    Transaction,
    TransactionType,
    User,
    utc_now,
)
from app.schedule import (
    ScheduledOccurrence,
    ensure_utc,
    make_client_order_id,
    make_occurrence_key,
    validate_month,
)
from app.settings import get_settings

DEMO_EMAIL = "demo@cashflow.local"
DEMO_PASSWORD = "demo1234"
DEMO_TIMEZONE = "Asia/Singapore"
DEMO_MONTH = "2026-12"

OTHER_EMAIL = "other@cashflow.local"
OTHER_PASSWORD = "other1234"
OTHER_TIMEZONE = "UTC"

SEED_PRIOR_LOCAL_DATE = date(2026, 12, 2)
DEMO_TIMEOUT_LOCAL_DATE = date(2026, 12, 16)


def _parse_iso_now(raw: str | None) -> datetime:
    if not raw:
        return utc_now()
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    return ensure_utc(datetime.fromisoformat(cleaned))


def _get_or_create_user(
    db: Session,
    *,
    email: str,
    password: str,
    tz_name: str,
) -> User:
    normalized = normalize_email(email)
    user = db.scalar(select(User).where(User.email == normalized))
    if user is not None:
        return user
    now = utc_now()
    user = User(
        email=normalized,
        password_hash=hash_password(password),
        timezone=tz_name,
        created_at=now,
        updated_at=now,
    )
    db.add(user)
    db.flush()
    return user


def seed_demo_data(
    session_factory: sessionmaker[Session] | None = None,
    *,
    month: str = DEMO_MONTH,
) -> dict[str, Any]:
    """Idempotently seed the Blueprint `$400.00` demo dataset and secondary user."""
    validated_month = validate_month(month)
    year_num, month_num = (int(part) for part in validated_month.split("-"))
    factory = session_factory or get_session_factory()
    settings = get_settings()

    with factory() as db:
        demo_user = _get_or_create_user(
            db,
            email=DEMO_EMAIL,
            password=DEMO_PASSWORD,
            tz_name=DEMO_TIMEZONE,
        )
        other_user = _get_or_create_user(
            db,
            email=OTHER_EMAIL,
            password=OTHER_PASSWORD,
            tz_name=OTHER_TIMEZONE,
        )

        demo_account = get_or_create_default_account(db, demo_user.id, currency="USD")
        get_or_create_default_account(db, other_user.id, currency="USD")

        # Seed MonthlyPlan for 2026-12: $200 reserve + category limits leaving $800 remaining.
        plan = db.scalar(
            select(MonthlyPlan).where(
                MonthlyPlan.user_id == demo_user.id,
                MonthlyPlan.month == validated_month,
            )
        )
        if plan is None:
            now = utc_now()
            plan = MonthlyPlan(
                user_id=demo_user.id,
                month=validated_month,
                currency="USD",
                reserve_contribution=Decimal("200.00"),
                created_at=now,
                updated_at=now,
            )
            db.add(plan)
            db.flush()

            seeded_limits = [
                ("rent", Decimal("1100.00")),
                ("groceries", Decimal("500.00")),
                ("utilities", Decimal("300.00")),
                ("transport", Decimal("400.00")),
            ]
            for cat, limit_amt in seeded_limits:
                db.add(
                    CategoryLimit(
                        monthly_plan_id=plan.id,
                        category=cat,
                        limit_amount=limit_amt,
                        created_at=now,
                        updated_at=now,
                    )
                )

        # Seed ledger entries only if this user has no transactions in the seeded month yet.
        existing_tx = db.scalar(
            select(Transaction.id).where(
                Transaction.user_id == demo_user.id,
                Transaction.budget_month == validated_month,
            )
        )
        if existing_tx is None:
            seeded_txs = [
                (
                    TransactionType.INCOME.value,
                    Decimal("3000.00"),
                    "salary",
                    datetime(year_num, month_num, 1, 1, 0, 0, tzinfo=UTC),
                    "Seeded monthly salary",
                ),
                (
                    TransactionType.EXPENSE.value,
                    Decimal("1100.00"),
                    "rent",
                    datetime(year_num, month_num, 2, 2, 0, 0, tzinfo=UTC),
                    "Seeded monthly rent",
                ),
                (
                    TransactionType.EXPENSE.value,
                    Decimal("400.00"),
                    "groceries",
                    datetime(year_num, month_num, 4, 4, 0, 0, tzinfo=UTC),
                    "Seeded weekly groceries",
                ),
            ]
            for tx_type, amount, category, occurred_at, note in seeded_txs:
                db.add(
                    Transaction(
                        user_id=demo_user.id,
                        account_id=demo_account.id,
                        type=tx_type,
                        amount=amount,
                        currency="USD",
                        category=category,
                        budget_month=validated_month,
                        occurred_at=occurred_at,
                        note=note,
                        created_at=occurred_at,
                    )
                )

        # Seed enabled weekly $50.00 SPY DCA rule (Wednesday 09:30 Asia/Singapore).
        rule = db.scalar(select(InvestmentRule).where(InvestmentRule.user_id == demo_user.id))
        if rule is None:
            now = utc_now()
            rule = InvestmentRule(
                user_id=demo_user.id,
                enabled=True,
                amount=Decimal("50.00"),
                cap=Decimal("300.00"),
                symbol=settings.allowed_symbol.upper(),
                weekday=2,  # Wednesday (matches 2026-12-09)
                local_time="09:30",
                timezone=DEMO_TIMEZONE,
                created_at=now,
                updated_at=now,
            )
            db.add(rule)
            db.flush()

        # Seed $100.00 prior filled order so paper_commitments == $100.00 and capacity == $400.00.
        prior_date = date(year_num, month_num, 2)
        prior_occ_key = make_occurrence_key(rule.id, prior_date)
        prior_client_id = make_client_order_id(prior_occ_key)
        existing_prior = db.scalar(
            select(ExecutionOrder).where(ExecutionOrder.occurrence_key == prior_occ_key)
        )
        if existing_prior is None:
            prior_ts = datetime(year_num, month_num, 2, 1, 30, 0, tzinfo=UTC)
            prior_broker_id = f"fake-seed-{validated_month.replace('-', '')}"
            prior_order = ExecutionOrder(
                user_id=demo_user.id,
                rule_id=rule.id,
                occurrence_key=prior_occ_key,
                client_order_id=prior_client_id,
                budget_month=validated_month,
                scheduled_for=prior_ts,
                symbol=rule.symbol,
                currency="USD",
                rule_amount_snapshot=Decimal("100.00"),
                rule_cap_snapshot=rule.cap,
                rule_timezone_snapshot=rule.timezone,
                requested_amount=Decimal("100.00"),
                reserved_amount=ZERO,
                filled_amount=Decimal("100.00"),
                filled_qty=Decimal("0.20000000"),
                avg_fill_price=Decimal("500.000000"),
                status=OrderStatus.FILLED.value,
                raw_broker_status="filled",
                broker_order_id=prior_broker_id,
                reason_message="Seeded prior paper purchase filled for $100.00.",
                attempt_count=0,
                created_at=prior_ts,
                updated_at=prior_ts,
            )
            db.add(prior_order)
            db.flush()

            db.add_all(
                [
                    OrderEvent(
                        order_id=prior_order.id,
                        from_status=None,
                        to_status=OrderStatus.QUEUED.value,
                        reason_message="Seeded prior paper purchase queued.",
                        correlation_id="seed_init",
                        created_at=prior_ts,
                    ),
                    OrderEvent(
                        order_id=prior_order.id,
                        from_status=OrderStatus.QUEUED.value,
                        to_status=OrderStatus.SUBMITTING.value,
                        reason_message="Claimed by seed runner.",
                        correlation_id="seed_init",
                        created_at=prior_ts + timedelta(seconds=1),
                    ),
                    OrderEvent(
                        order_id=prior_order.id,
                        from_status=OrderStatus.SUBMITTING.value,
                        to_status=OrderStatus.FILLED.value,
                        reason_message="Order filled for $100.00.",
                        correlation_id="seed_init",
                        created_at=prior_ts + timedelta(seconds=2),
                    ),
                ]
            )

            existing_fake = db.scalar(
                select(FakeBrokerOrder).where(FakeBrokerOrder.client_order_id == prior_client_id)
            )
            if existing_fake is None:
                db.add(
                    FakeBrokerOrder(
                        client_order_id=prior_client_id,
                        broker_order_id=prior_broker_id,
                        symbol=rule.symbol,
                        notional_amount=Decimal("100.00"),
                        status=OrderStatus.FILLED.value,
                        filled_amount=Decimal("100.00"),
                        filled_qty=Decimal("0.20000000"),
                        avg_fill_price=Decimal("500.000000"),
                        created_at=prior_ts,
                        updated_at=prior_ts,
                    )
                )

        db.commit()
        breakdown, _, _ = calculate_user_budget(db, demo_user.id, validated_month)

    return {
        "demo_user": {
            "email": DEMO_EMAIL,
            "password": DEMO_PASSWORD,
            "timezone": DEMO_TIMEZONE,
        },
        "other_user": {
            "email": OTHER_EMAIL,
            "password": OTHER_PASSWORD,
            "timezone": OTHER_TIMEZONE,
        },
        "month": validated_month,
        "dashboard": {
            "posted_income": format_usd(breakdown.posted_income),
            "net_expenses": format_usd(breakdown.net_expenses),
            "remaining_allowances": format_usd(breakdown.remaining_allowances),
            "reserve_contribution": format_usd(breakdown.reserve_contribution),
            "paper_commitments": format_usd(breakdown.paper_commitments),
            "remaining_capacity": format_usd(breakdown.remaining_capacity),
        },
    }


def run_due_command(
    session_factory: sessionmaker[Session] | None = None,
    *,
    now: datetime | None = None,
    worker_id: str = "cli-worker",
    lookback_hours: int | None = None,
) -> dict[str, Any]:
    """Execute due weekly DCA rules using the configured broker adapter."""
    factory = session_factory or get_session_factory()
    broker = get_broker_adapter(session_factory=factory)
    current_time = now or utc_now()

    with factory() as db:
        orders = run_due_rules(
            db,
            broker,
            now=current_time,
            worker_id=worker_id,
            lookback_hours=lookback_hours,
        )
        return {
            "executed_at": current_time.isoformat(),
            "processed_count": len(orders),
            "orders": [
                {
                    "id": o.id,
                    "occurrence_key": o.occurrence_key,
                    "client_order_id": o.client_order_id,
                    "status": o.status,
                    "requested_amount": format_usd(o.requested_amount),
                    "reserved_amount": format_usd(o.reserved_amount),
                    "filled_amount": format_usd(o.filled_amount),
                    "reason_code": o.reason_code,
                }
                for o in orders
            ],
        }


def reconcile_command(
    session_factory: sessionmaker[Session] | None = None,
    *,
    now: datetime | None = None,
    max_attempts: int | None = None,
) -> dict[str, Any]:
    """Reconcile all unfinished orders via client_order_id lookup."""
    factory = session_factory or get_session_factory()
    broker = get_broker_adapter(session_factory=factory)
    current_time = now or utc_now()

    with factory() as db:
        orders = reconcile_unfinished_orders(
            db,
            broker,
            now=current_time,
            max_attempts=max_attempts,
        )
        return {
            "reconciled_at": current_time.isoformat(),
            "reconciled_count": len(orders),
            "orders": [
                {
                    "id": o.id,
                    "occurrence_key": o.occurrence_key,
                    "client_order_id": o.client_order_id,
                    "status": o.status,
                    "reserved_amount": format_usd(o.reserved_amount),
                    "filled_amount": format_usd(o.filled_amount),
                    "broker_order_id": o.broker_order_id,
                    "attempt_count": o.attempt_count,
                    "reason_code": o.reason_code,
                }
                for o in orders
            ],
        }


def demo_timeout_command(
    session_factory: sessionmaker[Session] | None = None,
    *,
    month: str = DEMO_MONTH,
    occurrence_date: date | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run Scenario 3: commit fake-broker order durably, drop reply, leave order UNKNOWN."""
    factory = session_factory or get_session_factory()
    settings = get_settings()
    validated_month = validate_month(month)
    year_num, month_num = (int(part) for part in validated_month.split("-"))

    # Ensure demo dataset exists before running the timeout simulation.
    seed_demo_data(session_factory=factory, month=validated_month)

    target_date = occurrence_date or date(year_num, month_num, 16)
    scheduled_utc = datetime(
        target_date.year, target_date.month, target_date.day, 1, 30, 0, tzinfo=UTC
    )
    run_time = now or scheduled_utc

    timeout_broker = FakeBrokerAdapter(
        session_factory=factory,
        config=FakeBrokerConfig(
            timeout_after_accept=True,
            market_open=True,
            allowed_symbols=frozenset({settings.allowed_symbol.upper()}),
        ),
    )

    with factory() as db:
        demo_user = db.scalar(select(User).where(User.email == DEMO_EMAIL))
        if demo_user is None:
            raise RuntimeError("Demo user not found after seeding.")
        rule = db.scalar(select(InvestmentRule).where(InvestmentRule.user_id == demo_user.id))
        if rule is None:
            raise RuntimeError("Demo DCA rule not found after seeding.")

        occ_key = make_occurrence_key(rule.id, target_date)
        occurrence = ScheduledOccurrence(
            occurrence_key=occ_key,
            client_order_id=make_client_order_id(occ_key),
            scheduled_local_date=target_date,
            scheduled_for=scheduled_utc,
            budget_month=validated_month,
        )

        intent = create_or_get_intent(
            db,
            demo_user,
            rule,
            occurrence,
            now=run_time,
            correlation_id="demo_timeout_flow",
        )
        result_order = claim_and_submit_order(
            db,
            intent.id,
            timeout_broker,
            worker_id="demo-timeout-worker",
            now=run_time,
            correlation_id="demo_timeout_flow",
        )
        breakdown, _, _ = calculate_user_budget(db, demo_user.id, validated_month)
        broker_count = timeout_broker.count_orders()

    return {
        "scenario": "timeout_after_accept",
        "order_id": result_order.id,
        "occurrence_key": result_order.occurrence_key,
        "client_order_id": result_order.client_order_id,
        "status": result_order.status,
        "reason_code": result_order.reason_code,
        "reserved_amount": format_usd(result_order.reserved_amount),
        "filled_amount": format_usd(result_order.filled_amount),
        "remaining_capacity": format_usd(breakdown.remaining_capacity),
        "fake_broker_order_count": broker_count,
        "next_step": (
            "Run `python -m app.cli reconcile` to recover the accepted order without buying twice."
        ),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description=(
            "Cashflow-to-Paper-Trading CLI for seeding, worker runs, and fault-injection demos."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    seed_p = sub.add_parser("seed", help="Idempotently seed the $400.00 demo dataset and users.")
    seed_p.add_argument("--month", default=DEMO_MONTH, help="Target budget month (YYYY-MM).")

    due_p = sub.add_parser("run-due", help="Scan due weekly rules and execute claimable orders.")
    due_p.add_argument("--now", default=None, help="Override UTC clock (ISO-8601).")
    due_p.add_argument("--worker-id", default="cli-worker", help="Worker identity for claims.")
    due_p.add_argument("--lookback-hours", type=int, default=None, help="Override lookback window.")

    rec_p = sub.add_parser("reconcile", help="Reconcile UNKNOWN and open orders via broker lookup.")
    rec_p.add_argument("--now", default=None, help="Override UTC clock (ISO-8601).")
    rec_p.add_argument(
        "--max-attempts", type=int, default=None, help="Override reconcile attempt cap."
    )

    to_p = sub.add_parser(
        "demo-timeout",
        help="Simulate broker acceptance followed by dropped response (UNKNOWN retaining $50).",
    )
    to_p.add_argument("--month", default=DEMO_MONTH, help="Target budget month (YYYY-MM).")
    to_p.add_argument(
        "--date",
        default=None,
        help="Optional scheduled local date (YYYY-MM-DD) for the simulated occurrence.",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "seed":
        output = seed_demo_data(month=args.month)
    elif args.command == "run-due":
        output = run_due_command(
            now=_parse_iso_now(args.now) if args.now else None,
            worker_id=args.worker_id,
            lookback_hours=args.lookback_hours,
        )
    elif args.command == "reconcile":
        output = reconcile_command(
            now=_parse_iso_now(args.now) if args.now else None,
            max_attempts=args.max_attempts,
        )
    elif args.command == "demo-timeout":
        occ_date = date.fromisoformat(args.date) if args.date else None
        output = demo_timeout_command(month=args.month, occurrence_date=occ_date)
    else:
        parser.error(f"Unknown command: {args.command}")
        return 2

    print(json.dumps(output, indent=2, sort_keys=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
