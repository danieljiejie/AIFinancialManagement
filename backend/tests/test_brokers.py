from __future__ import annotations

import json
import os
import uuid
from decimal import Decimal

import httpx
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.brokers.alpaca import AlpacaPaperBrokerAdapter, map_alpaca_status
from app.brokers.base import (
    BrokerError,
    BrokerRejectedError,
    BrokerThrottledError,
    BrokerTimeoutError,
    BrokerTransientError,
    get_broker_adapter,
)
from app.brokers.fake import FakeBrokerAdapter, FakeBrokerConfig
from app.models import OrderStatus
from app.settings import DEFAULT_ALPACA_PAPER_BASE_URL, Settings


def _alpaca_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "app_env": "test",
        "broker_mode": "alpaca",
        "alpaca_paper_key_id": "PK_TEST_SECRET_KEY_ID",
        "alpaca_paper_secret": "SK_TEST_SUPER_SECRET_VALUE",
        "alpaca_paper_base_url": DEFAULT_ALPACA_PAPER_BASE_URL,
        "allowed_symbol": "SPY",
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


# --- FakeBrokerAdapter tests ---


def test_fake_broker_durable_timeout_after_accept_survives_restart(
    session_factory: sessionmaker[Session],
) -> None:
    broker_before_crash = FakeBrokerAdapter(
        session_factory=session_factory,
        config=FakeBrokerConfig(timeout_after_accept=True, fill_price=Decimal("500.000000")),
    )

    with pytest.raises(BrokerTimeoutError):
        broker_before_crash.submit_notional_buy("dca-timeout-1", "SPY", Decimal("50.00"))

    # Simulate a brand-new worker process constructing a fresh adapter instance.
    broker_after_restart = FakeBrokerAdapter(
        session_factory=session_factory,
        config=FakeBrokerConfig(timeout_after_accept=False),
    )
    found = broker_after_restart.lookup_order_by_client_id("dca-timeout-1")
    assert found is not None
    assert found.client_order_id == "dca-timeout-1"
    assert found.status == OrderStatus.FILLED
    assert found.filled_amount == Decimal("50.00")
    assert found.filled_qty == Decimal("0.10000000")
    assert broker_after_restart.count_orders() == 1


def test_fake_broker_idempotent_submit_and_partial_cancel_helpers(
    session_factory: sessionmaker[Session],
) -> None:
    broker = FakeBrokerAdapter(
        session_factory=session_factory,
        initial_order_status=OrderStatus.SUBMITTED,
        fill_price=Decimal("400.000000"),
    )

    first = broker.submit_notional_buy("dca-idem-1", "SPY", Decimal("50.00"))
    second = broker.submit_notional_buy("dca-idem-1", "SPY", Decimal("50.00"))
    assert first.broker_order_id == second.broker_order_id
    assert broker.count_orders() == 1
    assert first.status == OrderStatus.SUBMITTED
    assert first.filled_amount == Decimal("0.00")

    partial = broker.set_order_partial_fill("dca-idem-1", Decimal("20.00"))
    assert partial.status == OrderStatus.PARTIAL
    assert partial.filled_amount == Decimal("20.00")
    assert partial.filled_qty == Decimal("0.05000000")

    canceled = broker.cancel_order("dca-idem-1")
    assert canceled.status == OrderStatus.CANCELED
    assert canceled.filled_amount == Decimal("20.00")


def test_fake_broker_fault_modes_and_factory(session_factory: sessionmaker[Session]) -> None:
    reject_broker = FakeBrokerAdapter(session_factory=session_factory, reject_submit=True)
    with pytest.raises(BrokerRejectedError):
        reject_broker.submit_notional_buy("dca-rej-1", "SPY", Decimal("50.00"))
    assert reject_broker.count_orders() == 0

    throttle_broker = FakeBrokerAdapter(session_factory=session_factory, throttle_lookup=True)
    with pytest.raises(BrokerThrottledError):
        throttle_broker.lookup_order_by_client_id("dca-any")

    inconclusive_none = FakeBrokerAdapter(session_factory=session_factory, inconclusive_lookup=True)
    assert inconclusive_none.lookup_order_by_client_id("dca-any") is None

    inconclusive_err = FakeBrokerAdapter(
        session_factory=session_factory,
        inconclusive_lookup=True,
        inconclusive_lookup_raises=True,
    )
    with pytest.raises(BrokerTransientError):
        inconclusive_err.lookup_order_by_client_id("dca-any")

    settings = Settings(app_env="test", broker_mode="fake", allowed_symbol="SPY")
    adapter = get_broker_adapter(session_factory=session_factory, settings=settings)
    assert isinstance(adapter, FakeBrokerAdapter)
    assert adapter.is_symbol_eligible("SPY") is True
    assert adapter.is_symbol_eligible("QQQ") is False


