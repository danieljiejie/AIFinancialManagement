from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.brokers.base import (
    BrokerAccountStatus,
    BrokerAdapter,
    BrokerOrderResult,
    BrokerRejectedError,
    BrokerThrottledError,
    BrokerTimeoutError,
    BrokerTransientError,
    MarketSessionStatus,
)
from app.budget import ZERO, quantize_usd
from app.models import FakeBrokerOrder, OrderStatus, utc_now

QTY_QUANT = Decimal("0.00000001")
PRICE_QUANT = Decimal("0.000001")


def _quantize_qty(value: Decimal) -> Decimal:
    return value.quantize(QTY_QUANT, rounding=ROUND_HALF_UP)


def _quantize_price(value: Decimal) -> Decimal:
    return value.quantize(PRICE_QUANT, rounding=ROUND_HALF_UP)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


@dataclass
class FakeBrokerConfig:
    """Mutable fault-injection and market configuration for ``FakeBrokerAdapter``."""

    timeout_after_accept: bool = False
    inconclusive_lookup: bool = False
    inconclusive_lookup_raises: bool = False
    throttle_lookup: bool = False
    reject_submit: bool = False
    reject_reason: str = "Fake broker rejected the order."
    market_open: bool = True
    next_market_open: datetime | None = None
    buying_power: Decimal = Decimal("10000.00")
    trading_blocked: bool = False
    fill_price: Decimal = Decimal("500.000000")
    initial_order_status: OrderStatus = OrderStatus.FILLED
    initial_partial_fill_amount: Decimal | None = None
    allowed_symbols: frozenset[str] = field(default_factory=lambda: frozenset({"SPY"}))


