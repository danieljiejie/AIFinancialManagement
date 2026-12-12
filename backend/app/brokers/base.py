from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from app.budget import ZERO
from app.models import OrderStatus

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from app.settings import Settings


@dataclass(frozen=True, slots=True)
class MarketSessionStatus:
    """Broker market clock snapshot."""

    is_open: bool
    next_open: datetime | None = None
    next_close: datetime | None = None
    timestamp: datetime | None = None


@dataclass(frozen=True, slots=True)
class BrokerAccountStatus:
    """Broker paper-account balances and trading status."""

    buying_power: Decimal
    currency: str = "USD"
    trading_blocked: bool = False
    status: str = "ACTIVE"


@dataclass(frozen=True, slots=True)
class BrokerOrderResult:
    """Normalized order state returned by a broker adapter."""

    broker_order_id: str
    client_order_id: str
    symbol: str
    status: OrderStatus
    raw_status: str
    notional_amount: Decimal
    filled_amount: Decimal = ZERO
    filled_qty: Decimal = Decimal("0.00000000")
    avg_fill_price: Decimal | None = None
    submitted_at: datetime | None = None
    filled_at: datetime | None = None


class BrokerError(Exception):
    """Base exception for broker adapter failures."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "BROKER_ERROR",
        status_code: int | None = None,
        raw_status: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.raw_status = raw_status


class BrokerTimeoutError(BrokerError):
    """Raised when an outbound broker request times out (submission outcome ambiguous)."""

    def __init__(self, message: str = "Broker request timed out.") -> None:
        super().__init__(message, code="SUBMISSION_UNKNOWN")


class BrokerThrottledError(BrokerError):
    """Raised when the broker rate-limits requests (HTTP 429)."""

    def __init__(
        self,
        message: str = "Broker rate limit reached.",
        *,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message, code="BROKER_THROTTLED", status_code=429)
        self.retry_after_seconds = retry_after_seconds


class BrokerRejectedError(BrokerError):
    """Raised when the broker explicitly rejects an order before acceptance."""

    def __init__(
        self,
        message: str = "Broker rejected the order.",
        *,
        status_code: int | None = None,
        raw_status: str | None = None,
    ) -> None:
        super().__init__(
            message,
            code="BROKER_REJECTED",
            status_code=status_code,
            raw_status=raw_status,
        )


class BrokerTransientError(BrokerError):
    """Raised on temporary transport or 5xx broker errors."""

    def __init__(
        self,
        message: str = "Temporary broker error.",
        *,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message, code="BROKER_TRANSIENT", status_code=status_code)


class BrokerAdapter(ABC):
    """Unified broker contract shared by FakeBrokerAdapter and AlpacaPaperBrokerAdapter."""

    @abstractmethod
    def get_market_status(self, now: datetime | None = None) -> MarketSessionStatus:
        """Return whether the US equity market is open and the next open time."""

    @abstractmethod
    def get_account_status(self) -> BrokerAccountStatus:
        """Return paper-account buying power and trading eligibility."""

    @abstractmethod
    def is_symbol_eligible(self, symbol: str) -> bool:
        """Check whether ``symbol`` is eligible for notional paper market buys."""

    @abstractmethod
    def submit_notional_buy(
        self,
        client_order_id: str,
        symbol: str,
        amount_usd: Decimal,
    ) -> BrokerOrderResult:
        """Submit a market notional buy order keyed by ``client_order_id``."""

    @abstractmethod
    def lookup_order_by_client_id(self, client_order_id: str) -> BrokerOrderResult | None:
        """Look up an existing broker order by ``client_order_id`` (``None`` if not found)."""


def get_broker_adapter(
    session_factory: sessionmaker[Session] | None = None,
    settings: Settings | None = None,
) -> BrokerAdapter:
    """Instantiate the configured broker adapter from application settings."""
    from app.brokers.alpaca import AlpacaPaperBrokerAdapter
    from app.brokers.fake import FakeBrokerAdapter, FakeBrokerConfig
    from app.db import get_session_factory
    from app.settings import get_settings

    cfg = settings or get_settings()
    if cfg.broker_mode == "fake":
        factory = session_factory or get_session_factory()
        return FakeBrokerAdapter(
            session_factory=factory,
            config=FakeBrokerConfig(allowed_symbols=frozenset({cfg.allowed_symbol.upper()})),
        )
    if cfg.broker_mode == "alpaca":
        return AlpacaPaperBrokerAdapter(settings=cfg)
    raise ValueError(f"Unsupported broker mode: {cfg.broker_mode!r}")
