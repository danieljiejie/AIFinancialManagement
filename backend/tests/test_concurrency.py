from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from decimal import Decimal
from threading import Barrier

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.brokers.fake import FakeBrokerAdapter
from app.cli import DEMO_EMAIL, DEMO_MONTH
from app.execution import claim_and_submit_order, create_or_get_intent
from app.ledger import calculate_user_budget, create_transaction
from app.models import (
    ExecutionOrder,
    InvestmentRule,
    MonthlyPlan,
    OrderStatus,
    Transaction,
    TransactionType,
    User,
)
from app.schedule import ScheduledOccurrence, make_client_order_id, make_occurrence_key
from app.schemas import TransactionCreate


def _make_occurrence(
    rule_id: str, local_date: date, scheduled_utc: datetime
) -> ScheduledOccurrence:
    occ_key = make_occurrence_key(rule_id, local_date)
    return ScheduledOccurrence(
        occurrence_key=occ_key,
        client_order_id=make_client_order_id(occ_key),
        scheduled_local_date=local_date,
        scheduled_for=scheduled_utc,
        budget_month=local_date.strftime("%Y-%m"),
    )


def test_concurrent_same_occurrence_produces_single_intent_and_single_broker_order(
    session_factory: sessionmaker[Session],
    seeded_data: dict[str, object],
) -> None:
    """Invariant 1 & 2: Two competing workers on the same occurrence produce 1 intent & 1 buy."""
    with session_factory() as setup_db:
        user = setup_db.scalar(select(User).where(User.email == DEMO_EMAIL))
        assert user is not None
        rule = setup_db.scalar(select(InvestmentRule).where(InvestmentRule.user_id == user.id))
        assert rule is not None
        user_id, rule_id = user.id, rule.id

    t0 = datetime(2026, 12, 9, 1, 30, 0, tzinfo=UTC)
    occ = _make_occurrence(rule_id, date(2026, 12, 9), t0)
    barrier = Barrier(2)

    def worker(worker_idx: int) -> tuple[str, str]:
        broker = FakeBrokerAdapter(session_factory=session_factory)
        with session_factory() as db:
            u = db.get(User, user_id)
            r = db.get(InvestmentRule, rule_id)
            assert u is not None and r is not None
            barrier.wait()
            intent = create_or_get_intent(
                db, u, r, occ, now=t0, correlation_id=f"race_{worker_idx}"
            )
            result = claim_and_submit_order(
                db,
                intent.id,
                broker,
                worker_id=f"worker-{worker_idx}",
                now=t0,
                correlation_id=f"race_{worker_idx}",
            )
            return result.id, result.status

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(worker, 1)
        f2 = pool.submit(worker, 2)
        res1 = f1.result()
        res2 = f2.result()

    assert res1[0] == res2[0]

    with session_factory() as verify_db:
        matching_orders = verify_db.scalars(
            select(ExecutionOrder).where(ExecutionOrder.occurrence_key == occ.occurrence_key)
        ).all()
        assert len(matching_orders) == 1
        assert matching_orders[0].status == OrderStatus.FILLED.value
        assert matching_orders[0].filled_amount == Decimal("50.00")
        assert matching_orders[0].reserved_amount == Decimal("0.00")

        breakdown, _, _ = calculate_user_budget(verify_db, user_id, DEMO_MONTH)
        assert breakdown.remaining_capacity == Decimal("350.00")

    broker_check = FakeBrokerAdapter(session_factory=session_factory)
    # 1 prior seeded order + 1 new order == 2 total fake broker orders.
    assert broker_check.count_orders() == 2


