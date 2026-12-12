from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.brokers.fake import FakeBrokerAdapter, FakeBrokerConfig
from app.cli import (
    DEMO_EMAIL,
    DEMO_MONTH,
    demo_timeout_command,
    reconcile_command,
    seed_demo_data,
)
from app.execution import (
    claim_and_submit_order,
    create_or_get_intent,
    reconcile_order,
    reconcile_unfinished_orders,
    run_due_rules,
)
from app.ledger import calculate_user_budget
from app.models import ExecutionOrder, InvestmentRule, OrderStatus, User
from app.schedule import ScheduledOccurrence, make_client_order_id, make_occurrence_key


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


def _get_demo_user_and_rule(db: Session) -> tuple[User, InvestmentRule]:
    user = db.scalar(select(User).where(User.email == DEMO_EMAIL))
    assert user is not None
    rule = db.scalar(select(InvestmentRule).where(InvestmentRule.user_id == user.id))
    assert rule is not None
    return user, rule


def test_normal_execution_and_idempotent_rerun(
    session_factory: sessionmaker[Session],
    seeded_data: dict[str, object],
) -> None:
    broker = FakeBrokerAdapter(session_factory=session_factory)
    # Seeded rule is Wednesday 09:30 Asia/Singapore == 2026-12-09 01:30 UTC.
    run_now = datetime(2026, 12, 9, 2, 0, 0, tzinfo=UTC)

    with session_factory() as db:
        orders = run_due_rules(db, broker, now=run_now, worker_id="worker-1")
        assert len(orders) == 1
        order = orders[0]
        assert order.status == OrderStatus.FILLED.value
        assert order.requested_amount == Decimal("50.00")
        assert order.filled_amount == Decimal("50.00")
        assert order.reserved_amount == Decimal("0.00")
        assert order.broker_order_id is not None

        user, _ = _get_demo_user_and_rule(db)
        breakdown, _, _ = calculate_user_budget(db, user.id, DEMO_MONTH)
        assert breakdown.paper_commitments == Decimal("150.00")
        assert breakdown.remaining_capacity == Decimal("350.00")

        # Re-running due rules for the same occurrence creates zero duplicates.
        rerun_orders = run_due_rules(db, broker, now=run_now, worker_id="worker-2")
        assert rerun_orders == []
        breakdown_after, _, _ = calculate_user_budget(db, user.id, DEMO_MONTH)
        assert breakdown_after.remaining_capacity == Decimal("350.00")

    # 1 prior seeded order + 1 newly executed order = 2 fake broker orders total.
    assert broker.count_orders() == 2


def test_intent_skip_reasons_plan_missing_disabled_cap_and_budget_low(
    session_factory: sessionmaker[Session],
    seeded_data: dict[str, object],
) -> None:
    with session_factory() as db:
        user, rule = _get_demo_user_and_rule(db)

        # 1. PLAN_MISSING (2027-01 has no monthly plan)
        occ_missing = _make_occurrence(
            rule.id,
            date(2027, 1, 6),
            datetime(2027, 1, 6, 1, 30, 0, tzinfo=UTC),
        )
        ord_missing = create_or_get_intent(
            db, user, rule, occ_missing, now=occ_missing.scheduled_for
        )
        assert ord_missing.status == OrderStatus.SKIPPED.value
        assert ord_missing.reason_code == "PLAN_MISSING"
        assert ord_missing.reserved_amount == Decimal("0.00")

        # 2. CAP_EXCEEDED (prior commitments are $100; set cap to $120 so +$50 exceeds cap)
        rule.cap = Decimal("120.00")
        db.commit()
        occ_cap = _make_occurrence(
            rule.id,
            date(2026, 12, 9),
            datetime(2026, 12, 9, 1, 30, 0, tzinfo=UTC),
        )
        ord_cap = create_or_get_intent(db, user, rule, occ_cap, now=occ_cap.scheduled_for)
        assert ord_cap.status == OrderStatus.SKIPPED.value
        assert ord_cap.reason_code == "CAP_EXCEEDED"
        assert ord_cap.reserved_amount == Decimal("0.00")

        # 3. BUDGET_LOW (remaining capacity is $400; request $450 with high cap)
        rule.cap = Decimal("1000.00")
        rule.amount = Decimal("450.00")
        db.commit()
        occ_low = _make_occurrence(
            rule.id,
            date(2026, 12, 16),
            datetime(2026, 12, 16, 1, 30, 0, tzinfo=UTC),
        )
        ord_low = create_or_get_intent(db, user, rule, occ_low, now=occ_low.scheduled_for)
        assert ord_low.status == OrderStatus.SKIPPED.value
        assert ord_low.reason_code == "BUDGET_LOW"
        assert ord_low.reserved_amount == Decimal("0.00")

        # 4. RULE_DISABLED
        rule.amount = Decimal("50.00")
        rule.enabled = False
        db.commit()
        occ_dis = _make_occurrence(
            rule.id,
            date(2026, 12, 23),
            datetime(2026, 12, 23, 1, 30, 0, tzinfo=UTC),
        )
        ord_dis = create_or_get_intent(db, user, rule, occ_dis, now=occ_dis.scheduled_for)
        assert ord_dis.status == OrderStatus.SKIPPED.value
        assert ord_dis.reason_code == "RULE_DISABLED"
        assert ord_dis.reserved_amount == Decimal("0.00")

        # Capacity remains untouched at $400.00 across all skips.
        breakdown, _, _ = calculate_user_budget(db, user.id, DEMO_MONTH)
        assert breakdown.remaining_capacity == Decimal("400.00")