# --- AlpacaPaperBrokerAdapter tests with httpx.MockTransport ---


def test_alpaca_settings_and_adapter_strictly_reject_live_host() -> None:
    with pytest.raises(ValueError, match="paper-api.alpaca.markets"):
        Settings(
            app_env="test",
            broker_mode="alpaca",
            alpaca_paper_key_id="PK_TEST",
            alpaca_paper_secret="SK_TEST",
            alpaca_paper_base_url="https://api.alpaca.markets",
        )

    # Even if someone bypasses Settings validation via model_construct, adapter refuses live host.
    rogue_settings = Settings.model_construct(
        alpaca_paper_base_url="https://api.alpaca.markets",
        alpaca_paper_key_id="PK_TEST",
        alpaca_paper_secret="SK_TEST",
        allowed_symbol="SPY",
    )
    with pytest.raises(ValueError, match="strictly forbidden"):
        AlpacaPaperBrokerAdapter(settings=rogue_settings)


def test_alpaca_adapter_happy_path_and_credential_redaction() -> None:
    seen_requests: list[tuple[str, str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((request.method, str(request.url), dict(request.headers)))
        if request.url.path == "/v2/clock":
            return httpx.Response(
                200,
                json={
                    "timestamp": "2026-12-09T15:00:00Z",
                    "is_open": True,
                    "next_open": "2026-12-10T14:30:00Z",
                    "next_close": "2026-12-09T21:00:00Z",
                },
            )
        if request.url.path == "/v2/account":
            return httpx.Response(
                200,
                json={
                    "buying_power": "25000.50",
                    "currency": "USD",
                    "trading_blocked": False,
                    "status": "ACTIVE",
                },
            )
        if request.url.path == "/v2/assets/SPY":
            return httpx.Response(
                200,
                json={
                    "symbol": "SPY",
                    "status": "active",
                    "tradable": True,
                    "fractionable": True,
                },
            )
        if request.method == "POST" and request.url.path == "/v2/orders":
            body = json.loads(request.content.decode("utf-8"))
            assert body == {
                "symbol": "SPY",
                "notional": "50.00",
                "side": "buy",
                "type": "market",
                "time_in_force": "day",
                "client_order_id": "dca-alpaca-1",
            }
            return httpx.Response(
                200,
                json={
                    "id": "alp-ord-001",
                    "client_order_id": "dca-alpaca-1",
                    "symbol": "SPY",
                    "notional": "50.00",
                    "status": "accepted",
                    "filled_qty": "0",
                    "filled_avg_price": None,
                    "submitted_at": "2026-12-09T15:00:01Z",
                },
            )
        if request.method == "GET" and request.url.path == "/v2/orders:by_client_order_id":
            coid = request.url.params.get("client_order_id")
            if coid == "dca-missing":
                return httpx.Response(404, json={"message": "order not found"})
            return httpx.Response(
                200,
                json={
                    "id": "alp-ord-001",
                    "client_order_id": coid,
                    "symbol": "SPY",
                    "notional": "50.00",
                    "status": "filled",
                    "filled_qty": "0.10000000",
                    "filled_avg_price": "500.00",
                    "filled_at": "2026-12-09T15:00:05Z",
                },
            )
        return httpx.Response(404, json={"message": "unhandled"})

    cfg = _alpaca_settings()
    with AlpacaPaperBrokerAdapter(settings=cfg, transport=httpx.MockTransport(handler)) as adapter:
        assert "PK_TEST_SECRET_KEY_ID" not in repr(adapter)
        assert "SK_TEST_SUPER_SECRET_VALUE" not in repr(adapter)

        clock = adapter.get_market_status()
        assert clock.is_open is True

        acct = adapter.get_account_status()
        assert acct.buying_power == Decimal("25000.50")
        assert acct.trading_blocked is False

        assert adapter.is_symbol_eligible("SPY") is True
        assert adapter.is_symbol_eligible("AAPL") is False

        submitted = adapter.submit_notional_buy("dca-alpaca-1", "SPY", Decimal("50.00"))
        assert submitted.broker_order_id == "alp-ord-001"
        assert submitted.status == OrderStatus.SUBMITTED
        assert submitted.filled_amount == Decimal("0.00")

        found = adapter.lookup_order_by_client_id("dca-alpaca-1")
        assert found is not None
        assert found.status == OrderStatus.FILLED
        assert found.filled_amount == Decimal("50.00")
        assert found.filled_qty == Decimal("0.10000000")
        assert found.avg_fill_price == Decimal("500.000000")

        assert adapter.lookup_order_by_client_id("dca-missing") is None


def test_alpaca_adapter_error_and_status_mappings() -> None:
    assert map_alpaca_status("new") == OrderStatus.SUBMITTED
    assert map_alpaca_status("accepted") == OrderStatus.SUBMITTED
    assert map_alpaca_status("partially_filled") == OrderStatus.PARTIAL
    assert map_alpaca_status("filled") == OrderStatus.FILLED
    assert map_alpaca_status("canceled") == OrderStatus.CANCELED
    assert map_alpaca_status("expired") == OrderStatus.EXPIRED
    assert map_alpaca_status("rejected") == OrderStatus.REJECTED
    assert map_alpaca_status("pending_cancel", filled_qty=Decimal("0.04")) == OrderStatus.PARTIAL

    def make_adapter(handler: object) -> AlpacaPaperBrokerAdapter:
        return AlpacaPaperBrokerAdapter(
            settings=_alpaca_settings(),
            transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
        )

    # 429 -> BrokerThrottledError
    with make_adapter(lambda _req: httpx.Response(429, headers={"Retry-After": "3"})) as adapter:
        with pytest.raises(BrokerThrottledError) as exc_info:
            adapter.lookup_order_by_client_id("dca-1")
        assert exc_info.value.retry_after_seconds == 3.0

    # 422 -> BrokerRejectedError
    with (
        make_adapter(
            lambda _req: httpx.Response(422, json={"message": "insufficient buying power"})
        ) as adapter,
        pytest.raises(BrokerRejectedError, match="insufficient buying power"),
    ):
        adapter.submit_notional_buy("dca-2", "SPY", Decimal("50.00"))

    # 401 -> BrokerError without leaking credentials
    with make_adapter(lambda _req: httpx.Response(401, json={"message": "forbidden"})) as adapter:
        with pytest.raises(BrokerError) as exc_info:
            adapter.get_account_status()
        assert "PK_TEST_SECRET_KEY_ID" not in str(exc_info.value)
        assert "SK_TEST_SUPER_SECRET_VALUE" not in str(exc_info.value)

    # 503 -> BrokerTransientError
    with (
        make_adapter(lambda _req: httpx.Response(503, json={"message": "upstream"})) as adapter,
        pytest.raises(BrokerTransientError),
    ):
        adapter.lookup_order_by_client_id("dca-3")

    # Timeout -> BrokerTimeoutError
    def raise_timeout(_req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    with (
        make_adapter(raise_timeout) as adapter,
        pytest.raises(BrokerTimeoutError),
    ):
        adapter.submit_notional_buy("dca-4", "SPY", Decimal("50.00"))


@pytest.mark.alpaca_smoke
def test_alpaca_paper_live_smoke() -> None:
    """Opt-in integration smoke test against Alpaca Paper API (skipped in deterministic CI)."""
    if os.environ.get("RUN_ALPACA_SMOKE") != "1":
        pytest.skip("Set RUN_ALPACA_SMOKE=1 with Alpaca paper credentials to run this smoke test.")

    key_id = os.environ.get("ALPACA_PAPER_KEY_ID", "").strip()
    secret = os.environ.get("ALPACA_PAPER_SECRET", "").strip()
    if not key_id or not secret:
        pytest.skip("ALPACA_PAPER_KEY_ID and ALPACA_PAPER_SECRET are required for smoke test.")

    settings = Settings(
        app_env="paper",
        broker_mode="alpaca",
        alpaca_paper_key_id=key_id,
        alpaca_paper_secret=secret,
        alpaca_paper_base_url=os.environ.get(
            "ALPACA_PAPER_BASE_URL", DEFAULT_ALPACA_PAPER_BASE_URL
        ),
        allowed_symbol=os.environ.get("ALLOWED_SYMBOL", "SPY"),
    )
    client_order_id = f"smoke-{uuid.uuid4().hex[:20]}"

    with AlpacaPaperBrokerAdapter(settings=settings) as adapter:
        assert adapter.is_symbol_eligible(settings.allowed_symbol) is True
        submitted = adapter.submit_notional_buy(
            client_order_id=client_order_id,
            symbol=settings.allowed_symbol,
            amount_usd=Decimal("10.00"),
        )
        assert submitted.client_order_id == client_order_id
        assert submitted.broker_order_id

        looked_up = adapter.lookup_order_by_client_id(client_order_id)
        assert looked_up is not None
        assert looked_up.broker_order_id == submitted.broker_order_id
        assert looked_up.client_order_id == client_order_id
