from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from app.schedule import (
    compute_next_due_at,
    find_due_occurrences,
    make_client_order_id,
    make_occurrence_key,
    parse_local_time,
    resolve_budget_month,
    validate_month,
    validate_timezone,
)


def test_resolve_budget_month_singapore_boundary() -> None:
    # Asia/Singapore is UTC+8 (no DST).
    # 2026-12-31 15:59:59Z == 2026-12-31 23:59:59+08:00 -> 2026-12
    before_midnight = datetime(2026, 12, 31, 15, 59, 59, tzinfo=UTC)
    # 2026-12-31 16:00:00Z == 2027-01-01 00:00:00+08:00 -> 2027-01
    at_midnight = datetime(2026, 12, 31, 16, 0, 0, tzinfo=UTC)

    assert resolve_budget_month(before_midnight, "Asia/Singapore") == "2026-12"
    assert resolve_budget_month(at_midnight, "Asia/Singapore") == "2027-01"


def test_resolve_budget_month_new_york_boundary() -> None:
    # America/New_York is UTC-5 in December/January.
    # 2027-01-01 04:59:59Z == 2026-12-31 23:59:59-05:00 -> 2026-12
    before_midnight = datetime(2027, 1, 1, 4, 59, 59, tzinfo=UTC)
    # 2027-01-01 05:00:00Z == 2027-01-01 00:00:00-05:00 -> 2027-01
    at_midnight = datetime(2027, 1, 1, 5, 0, 0, tzinfo=UTC)

    assert resolve_budget_month(before_midnight, "America/New_York") == "2026-12"
    assert resolve_budget_month(at_midnight, "America/New_York") == "2027-01"


def test_resolve_budget_month_rejects_naive_datetime_and_bad_tz() -> None:
    with pytest.raises(ValueError):
        resolve_budget_month(datetime(2026, 12, 9, 10, 0), "Asia/Singapore")
    with pytest.raises(ValueError):
        resolve_budget_month(datetime(2026, 12, 9, 10, 0, tzinfo=UTC), "Mars/Olympus")


def test_compute_next_due_at_weekly_semantics() -> None:
    # 2026-12-07 is a Monday (weekday=0).
    # 09:30 Asia/Singapore == 01:30 UTC.
    before = datetime(2026, 12, 7, 1, 0, 0, tzinfo=UTC)
    exact = datetime(2026, 12, 7, 1, 30, 0, tzinfo=UTC)
    after = datetime(2026, 12, 7, 1, 30, 1, tzinfo=UTC)

    assert compute_next_due_at(0, "09:30", "Asia/Singapore", after=before) == exact
    assert compute_next_due_at(0, "09:30", "Asia/Singapore", after=exact, inclusive=True) == exact
    assert compute_next_due_at(
        0, "09:30", "Asia/Singapore", after=exact, inclusive=False
    ) == datetime(2026, 12, 14, 1, 30, 0, tzinfo=UTC)
    assert compute_next_due_at(0, "09:30", "Asia/Singapore", after=after) == datetime(
        2026, 12, 14, 1, 30, 0, tzinfo=UTC
    )


def test_dst_spring_forward_and_fall_back_new_york() -> None:
    # 2026 US DST:
    # Spring forward: Sunday 2026-03-08 02:00 EST -> 03:00 EDT (weekday=6)
    # Fall back:      Sunday 2026-11-01 02:00 EDT -> 01:00 EST (weekday=6)
    ny = ZoneInfo("America/New_York")

    # Regular morning time shifts UTC offset from -5 (14:30Z) to -4 (13:30Z).
    before_spring = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    due_before = compute_next_due_at(6, "09:30", "America/New_York", after=before_spring)
    assert due_before == datetime(2026, 3, 1, 14, 30, tzinfo=UTC)
    assert due_before.astimezone(ny).hour == 9

    due_spring_day = compute_next_due_at(
        6, "09:30", "America/New_York", after=datetime(2026, 3, 2, 0, 0, tzinfo=UTC)
    )
    assert due_spring_day == datetime(2026, 3, 8, 13, 30, tzinfo=UTC)
    assert due_spring_day.astimezone(ny).hour == 9

    # Nonexistent gap time 02:30 on 2026-03-08 resolves after gap (07:30Z == 03:30 EDT).
    due_gap = compute_next_due_at(
        6, "02:30", "America/New_York", after=datetime(2026, 3, 8, 0, 0, tzinfo=UTC)
    )
    assert due_gap == datetime(2026, 3, 8, 7, 30, tzinfo=UTC)
    assert due_gap.astimezone(ny).date() == date(2026, 3, 8)

    # Fall-back ambiguous time 01:30 on 2026-11-01 picks fold=0 (EDT, UTC-4 -> 05:30Z).
    due_fold = compute_next_due_at(
        6, "01:30", "America/New_York", after=datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
    )
    assert due_fold == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)

    # Next Sunday 2026-11-08 01:30 is EST (UTC-5 -> 06:30Z).
    due_after_fold = compute_next_due_at(
        6, "01:30", "America/New_York", after=datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
    )
    assert due_after_fold == datetime(2026, 11, 8, 6, 30, tzinfo=UTC)