def test_predispatch_market_closed_disable_expire_buying_power_and_reject(
    session_factory: sessionmaker[Session],
    seeded_data: dict[str, object],
) -> None:
    t0 = datetime(2026, 12, 9, 1, 30, 0, tzinfo=UTC)
    next_open = t0 + timedelta(hours=6)

    with session_factory() as db:
        user, rule = _get_demo_user_and_rule(db)

        # Market closed -> WAITING_MARKET retaining $50 -> market opens -> FILLED.
        occ1 = _make_occurrence(rule.id, date(2026, 12, 9), t0)
        intent1 = create_or_get_intent(db, user, rule, occ1, now=t0)
        assert intent1.status == OrderStatus.QUEUED.value

        closed_broker = FakeBrokerAdapter(
            session_factory=session_factory,
            market_open=False,
            next_market_open=next_open,
        )
        waiting = claim_and_submit_order(db, intent1.id, closed_broker, now=t0)
        assert waiting.status == OrderStatus.WAITING_MARKET.value
        assert waiting.reason_code == "MARKET_CLOSED"
        assert waiting.reserved_amount == Decimal("50.00")

        open_broker = FakeBrokerAdapter(session_factory=session_factory, market_open=True)
        filled = claim_and_submit_order(db, intent1.id, open_broker, now=next_open)
        assert filled.status == OrderStatus.FILLED.value
        assert filled.filled_amount == Decimal("50.00")
        assert filled.reserved_amount == Decimal("0.00")

        # Window expired -> EXPIRED + release reservation.
        occ2 = _make_occurrence(rule.id, date(2026, 12, 16), t0 + timedelta(days=7))
        intent2 = create_or_get_intent(db, user, rule, occ2, now=occ2.scheduled_for)
        expired = claim_and_submit_order(
            db,
            intent2.id,
            open_broker,
            now=occ2.scheduled_for + timedelta(hours=49),
            execution_window_hours=48,
        )
        assert expired.status == OrderStatus.EXPIRED.value
        assert expired.reason_code == "WINDOW_EXPIRED"
        assert expired.reserved_amount == Decimal("0.00")

        # Buying power low -> SKIPPED + release reservation.
        occ3 = _make_occurrence(rule.id, date(2026, 12, 23), t0 + timedelta(days=14))
        intent3 = create_or_get_intent(db, user, rule, occ3, now=occ3.scheduled_for)
        low_bp_broker = FakeBrokerAdapter(
            session_factory=session_factory,
            buying_power=Decimal("10.00"),
        )
        skipped_bp = claim_and_submit_order(db, intent3.id, low_bp_broker, now=occ3.scheduled_for)
        assert skipped_bp.status == OrderStatus.SKIPPED.value
        assert skipped_bp.reason_code == "BUYING_POWER_LOW"
        assert skipped_bp.reserved_amount == Decimal("0.00")

        # Broker rejection -> REJECTED + release reservation.
        occ4 = _make_occurrence(rule.id, date(2026, 12, 30), t0 + timedelta(days=21))
        intent4 = create_or_get_intent(db, user, rule, occ4, now=occ4.scheduled_for)
        reject_broker = FakeBrokerAdapter(session_factory=session_factory, reject_submit=True)
        rejected = claim_and_submit_order(db, intent4.id, reject_broker, now=occ4.scheduled_for)
        assert rejected.status == OrderStatus.REJECTED.value
        assert rejected.reason_code == "BROKER_REJECTED"
        assert rejected.reserved_amount == Decimal("0.00")

        # Rule disabled before dispatch -> SKIPPED + release reservation.
        occ5 = _make_occurrence(rule.id, date(2026, 12, 31), t0 + timedelta(days=22))
        intent5 = create_or_get_intent(db, user, rule, occ5, now=occ5.scheduled_for)
        rule.enabled = False
        db.commit()
        disabled_skip = claim_and_submit_order(db, intent5.id, open_broker, now=occ5.scheduled_for)
        assert disabled_skip.status == OrderStatus.SKIPPED.value
        assert disabled_skip.reason_code == "RULE_DISABLED"
        assert disabled_skip.reserved_amount == Decimal("0.00")

        # Only intent1 ($50) consumed capacity: $400 - $50 = $350.
        breakdown, _, _ = calculate_user_budget(db, user.id, DEMO_MONTH)
        assert breakdown.remaining_capacity == Decimal("350.00")