def test_concurrent_reservations_cannot_overspend_shared_capacity(
    session_factory: sessionmaker[Session],
    seeded_data: dict[str, object],
) -> None:
    """Invariant 2: Two competing $50 intents fighting over $60 capacity allow only ONE."""
    with session_factory() as setup_db:
        user = setup_db.scalar(select(User).where(User.email == DEMO_EMAIL))
        assert user is not None
        rule = setup_db.scalar(select(InvestmentRule).where(InvestmentRule.user_id == user.id))
        assert rule is not None
        plan = setup_db.scalar(
            select(MonthlyPlan).where(
                MonthlyPlan.user_id == user.id,
                MonthlyPlan.month == DEMO_MONTH,
            )
        )
        assert plan is not None
        # Raise reserve_contribution by $340 (from $200 to $540) so remaining capacity is $60.00.
        plan.reserve_contribution = Decimal("540.00")
        setup_db.commit()

        breakdown, _, _ = calculate_user_budget(setup_db, user.id, DEMO_MONTH)
        assert breakdown.remaining_capacity == Decimal("60.00")
        user_id, rule_id = user.id, rule.id

    t1 = datetime(2026, 12, 9, 1, 30, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 16, 1, 30, 0, tzinfo=UTC)
    occ_a = _make_occurrence(rule_id, date(2026, 12, 9), t1)
    occ_b = _make_occurrence(rule_id, date(2026, 12, 16), t2)
    barrier = Barrier(2)

    def reserve_worker(occ: ScheduledOccurrence, idx: int) -> tuple[str, str | None, Decimal]:
        with session_factory() as db:
            u = db.get(User, user_id)
            r = db.get(InvestmentRule, rule_id)
            assert u is not None and r is not None
            barrier.wait()
            order = create_or_get_intent(
                db, u, r, occ, now=occ.scheduled_for, correlation_id=f"c_{idx}"
            )
            return order.status, order.reason_code, Decimal(order.reserved_amount)

    with ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(reserve_worker, occ_a, 1)
        fb = pool.submit(reserve_worker, occ_b, 2)
        ra = fa.result()
        rb = fb.result()

    statuses = sorted([ra[0], rb[0]])
    assert statuses == [OrderStatus.QUEUED.value, OrderStatus.SKIPPED.value]

    skipped = ra if ra[0] == OrderStatus.SKIPPED.value else rb
    queued = ra if ra[0] == OrderStatus.QUEUED.value else rb
    assert skipped[1] == "BUDGET_LOW"
    assert skipped[2] == Decimal("0.00")
    assert queued[2] == Decimal("50.00")

    with session_factory() as verify_db:
        breakdown, _, _ = calculate_user_budget(verify_db, user_id, DEMO_MONTH)
        assert breakdown.outstanding_reservations == Decimal("50.00")
        assert breakdown.remaining_capacity == Decimal("10.00")


def test_concurrent_claims_on_same_queued_order_submit_once(
    session_factory: sessionmaker[Session],
    seeded_data: dict[str, object],
) -> None:
    t0 = datetime(2026, 12, 9, 1, 30, 0, tzinfo=UTC)
    with session_factory() as setup_db:
        user = setup_db.scalar(select(User).where(User.email == DEMO_EMAIL))
        assert user is not None
        rule = setup_db.scalar(select(InvestmentRule).where(InvestmentRule.user_id == user.id))
        assert rule is not None
        occ = _make_occurrence(rule.id, date(2026, 12, 9), t0)
        intent = create_or_get_intent(setup_db, user, rule, occ, now=t0)
        order_id = intent.id
        assert intent.status == OrderStatus.QUEUED.value

    barrier = Barrier(2)

    def claimer(idx: int) -> str:
        broker = FakeBrokerAdapter(session_factory=session_factory)
        with session_factory() as db:
            barrier.wait()
            order = claim_and_submit_order(
                db,
                order_id,
                broker,
                worker_id=f"claimer-{idx}",
                now=t0,
                correlation_id=f"claim_{idx}",
            )
            return order.status

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(claimer, 1)
        f2 = pool.submit(claimer, 2)
        f1.result()
        f2.result()

    with session_factory() as verify_db:
        final_order = verify_db.get(ExecutionOrder, order_id)
        assert final_order is not None
        assert final_order.status == OrderStatus.FILLED.value
        assert final_order.filled_amount == Decimal("50.00")

    broker_check = FakeBrokerAdapter(session_factory=session_factory)
    assert broker_check.count_orders() == 2


def test_concurrent_idempotent_transaction_writes_create_one_row(
    session_factory: sessionmaker[Session],
    seeded_data: dict[str, object],
) -> None:
    with session_factory() as setup_db:
        user = setup_db.scalar(select(User).where(User.email == DEMO_EMAIL))
        assert user is not None
        user_id = user.id

    payload = TransactionCreate(
        type=TransactionType.EXPENSE,
        amount=Decimal("18.50"),
        currency="USD",
        category="dining",
        occurred_at=datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC),
        note="Concurrent mobile retry",
    )
    barrier = Barrier(2)

    def writer() -> str:
        with session_factory() as db:
            u = db.get(User, user_id)
            assert u is not None
            barrier.wait()
            resp, code = create_transaction(db, u, payload, "concurrent-idem-key-1")
            assert code == 201
            return resp.id

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(writer)
        f2 = pool.submit(writer)
        id1 = f1.result()
        id2 = f2.result()

    assert id1 == id2
    with session_factory() as verify_db:
        tx_count = verify_db.scalar(
            select(func.count())
            .select_from(Transaction)
            .where(Transaction.user_id == user_id, Transaction.category == "dining")
        )
        assert tx_count == 1
