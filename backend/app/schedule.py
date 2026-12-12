"""Pure timezone-aware calendar and weekly DCA schedule utilities.

Uses only the Python standard library (``datetime`` and ``zoneinfo.ZoneInfo``).
All instants accepted and returned by this module are timezone-aware UTC datetimes.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MONTH_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
LOCAL_TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def validate_timezone(tz_name: str) -> ZoneInfo:
    """Validate and return an IANA ``ZoneInfo`` instance."""
    cleaned = tz_name.strip()
    if not cleaned:
        raise ValueError("Timezone must not be empty.")
    try:
        return ZoneInfo(cleaned)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown IANA timezone: {tz_name!r}") from exc


def validate_month(month: str) -> str:
    """Validate a ``YYYY-MM`` budget month string."""
    cleaned = month.strip()
    if not MONTH_PATTERN.match(cleaned):
        raise ValueError(f"Month must be formatted as YYYY-MM; got {month!r}")
    return cleaned


def parse_local_time(local_time: str) -> time:
    """Parse a 24-hour ``HH:MM`` local wall-clock time string."""
    cleaned = local_time.strip()
    match = LOCAL_TIME_PATTERN.match(cleaned)
    if not match:
        raise ValueError(f"local_time must be formatted as HH:MM (24-hour); got {local_time!r}")
    return time(hour=int(match.group(1)), minute=int(match.group(2)))


def validate_weekday(weekday: int) -> int:
    """Validate weekday integer (0=Monday .. 6=Sunday)."""
    if isinstance(weekday, bool) or not isinstance(weekday, int) or not (0 <= weekday <= 6):
        raise ValueError(f"weekday must be an integer between 0 (Mon) and 6 (Sun); got {weekday!r}")
    return weekday


def ensure_utc(dt: datetime) -> datetime:
    """Ensure a datetime is timezone-aware and normalize it to UTC."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("Datetime must be timezone-aware.")
    return dt.astimezone(UTC)


def resolve_budget_month(occurred_at: datetime, tz_name: str) -> str:
    """Resolve the ``YYYY-MM`` budget month for an instant in the user's IANA timezone."""
    tz = validate_timezone(tz_name)
    local_dt = ensure_utc(occurred_at).astimezone(tz)
    return local_dt.strftime("%Y-%m")


def make_occurrence_key(rule_id: str, scheduled_local_date: date) -> str:
    """Compute the deterministic occurrence identity for a weekly DCA rule.

    Format: ``dca:{rule_id}:{YYYY-MM-DD}``.
    Because the key is derived from the rule ID and local calendar date rather than
    the worker execution timestamp, delayed runs and restarts map to the same row.
    """
    cleaned_id = rule_id.strip()
    if not cleaned_id:
        raise ValueError("rule_id must not be empty.")
    return f"dca:{cleaned_id}:{scheduled_local_date.isoformat()}"


def make_client_order_id(occurrence_key: str) -> str:
    """Compute a deterministic broker-safe client order ID (<= 48 chars, Alpaca-compatible)."""
    digest = hashlib.sha256(occurrence_key.encode("utf-8")).hexdigest()[:32]
    return f"dca-{digest}"


def _resolve_local_datetime_utc(local_date: date, local_t: time, tz: ZoneInfo) -> datetime:
    """Resolve a local wall-clock date+time in ``tz`` to a deterministic UTC instant.

    DST policy:
    - Fall-back ambiguous wall times use ``fold=0`` (first occurrence).
    - Spring-forward nonexistent wall times (gap) map deterministically via
      ``fold=0`` pre-transition offset conversion, landing immediately after the
      gap on the same local date (e.g. 02:30 -> 03:30 EDT).
    """
    naive = datetime.combine(local_date, local_t)
    localized = naive.replace(tzinfo=tz, fold=0)
    return localized.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class ScheduledOccurrence:
    """A single due occurrence of a weekly DCA rule."""

    occurrence_key: str
    client_order_id: str
    scheduled_local_date: date
    scheduled_for: datetime
    budget_month: str


def compute_next_due_at(
    weekday: int,
    local_time: str,
    tz_name: str,
    *,
    after: datetime,
    inclusive: bool = True,
) -> datetime:
    """Compute the next UTC due timestamp for a weekly schedule relative to ``after``."""
    wd = validate_weekday(weekday)
    local_t = parse_local_time(local_time)
    tz = validate_timezone(tz_name)
    after_utc = ensure_utc(after)

    local_anchor = after_utc.astimezone(tz).date()
    # Scan from 1 day prior through 14 days ahead to be completely immune to
    # extreme UTC offset or DST transitions around midnight.
    start_date = local_anchor - timedelta(days=1)
    days_until = (wd - start_date.weekday()) % 7
    candidate_date = start_date + timedelta(days=days_until)

    for _ in range(3):
        candidate_utc = _resolve_local_datetime_utc(candidate_date, local_t, tz)
        if (inclusive and candidate_utc >= after_utc) or (
            not inclusive and candidate_utc > after_utc
        ):
            return candidate_utc
        candidate_date += timedelta(days=7)

    raise RuntimeError("Failed to compute next due timestamp within search horizon.")


def find_due_occurrences(
    rule_id: str,
    weekday: int,
    local_time: str,
    tz_name: str,
    *,
    now: datetime,
    lookback_hours: int = 48,
    existing_keys: AbstractSet[str] = frozenset(),
) -> list[ScheduledOccurrence]:
    """Find scheduled occurrences due within ``[now - lookback_hours, now]``.

    Any occurrence whose ``occurrence_key`` is already in ``existing_keys`` is
    omitted so repeated scans and missed-scheduler recovery never duplicate work.
    """
    if lookback_hours < 0:
        raise ValueError("lookback_hours must be non-negative.")

    wd = validate_weekday(weekday)
    local_t = parse_local_time(local_time)
    tz = validate_timezone(tz_name)
    now_utc = ensure_utc(now)
    window_start = now_utc - timedelta(hours=lookback_hours)

    start_local_date = (window_start - timedelta(days=1)).astimezone(tz).date()
    end_local_date = (now_utc + timedelta(days=1)).astimezone(tz).date()

    days_until = (wd - start_local_date.weekday()) % 7
    candidate_date = start_local_date + timedelta(days=days_until)

    due: list[ScheduledOccurrence] = []
    while candidate_date <= end_local_date:
        scheduled_utc = _resolve_local_datetime_utc(candidate_date, local_t, tz)
        if window_start <= scheduled_utc <= now_utc:
            occ_key = make_occurrence_key(rule_id, candidate_date)
            if occ_key not in existing_keys:
                due.append(
                    ScheduledOccurrence(
                        occurrence_key=occ_key,
                        client_order_id=make_client_order_id(occ_key),
                        scheduled_local_date=candidate_date,
                        scheduled_for=scheduled_utc,
                        budget_month=candidate_date.strftime("%Y-%m"),
                    )
                )
        candidate_date += timedelta(days=7)

    due.sort(key=lambda item: item.scheduled_for)
    return due