def test_timeout_after_accept_worker_restart_and_reconcile_recovery(
    session_factory: sessionmaker[Session],
    seeded_data: dict[str, object],
) -> None:
    """Flagship Blueprint Scenario 3: timeout after durable broker accept -> restart -> recover."""
    t0 = datetime(2026, 12, 9, 1, 30, 0, tzinfo=UTC)
    timeout_broker = FakeBrokerAdapter(
        session_factory=session_factory,
        config=FakeBrokerConfig(timeout_after_accept=True),
    )

    with session_factory() as worker1_db:
        user, rule = _get_demo_user_and_rule(worker1_db)
        occ = _make_occurrence(rule.id, date(2026, 12, 9), t0)
        intent = create_or_get_intent(worker1_db, user, rule, occ, now=t0)
        unknown_order = claim_and_submit_order(
            worker1_db,
            intent.id,
            timeout_broker,
            worker_id="worker-crash-1",
            now=t0,
        )
        assert unknown_order.status == OrderStatus.UNKNOWN.value
        assert unknown_order.reason_code == "SUBMISSION_UNKNOWN"
        # Invariant 4: reservation is RETAINED while submission outcome is unknown.
        assert unknown_order.reserved_amount == Decimal("50.00")
        assert unknown_order.filled_amount == Decimal("0.00")

        breakdown_unknown, _, _ = calculate_user_budget(worker1_db, user.id, DEMO_MONTH)
        assert breakdown_unknown.remaining_capacity == Decimal("350.00")
        order_id = unknown_order.id
        client_order_id = unknown_order.client_order_id

    # Simulate worker process restart: brand-new DB session and brand-new broker adapter instance.
    restarted_broker = FakeBrokerAdapter(
        session_factory=session_factory,
        config=FakeBrokerConfig(timeout_after_accept=False),
    )
    assert restarted_broker.get_stored_order(client_order_id) is not None

    with session_factory() as worker2_db:
        reconciled = reconcile_unfinished_orders(
            worker2_db,
            restarted_broker,
            now=t0 + timedelta(minutes=1),
        )
        assert len(reconciled) == 1
        confirmed = reconciled[0]
        assert confirmed.id == order_id
        assert confirmed.status == OrderStatus.FILLED.value
        assert confirmed.filled_amount == Decimal("50.00")
        assert confirmed.reserved_amount == Decimal("0.00")
        assert confirmed.broker_order_id is not None

        # Verify full chronological audit timeline.
        loaded = worker2_db.scalar(
            select(ExecutionOrder)
            .where(ExecutionOrder.id == order_id)
            .options(selectinload(ExecutionOrder.events))
        )
        assert loaded is not None
        hops = [(ev.from_status, ev.to_status) for ev in loaded.events]
        assert hops == [
            (None, "QUEUED"),
            ("QUEUED", "SUBMITTING"),
            ("SUBMITTING", "UNKNOWN"),
            ("UNKNOWN", "FILLED"),
        ]

        user, _ = _get_demo_user_and_rule(worker2_db)
        breakdown_final, _, _ = calculate_user_budget(worker2_db, user.id, DEMO_MONTH)
        assert breakdown_final.remaining_capacity == Decimal("350.00")

        # Exactly 1 intent for this occurrence and 1 broker order for this client_order_id.
        occ_count = worker2_db.scalar(
            select(func.count())
            .select_from(ExecutionOrder)
            .where(ExecutionOrder.client_order_id == client_order_id)
        )
        assert occ_count == 1

    # 1 prior seeded + 1 recovered order = 2 total fake broker orders (zero double buys!).
    assert restarted_broker.count_orders() == 2


