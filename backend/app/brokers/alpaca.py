from __future__ import annotations

from contextlib import suppress
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlparse

import httpx

from app.brokers.base import (
    BrokerAccountStatus,
    BrokerAdapter,
    BrokerError,
    BrokerOrderResult,
    BrokerRejectedError,
    BrokerThrottledError,
    BrokerTimeoutError,
    BrokerTransientError,
    MarketSessionStatus,
)
from app.budget import ZERO, format_usd, quantize_usd
from app.models import OrderStatus
from app.settings import ALLOWED_ALPACA_PAPER_HOST, DEFAULT_ALPACA_PAPER_BASE_URL, Settings

QTY_QUANT = Decimal("0.00000001")
PRICE_QUANT = Decimal("0.000001")

_ALPACA_SUBMITTED_STATUSES = frozenset(
    {
        "new",
        "accepted",
        "pending_new",
        "accepted_for_bidding",
        "calculated",
        "held",
    }
)
_ALPACA_PENDING_CANCEL_STATUSES = frozenset({"pending_cancel", "pending_replace"})
_ALPACA_CANCELED_STATUSES = frozenset({"canceled", "done_for_day", "stopped", "replaced"})
_ALPACA_REJECTED_STATUSES = frozenset({"rejected", "suspended"})


def _parse_iso_datetime(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _parse_decimal(value: Any, default: Decimal = ZERO) -> Decimal:
    if value is None or value == "":
        return default
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return default


def map_alpaca_status(raw_status: str, *, filled_qty: Decimal = ZERO) -> OrderStatus:
    """Translate an Alpaca order lifecycle status string into internal ``OrderStatus``."""
    cleaned = raw_status.strip().lower()
    if cleaned == "filled":
        return OrderStatus.FILLED
    if cleaned == "partially_filled":
        return OrderStatus.PARTIAL
    if cleaned in _ALPACA_SUBMITTED_STATUSES:
        return OrderStatus.SUBMITTED
    if cleaned in _ALPACA_PENDING_CANCEL_STATUSES:
        return OrderStatus.PARTIAL if filled_qty > ZERO else OrderStatus.SUBMITTED
    if cleaned in _ALPACA_CANCELED_STATUSES:
        return OrderStatus.CANCELED
    if cleaned == "expired":
        return OrderStatus.EXPIRED
    if cleaned in _ALPACA_REJECTED_STATUSES:
        return OrderStatus.REJECTED
    return OrderStatus.UNKNOWN


def _validate_paper_base_url(base_url: str) -> str:
    raw = base_url.strip().rstrip("/")
    parsed = urlparse(raw)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() != ALLOWED_ALPACA_PAPER_HOST:
        raise ValueError(
            f"AlpacaPaperBrokerAdapter only permits '{DEFAULT_ALPACA_PAPER_BASE_URL}'; "
            "live trading hosts are strictly forbidden."
        )
    if parsed.port not in (None, 443) or parsed.path not in ("", "/"):
        raise ValueError("Invalid Alpaca paper base URL.")
    return DEFAULT_ALPACA_PAPER_BASE_URL


class AlpacaPaperBrokerAdapter(BrokerAdapter):
    """HTTP adapter for the Alpaca Paper Trading API (`https://paper-api.alpaca.markets`).

    Credentials stay strictly server-side and are never logged or embedded in error messages.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._base_url = _validate_paper_base_url(settings.alpaca_paper_base_url)
        self._allowed_symbol = settings.allowed_symbol.strip().upper()
        key_id = settings.alpaca_paper_key_id.strip()
        secret = settings.alpaca_paper_secret.strip()
        if not key_id or not secret:
            raise ValueError("Alpaca paper API credentials must be configured.")

        self._client = httpx.Client(
            base_url=self._base_url,
            headers={
                "APCA-API-KEY-ID": key_id,
                "APCA-API-SECRET-KEY": secret,
                "Accept": "application/json",
            },
            timeout=httpx.Timeout(timeout_seconds),
            transport=transport,
        )

    def __repr__(self) -> str:
        return (
            f"AlpacaPaperBrokerAdapter(base_url={self._base_url!r}, "
            f"allowed_symbol={self._allowed_symbol!r})"
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> AlpacaPaperBrokerAdapter:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _extract_error_message(self, response: httpx.Response) -> str:
        with suppress(ValueError):
            data = response.json()
            if isinstance(data, dict):
                msg = data.get("message") or data.get("error")
                if isinstance(msg, str) and msg.strip():
                    return msg.strip()
        return f"Alpaca paper API returned HTTP {response.status_code}."

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        allow_404: bool = False,
    ) -> dict[str, Any] | None:
        try:
            response = self._client.request(method, path, params=params, json=json_body)
        except httpx.TimeoutException as exc:
            raise BrokerTimeoutError("Alpaca paper API request timed out.") from exc
        except httpx.HTTPError as exc:
            raise BrokerTransientError(
                f"Alpaca paper API transport error ({exc.__class__.__name__})."
            ) from exc

        status = response.status_code
        if status == 404 and allow_404:
            return None
        if status == 429:
            retry_after_raw = response.headers.get("Retry-After")
            retry_after: float | None = None
            if retry_after_raw:
                try:
                    retry_after = float(retry_after_raw)
                except ValueError:
                    retry_after = None
            raise BrokerThrottledError(
                "Alpaca paper API rate limit exceeded.",
                retry_after_seconds=retry_after,
            )
        if status in (400, 403, 404, 422):
            raise BrokerRejectedError(
                self._extract_error_message(response),
                status_code=status,
            )
        if status == 401:
            raise BrokerError(
                "Alpaca paper API authentication failed.",
                code="BROKER_AUTH_ERROR",
                status_code=401,
            )
        if status >= 500:
            raise BrokerTransientError(
                self._extract_error_message(response),
                status_code=status,
            )
        if not (200 <= status < 300):
            raise BrokerError(
                self._extract_error_message(response),
                status_code=status,
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise BrokerTransientError("Alpaca paper API returned malformed JSON.") from exc
        if not isinstance(payload, dict):
            raise BrokerTransientError("Unexpected non-object payload from Alpaca paper API.")
        return payload

    def _parse_order(self, data: dict[str, Any]) -> BrokerOrderResult:
        raw_status = str(data.get("status") or "unknown")
        notional = quantize_usd(_parse_decimal(data.get("notional"), ZERO))
        filled_qty = _parse_decimal(data.get("filled_qty"), ZERO).quantize(
            QTY_QUANT, rounding=ROUND_HALF_UP
        )
        avg_price_raw = data.get("filled_avg_price")
        avg_fill_price: Decimal | None = None
        if avg_price_raw not in (None, ""):
            parsed_price = _parse_decimal(avg_price_raw, ZERO)
            if parsed_price > ZERO:
                avg_fill_price = parsed_price.quantize(PRICE_QUANT, rounding=ROUND_HALF_UP)

        mapped_status = map_alpaca_status(raw_status, filled_qty=filled_qty)

        filled_notional_raw = data.get("filled_notional")
        if filled_notional_raw not in (None, ""):
            filled_amount = quantize_usd(_parse_decimal(filled_notional_raw, ZERO))
        elif filled_qty > ZERO and avg_fill_price is not None:
            filled_amount = quantize_usd(filled_qty * avg_fill_price)
        elif mapped_status == OrderStatus.FILLED and notional > ZERO:
            filled_amount = notional
        else:
            filled_amount = ZERO

        return BrokerOrderResult(
            broker_order_id=str(data.get("id") or ""),
            client_order_id=str(data.get("client_order_id") or ""),
            symbol=str(data.get("symbol") or "").upper(),
            status=mapped_status,
            raw_status=raw_status,
            notional_amount=notional,
            filled_amount=filled_amount,
            filled_qty=filled_qty,
            avg_fill_price=avg_fill_price,
            submitted_at=_parse_iso_datetime(data.get("submitted_at") or data.get("created_at")),
            filled_at=_parse_iso_datetime(data.get("filled_at")),
        )

    def get_market_status(self, now: datetime | None = None) -> MarketSessionStatus:
        data = self._request("GET", "/v2/clock")
        assert data is not None
        return MarketSessionStatus(
            is_open=bool(data.get("is_open", False)),
            next_open=_parse_iso_datetime(data.get("next_open")),
            next_close=_parse_iso_datetime(data.get("next_close")),
            timestamp=_parse_iso_datetime(data.get("timestamp")) or now,
        )

    def get_account_status(self) -> BrokerAccountStatus:
        data = self._request("GET", "/v2/account")
        assert data is not None
        return BrokerAccountStatus(
            buying_power=quantize_usd(_parse_decimal(data.get("buying_power"), ZERO)),
            currency=str(data.get("currency") or "USD").upper(),
            trading_blocked=bool(data.get("trading_blocked", False)),
            status=str(data.get("status") or "UNKNOWN").upper(),
        )

    def is_symbol_eligible(self, symbol: str) -> bool:
        normalized = symbol.strip().upper()
        if normalized != self._allowed_symbol:
            return False
        data = self._request("GET", f"/v2/assets/{normalized}", allow_404=True)
        if data is None:
            return False
        is_active = str(data.get("status") or "").lower() == "active"
        is_tradable = bool(data.get("tradable", False))
        is_fractionable = bool(data.get("fractionable", True))
        return is_active and is_tradable and is_fractionable

    def submit_notional_buy(
        self,
        client_order_id: str,
        symbol: str,
        amount_usd: Decimal,
    ) -> BrokerOrderResult:
        normalized_symbol = symbol.strip().upper()
        if normalized_symbol != self._allowed_symbol:
            raise BrokerRejectedError(
                f"Symbol '{normalized_symbol}' is not allowed in paper configuration.",
                status_code=422,
            )
        notional = quantize_usd(amount_usd)
        if notional <= ZERO:
            raise BrokerRejectedError("Notional amount must be positive.", status_code=422)

        payload = {
            "symbol": normalized_symbol,
            "notional": format_usd(notional),
            "side": "buy",
            "type": "market",
            "time_in_force": "day",
            "client_order_id": client_order_id,
        }
        data = self._request("POST", "/v2/orders", json_body=payload)
        assert data is not None
        return self._parse_order(data)

    def lookup_order_by_client_id(self, client_order_id: str) -> BrokerOrderResult | None:
        data = self._request(
            "GET",
            "/v2/orders:by_client_order_id",
            params={"client_order_id": client_order_id},
            allow_404=True,
        )
        if data is None:
            return None
        return self._parse_order(data)