def test_occurrence_key_and_client_order_id_stability() -> None:
    rule_id = "123e4567-e89b-12d3-a456-426614174000"
    key = make_occurrence_key(rule_id, date(2026, 12, 7))
    assert key == "dca:123e4567-e89b-12d3-a456-426614174000:2026-12-07"

    coid_a = make_client_order_id(key)
    coid_b = make_client_order_id(key)
    assert coid_a == coid_b
    assert len(coid_a) <= 48  # Alpaca client_order_id limit


def test_find_due_occurrences_missed_run_and_deduplication() -> None:
    rule_id = "rule-demo-1"
    # Scheduled: Monday (0) 09:30 Asia/Singapore -> 2026-12-07 01:30:00Z.
    # Scheduler wakes up 12 hours late on Monday 13:30:00Z.
    late_now = datetime(2026, 12, 7, 13, 30, 0, tzinfo=UTC)

    due = find_due_occurrences(
        rule_id,
        weekday=0,
        local_time="09:30",
        tz_name="Asia/Singapore",
        now=late_now,
        lookback_hours=48,
    )
    assert len(due) == 1
    assert due[0].occurrence_key == "dca:rule-demo-1:2026-12-07"
    assert due[0].scheduled_local_date == date(2026, 12, 7)
    assert due[0].scheduled_for == datetime(2026, 12, 7, 1, 30, 0, tzinfo=UTC)
    assert due[0].budget_month == "2026-12"

    # Re-scanning with that key already persisted produces zero duplicates.
    due_again = find_due_occurrences(
        rule_id,
        weekday=0,
        local_time="09:30",
        tz_name="Asia/Singapore",
        now=late_now,
        lookback_hours=48,
        existing_keys={due[0].occurrence_key},
    )
    assert due_again == []


def test_find_due_occurrences_window_boundaries_and_multi_week() -> None:
    rule_id = "rule-multi"
    # Scheduled: Monday 09:30 UTC.
    # 1 minute before due time -> nothing due yet.
    early = datetime(2026, 12, 7, 9, 29, 0, tzinfo=UTC)
    assert (
        find_due_occurrences(rule_id, 0, "09:30", "UTC", now=early, lookback_hours=48) == []
    )

    # 72 hours after due time with 48h lookback -> expired outside lookback window.
    too_late = datetime(2026, 12, 10, 9, 30, 1, tzinfo=UTC)
    assert (
        find_due_occurrences(rule_id, 0, "09:30", "UTC", now=too_late, lookback_hours=48) == []
    )

    # Wide lookback (15 days = 360h) catches two Mondays in chronological order.
    wide_now = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)
    two_due = find_due_occurrences(
        rule_id,
        0,
        "09:30",
        "UTC",
        now=wide_now,
        lookback_hours=360,
        existing_keys={"dca:rule-multi:2026-11-30"},
    )
    assert [occ.occurrence_key for occ in two_due] == [
        "dca:rule-multi:2026-12-07",
        "dca:rule-multi:2026-12-14",
    ]


def test_find_due_occurrences_month_boundary_in_local_timezone() -> None:
    # Friday 2027-01-01 00:30 Asia/Singapore == Thursday 2026-12-31 16:30 UTC.
    # Its budget_month MUST be "2027-01" (user's local date), NOT "2026-12" (UTC date).
    due = find_due_occurrences(
        "rule-tz",
        weekday=4,  # Friday
        local_time="00:30",
        tz_name="Asia/Singapore",
        now=datetime(2026, 12, 31, 17, 0, 0, tzinfo=UTC),
        lookback_hours=24,
    )
    assert len(due) == 1
    assert due[0].scheduled_local_date == date(2027, 1, 1)
    assert due[0].budget_month == "2027-01"
    assert due[0].occurrence_key == "dca:rule-tz:2027-01-01"


def test_validators() -> None:
    assert validate_month("2026-12") == "2026-12"
    with pytest.raises(ValueError):
        validate_month("2026-13")
    with pytest.raises(ValueError):
        validate_month("26-12")

    assert parse_local_time("09:30").hour == 9
    with pytest.raises(ValueError):
        parse_local_time("24:00")
    with pytest.raises(ValueError):
        parse_local_time("9:30")

    assert validate_timezone("Asia/Singapore").key == "Asia/Singapore"
    with pytest.raises(ValueError):
        validate_timezone("")