def test_expired_submitting_claim_recovers_to_filled(
    session_factory: sessionmaker[Session],
    seeded_data: dict[str, object],
) -> None:
    t0 = datetime(2026, 12, 9, 1, 30, 0, tzinfo=UTC)
    broker = FakeBrokerAdapter(session_factory=session_factory)

    with session_factory() as db:
        user, rule = _get_demo_user_and_rule(db)
        occ = _make_occurrence(rule.id, date(2026, 12, 9), t0)
        intent = create_or_get_intent(db, user, rule, occ, now=t0)

        # Simulate worker crashed right after committing SUBMITTING and broker accepting order.
        intent.status = OrderStatus.SUBMITTING.value
        intent.claimed_by = "dead-worker"
        intent.claimed_at = t0
        intent.claim_expires_at = t0 + timedelta(seconds=60)
        db.commit()

        broker.submit_notional_buy(intent.client_order_id, "SPY", Decimal("50.00"))

        # Before lease expires, reconcile does not steal the active claim.
        still_submitting = reconcile_order(db, intent.id, broker, now=t0 + timedelta(seconds=30))
        assert still_submitting.status == OrderStatus.SUBMITTING.value

        # After lease expires, reconcile transitions SUBMITTING -> UNKNOWN -> FILLED.
        recovered = reconcile_order(db, intent.id, broker, now=t0 + timedelta(seconds=61))
        assert recovered.status == OrderStatus.FILLED.value
        assert recovered.filled_amount == Decimal("50.00")
        assert recovered.reserved_amount == Decimal("0.00")


def test_inconclusive_lookup_escalates_to_review_and_retains_reservation(
    session_factory: sessionmaker[Session],
    seeded_data: dict[str, object],
) -> None:
    """Blueprint Scenario 4: bounded retries -> REVIEW retaining $50 and halting automation."""
    t0 = datetime(2026, 12, 9, 1, 30, 0, tzinfo=UTC)
    timeout_broker = FakeBrokerAdapter(session_factory=session_factory, timeout_after_accept=True)
    inconclusive_broker = FakeBrokerAdapter(
        session_factory=session_factory,
        inconclusive_lookup=True,
    )
    throttled_broker = FakeBrokerAdapter(
        session_factory=session_factory,
        throttle_lookup=True,
    )

    with session_factory() as db:
        user, rule = _get_demo_user_and_rule(db)
        occ = _make_occurrence(rule.id, date(2026, 12, 9), t0)
        intent = create_or_get_intent(db, user, rule, occ, now=t0)
        order = claim_and_submit_order(db, intent.id, timeout_broker, now=t0)
        assert order.status == OrderStatus.UNKNOWN.value

        # Throttled lookup retains UNKNOWN without consuming retry attempts.
        throttled = reconcile_order(db, order.id, throttled_broker, now=t0 + timedelta(minutes=1))
        assert throttled.status == OrderStatus.UNKNOWN.value
        assert throttled.reason_code == "BROKER_THROTTLED"
        assert throttled.attempt_count == 0
        assert throttled.reserved_amount == Decimal("50.00")

        # Attempts 1..4 remain UNKNOWN with reservation intact.
        for attempt in range(1, 5):
            updated = reconcile_order(
                db,
                order.id,
                inconclusive_broker,
                now=t0 + timedelta(minutes=attempt + 2),
                max_attempts=5,
            )
            assert updated.status == OrderStatus.UNKNOWN.value
            assert updated.attempt_count == attempt
            assert updated.reserved_amount == Decimal("50.00")

        # Attempt 5 escalates to REVIEW, retaining $50.00 reservation.
        reviewed = reconcile_order(
            db,
            order.id,
            inconclusive_broker,
            now=t0 + timedelta(minutes=10),
            max_attempts=5,
        )
        assert reviewed.status == OrderStatus.REVIEW.value
        assert reviewed.reason_code == "RECONCILE_EXHAUSTED"
        assert reviewed.attempt_count == 5
        assert reviewed.reserved_amount == Decimal("50.00")

        # Subsequent reconciliation runs stop automation on REVIEW.
        after_review = reconcile_order(
            db,
            order.id,
            inconclusive_broker,
            now=t0 + timedelta(minutes=20),
            max_attempts=5,
        )
        assert after_review.status == OrderStatus.REVIEW.value
        assert after_review.attempt_count == 5

        breakdown, _, _ = calculate_user_budget(db, user.id, DEMO_MONTH)
        assert breakdown.remaining_capacity == Decimal("350.00")