class FakeBrokerAdapter(BrokerAdapter):
    """Durable simulated broker backed by its own ``fake_broker_orders`` table.

    Every broker write commits on an independent SQLAlchemy session created from
    ``session_factory`` so broker state survives application transaction rollbacks,
    injected timeouts, and worker restarts.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        config: FakeBrokerConfig | None = None,
        *,
        timeout_after_accept: bool | None = None,
        inconclusive_lookup: bool | None = None,
        inconclusive_lookup_raises: bool | None = None,
        throttle_lookup: bool | None = None,
        reject_submit: bool | None = None,
        reject_reason: str | None = None,
        market_open: bool | None = None,
        next_market_open: datetime | None = None,
        buying_power: Decimal | None = None,
        trading_blocked: bool | None = None,
        fill_price: Decimal | None = None,
        initial_order_status: OrderStatus | None = None,
        initial_partial_fill_amount: Decimal | None = None,
        allowed_symbols: Iterable[str] | None = None,
    ) -> None:
        self._session_factory = session_factory
        cfg = config if config is not None else FakeBrokerConfig()
        if timeout_after_accept is not None:
            cfg.timeout_after_accept = timeout_after_accept
        if inconclusive_lookup is not None:
            cfg.inconclusive_lookup = inconclusive_lookup
        if inconclusive_lookup_raises is not None:
            cfg.inconclusive_lookup_raises = inconclusive_lookup_raises
        if throttle_lookup is not None:
            cfg.throttle_lookup = throttle_lookup
        if reject_submit is not None:
            cfg.reject_submit = reject_submit
        if reject_reason is not None:
            cfg.reject_reason = reject_reason
        if market_open is not None:
            cfg.market_open = market_open
        if next_market_open is not None:
            cfg.next_market_open = next_market_open
        if buying_power is not None:
            cfg.buying_power = quantize_usd(buying_power)
        if trading_blocked is not None:
            cfg.trading_blocked = trading_blocked
        if fill_price is not None:
            cfg.fill_price = _quantize_price(Decimal(fill_price))
        if initial_order_status is not None:
            cfg.initial_order_status = initial_order_status
        if initial_partial_fill_amount is not None:
            cfg.initial_partial_fill_amount = quantize_usd(initial_partial_fill_amount)
        if allowed_symbols is not None:
            cfg.allowed_symbols = frozenset(sym.strip().upper() for sym in allowed_symbols)
        self.config = cfg

    def get_market_status(self, now: datetime | None = None) -> MarketSessionStatus:
        current = _as_utc(now) or utc_now()
        if self.config.market_open:
            next_close = current + timedelta(hours=4)
            next_open = self.config.next_market_open or (current + timedelta(days=1))
            return MarketSessionStatus(
                is_open=True,
                next_open=_as_utc(next_open),
                next_close=next_close,
                timestamp=current,
            )
        next_open = self.config.next_market_open or (current + timedelta(hours=12))
        return MarketSessionStatus(
            is_open=False,
            next_open=_as_utc(next_open),
            next_close=None,
            timestamp=current,
        )

    def get_account_status(self) -> BrokerAccountStatus:
        return BrokerAccountStatus(
            buying_power=quantize_usd(self.config.buying_power),
            currency="USD",
            trading_blocked=self.config.trading_blocked,
            status="ACTIVE" if not self.config.trading_blocked else "BLOCKED",
        )

    def is_symbol_eligible(self, symbol: str) -> bool:
        return symbol.strip().upper() in self.config.allowed_symbols

    def _to_result(self, row: FakeBrokerOrder) -> BrokerOrderResult:
        status = OrderStatus(row.status)
        raw_status = status.value.lower()
        return BrokerOrderResult(
            broker_order_id=row.broker_order_id,
            client_order_id=row.client_order_id,
            symbol=row.symbol,
            status=status,
            raw_status=raw_status,
            notional_amount=quantize_usd(row.notional_amount),
            filled_amount=quantize_usd(row.filled_amount),
            filled_qty=_quantize_qty(Decimal(row.filled_qty)),
            avg_fill_price=_quantize_price(Decimal(row.avg_fill_price))
            if row.avg_fill_price is not None
            else None,
            submitted_at=_as_utc(row.created_at),
            filled_at=_as_utc(row.updated_at) if status == OrderStatus.FILLED else None,
        )

    def submit_notional_buy(
        self,
        client_order_id: str,
        symbol: str,
        amount_usd: Decimal,
    ) -> BrokerOrderResult:
        normalized_symbol = symbol.strip().upper()
        notional = quantize_usd(amount_usd)
        if notional <= ZERO:
            raise BrokerRejectedError("Notional amount must be positive.", status_code=422)
        if not self.is_symbol_eligible(normalized_symbol):
            raise BrokerRejectedError(
                f"Symbol '{normalized_symbol}' is not eligible for paper trading.",
                status_code=422,
            )
        if self.config.reject_submit:
            raise BrokerRejectedError(
                self.config.reject_reason,
                status_code=422,
                raw_status="rejected",
            )

        now = utc_now()
        fill_price = _quantize_price(Decimal(self.config.fill_price))
        initial_status = self.config.initial_order_status

        if initial_status == OrderStatus.FILLED:
            filled_amount = notional
            filled_qty = _quantize_qty(filled_amount / fill_price)
            avg_price: Decimal | None = fill_price
        elif initial_status == OrderStatus.PARTIAL:
            partial_amt = (
                quantize_usd(self.config.initial_partial_fill_amount)
                if self.config.initial_partial_fill_amount is not None
                else quantize_usd(notional / Decimal("2"))
            )
            filled_amount = min(partial_amt, notional)
            filled_qty = (
                _quantize_qty(filled_amount / fill_price)
                if filled_amount > ZERO
                else Decimal("0.00000000")
            )
            avg_price = fill_price if filled_amount > ZERO else None
        else:
            initial_status = OrderStatus.SUBMITTED
            filled_amount = ZERO
            filled_qty = Decimal("0.00000000")
            avg_price = None

        row: FakeBrokerOrder
        with self._session_factory() as broker_db:
            existing = broker_db.scalar(
                select(FakeBrokerOrder).where(FakeBrokerOrder.client_order_id == client_order_id)
            )
            if existing is not None:
                row = existing
            else:
                row = FakeBrokerOrder(
                    client_order_id=client_order_id,
                    broker_order_id=f"fake-{uuid.uuid4().hex[:16]}",
                    symbol=normalized_symbol,
                    notional_amount=notional,
                    status=initial_status.value,
                    filled_amount=filled_amount,
                    filled_qty=filled_qty,
                    avg_fill_price=avg_price,
                    created_at=now,
                    updated_at=now,
                )
                broker_db.add(row)
                try:
                    broker_db.commit()
                    broker_db.refresh(row)
                except IntegrityError:
                    broker_db.rollback()
                    existing = broker_db.scalar(
                        select(FakeBrokerOrder).where(
                            FakeBrokerOrder.client_order_id == client_order_id
                        )
                    )
                    if existing is None:
                        raise
                    row = existing

            result = self._to_result(row)

        if self.config.timeout_after_accept:
            # The broker durably committed the order above, then dropped the HTTP reply.
            raise BrokerTimeoutError(
                "Simulated timeout after fake broker durably accepted the order."
            )

        return result

    def lookup_order_by_client_id(self, client_order_id: str) -> BrokerOrderResult | None:
        if self.config.throttle_lookup:
            raise BrokerThrottledError(
                "Simulated broker rate limit during order lookup.",
                retry_after_seconds=2.0,
            )
        if self.config.inconclusive_lookup:
            if self.config.inconclusive_lookup_raises:
                raise BrokerTransientError(
                    "Simulated inconclusive transient broker error during lookup.",
                    status_code=503,
                )
            return None

        with self._session_factory() as broker_db:
            row = broker_db.scalar(
                select(FakeBrokerOrder).where(FakeBrokerOrder.client_order_id == client_order_id)
            )
            if row is None:
                return None
            return self._to_result(row)

    # --- Test & demo state manipulation helpers ---

    def set_order_partial_fill(
        self,
        client_order_id: str,
        filled_amount: Decimal,
        filled_qty: Decimal | None = None,
        avg_fill_price: Decimal | None = None,
    ) -> BrokerOrderResult:
        """Update a stored fake-broker order to a partial fill state."""
        q_filled = quantize_usd(filled_amount)
        price = _quantize_price(
            Decimal(avg_fill_price)
            if avg_fill_price is not None
            else Decimal(self.config.fill_price)
        )
        qty = (
            _quantize_qty(Decimal(filled_qty))
            if filled_qty is not None
            else (_quantize_qty(q_filled / price) if q_filled > ZERO else Decimal("0.00000000"))
        )

        with self._session_factory() as broker_db:
            row = broker_db.scalar(
                select(FakeBrokerOrder).where(FakeBrokerOrder.client_order_id == client_order_id)
            )
            if row is None:
                raise LookupError(
                    f"FakeBrokerOrder not found for client_order_id={client_order_id!r}"
                )
            row.filled_amount = q_filled
            row.filled_qty = qty
            row.avg_fill_price = price if q_filled > ZERO else None
            row.status = (
                OrderStatus.FILLED.value
                if q_filled >= quantize_usd(row.notional_amount)
                else OrderStatus.PARTIAL.value
            )
            row.updated_at = utc_now()
            broker_db.commit()
            broker_db.refresh(row)
            return self._to_result(row)

    def cancel_order(self, client_order_id: str) -> BrokerOrderResult:
        """Transition a stored fake-broker order to CANCELED, preserving any confirmed fills."""
        with self._session_factory() as broker_db:
            row = broker_db.scalar(
                select(FakeBrokerOrder).where(FakeBrokerOrder.client_order_id == client_order_id)
            )
            if row is None:
                raise LookupError(
                    f"FakeBrokerOrder not found for client_order_id={client_order_id!r}"
                )
            row.status = OrderStatus.CANCELED.value
            row.updated_at = utc_now()
            broker_db.commit()
            broker_db.refresh(row)
            return self._to_result(row)

    def set_order_status(
        self,
        client_order_id: str,
        status: OrderStatus,
        *,
        filled_amount: Decimal | None = None,
        filled_qty: Decimal | None = None,
        avg_fill_price: Decimal | None = None,
    ) -> BrokerOrderResult:
        """Directly update a stored fake-broker order's status and fill metadata."""
        with self._session_factory() as broker_db:
            row = broker_db.scalar(
                select(FakeBrokerOrder).where(FakeBrokerOrder.client_order_id == client_order_id)
            )
            if row is None:
                raise LookupError(
                    f"FakeBrokerOrder not found for client_order_id={client_order_id!r}"
                )
            row.status = status.value
            if filled_amount is not None:
                row.filled_amount = quantize_usd(filled_amount)
            if avg_fill_price is not None:
                row.avg_fill_price = _quantize_price(Decimal(avg_fill_price))
            if filled_qty is not None:
                row.filled_qty = _quantize_qty(Decimal(filled_qty))
            elif filled_amount is not None and row.avg_fill_price:
                row.filled_qty = _quantize_qty(
                    quantize_usd(filled_amount) / Decimal(row.avg_fill_price)
                )
            row.updated_at = utc_now()
            broker_db.commit()
            broker_db.refresh(row)
            return self._to_result(row)

    def count_orders(self) -> int:
        """Return total number of durable orders stored in ``fake_broker_orders``."""
        with self._session_factory() as broker_db:
            count = broker_db.scalar(select(func.count()).select_from(FakeBrokerOrder))
            return int(count or 0)

    def get_stored_order(self, client_order_id: str) -> FakeBrokerOrder | None:
        """Inspect a raw ``FakeBrokerOrder`` row (useful in tests and CLI verification)."""
        with self._session_factory() as broker_db:
            return broker_db.scalar(
                select(FakeBrokerOrder).where(FakeBrokerOrder.client_order_id == client_order_id)
            )