def test_duplicate_partial_fill_and_cancellation_budget_invariant(
    session_factory: sessionmaker[Session],
    seeded_data: dict[str, object],
) -> None:
    """Blueprint Section 8 concrete test: apply $20 partial fill twice, then cancel -> $380."""
    t0 = datetime(2026, 12, 9, 1, 30, 0, tzinfo=UTC)
    broker = FakeBrokerAdapter(
        session_factory=session_factory,
        initial_order_status=OrderStatus.SUBMITTED,
        fill_price=Decimal("500.000000"),
    )

    with session_factory() as db:
        user, rule = _get_demo_user_and_rule(db)
        occ = _make_occurrence(rule.id, date(2026, 12, 9), t0)
        intent = create_or_get_intent(db, user, rule, occ, now=t0)
        submitted = claim_and_submit_order(db, intent.id, broker, now=t0)
        assert submitted.status == OrderStatus.SUBMITTED.value
        assert submitted.reserved_amount == Decimal("50.00")

        # Apply $20 partial fill at broker and reconcile TWICE.
        broker.set_order_partial_fill(submitted.client_order_id, Decimal("20.00"))

        p1 = reconcile_order(db, submitted.id, broker, now=t0 + timedelta(minutes=1))
        assert p1.status == OrderStatus.PARTIAL.value
        assert p1.filled_amount == Decimal("20.00")
        assert p1.reserved_amount == Decimal("30.00")

        p2 = reconcile_order(db, submitted.id, broker, now=t0 + timedelta(minutes=2))
        assert p2.status == OrderStatus.PARTIAL.value
        assert p2.filled_amount == Decimal("20.00")
        assert p2.reserved_amount == Decimal("30.00")

        # Cancel remaining $30 at broker and reconcile.
        broker.cancel_order(submitted.client_order_id)
        canceled = reconcile_order(db, submitted.id, broker, now=t0 + timedelta(minutes=3))
        assert canceled.status == OrderStatus.CANCELED.value
        assert canceled.filled_amount == Decimal("20.00")
        assert canceled.reserved_amount == Decimal("0.00")

        # Original $400 capacity minus $20 filled == $380 remaining ($0 reserved).
        breakdown, _, _ = calculate_user_budget(db, user.id, DEMO_MONTH)
        assert breakdown.filled_spending == Decimal("120.00")  # $100 seeded + $20 filled
        assert breakdown.outstanding_reservations == Decimal("0.00")
        assert breakdown.remaining_capacity == Decimal("380.00")


def test_cli_seed_idempotency_and_demo_timeout_reconcile_flow(
    session_factory: sessionmaker[Session],
) -> None:
    first_seed = seed_demo_data(session_factory=session_factory)
    second_seed = seed_demo_data(session_factory=session_factory)
    assert first_seed["dashboard"]["remaining_capacity"] == "400.00"
    assert second_seed["dashboard"] == first_seed["dashboard"]

    timeout_out = demo_timeout_command(session_factory=session_factory)
    assert timeout_out["status"] == "UNKNOWN"
    assert timeout_out["reserved_amount"] == "50.00"
    assert timeout_out["remaining_capacity"] == "350.00"

    reconcile_out = reconcile_command(session_factory=session_factory)
    assert reconcile_out["reconciled_count"] == 1
    assert reconcile_out["orders"][0]["status"] == "FILLED"
    assert reconcile_out["orders"][0]["filled_amount"] == "50.00"
    assert reconcile_out["orders"][0]["reserved_amount"] == "0.00"
