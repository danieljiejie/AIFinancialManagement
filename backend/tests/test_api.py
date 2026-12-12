from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.cli import DEMO_EMAIL, DEMO_MONTH, DEMO_PASSWORD
from app.models import Account, User


def test_health_ready_and_request_id_headers(client: TestClient) -> None:
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert health.headers["X-Request-ID"].startswith("req_")

    ready = client.get("/ready", headers={"X-Request-ID": "req_custom_123"})
    assert ready.status_code == 200
    assert ready.json()["ready"] is True
    assert ready.json()["database"] == "ok"
    assert ready.headers["X-Request-ID"] == "req_custom_123"


def test_auth_login_refresh_rotation_reuse_revocation_and_logout(
    client: TestClient,
    seeded_data: dict[str, Any],
) -> None:
    # Bad password -> 401 AUTH_REQUIRED with request_id
    bad = client.post("/v1/auth/login", json={"email": DEMO_EMAIL, "password": "wrong"})
    assert bad.status_code == 401
    err = bad.json()["error"]
    assert err["code"] == "AUTH_REQUIRED"
    assert err["request_id"].startswith("req_")

    # Missing token on protected endpoint -> 401 AUTH_REQUIRED
    unauth = client.get(f"/v1/dashboard?month={DEMO_MONTH}")
    assert unauth.status_code == 401
    assert unauth.json()["error"]["code"] == "AUTH_REQUIRED"

    # Successful login returns token pair + user profile
    login = client.post("/v1/auth/login", json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD})
    assert login.status_code == 200
    tokens = login.json()
    assert tokens["token_type"] == "bearer"
    assert tokens["user"]["email"] == DEMO_EMAIL
    assert tokens["user"]["timezone"] == "Asia/Singapore"

    # Refresh rotates token pair
    refreshed = client.post("/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refreshed.status_code == 200
    new_tokens = refreshed.json()
    assert new_tokens["refresh_token"] != tokens["refresh_token"]

    # Replaying old rotated refresh token triggers reuse detection and revokes active sessions
    replay_old = client.post("/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert replay_old.status_code == 401
    assert replay_old.json()["error"]["code"] == "AUTH_REQUIRED"

    # Even the newly rotated token is now revoked because reuse was detected
    revoked_new = client.post(
        "/v1/auth/refresh", json={"refresh_token": new_tokens["refresh_token"]}
    )
    assert revoked_new.status_code == 401

    # Fresh login + logout -> 204 and refresh fails
    login2 = client.post("/v1/auth/login", json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD})
    rt2 = login2.json()["refresh_token"]
    logout = client.post("/v1/auth/logout", json={"refresh_token": rt2})
    assert logout.status_code == 204
    after_logout = client.post("/v1/auth/refresh", json={"refresh_token": rt2})
    assert after_logout.status_code == 401


def test_dashboard_400_breakdown_and_budgeted_vs_unbudgeted_expenses(
    client: TestClient,
    demo_auth_headers: dict[str, str],
) -> None:
    dash = client.get(f"/v1/dashboard?month={DEMO_MONTH}", headers=demo_auth_headers)
    assert dash.status_code == 200
    body = dash.json()
    assert body["month"] == DEMO_MONTH
    assert body["currency"] == "USD"
    assert body["posted_income"] == "3000.00"
    assert body["net_expenses"] == "1500.00"
    assert body["remaining_allowances"] == "800.00"
    assert body["reserve_contribution"] == "200.00"
    assert body["paper_commitments"] == "100.00"
    assert body["remaining_capacity"] == "400.00"

    # Budgeted $10.00 grocery expense (groceries has $100 allowance left): capacity stays $400.00!
    groc = client.post(
        "/v1/transactions",
        headers={**demo_auth_headers, "Idempotency-Key": "groc-1"},
        json={
            "type": "expense",
            "amount": "10.00",
            "currency": "USD",
            "category": "Groceries",
            "occurred_at": "2026-12-10T10:00:00Z",
            "note": "Milk and eggs",
        },
    )
    assert groc.status_code == 201
    dash_groc = client.get(f"/v1/dashboard?month={DEMO_MONTH}", headers=demo_auth_headers).json()
    assert dash_groc["net_expenses"] == "1510.00"
    assert dash_groc["remaining_allowances"] == "790.00"
    assert dash_groc["remaining_capacity"] == "400.00"

    # Unbudgeted $10.00 dining expense: capacity drops to $390.00!
    dining = client.post(
        "/v1/transactions",
        headers={**demo_auth_headers, "Idempotency-Key": "dining-1"},
        json={
            "type": "expense",
            "amount": "10.00",
            "currency": "USD",
            "category": "Dining",
            "occurred_at": "2026-12-10T12:00:00Z",
        },
    )
    assert dining.status_code == 201
    dash_dining = client.get(f"/v1/dashboard?month={DEMO_MONTH}", headers=demo_auth_headers).json()
    assert dash_dining["net_expenses"] == "1520.00"
    assert dash_dining["remaining_allowances"] == "790.00"
    assert dash_dining["remaining_capacity"] == "390.00"


def test_transaction_idempotency_replay_conflict_and_reversal(
    client: TestClient,
    demo_auth_headers: dict[str, str],
) -> None:
    payload = {
        "type": "expense",
        "amount": "25.00",
        "currency": "USD",
        "category": "dining",
        "occurred_at": "2026-12-10T12:00:00Z",
        "note": "Lunch",
    }

    # Missing Idempotency-Key -> 422
    no_key = client.post("/v1/transactions", headers=demo_auth_headers, json=payload)
    assert no_key.status_code == 422
    assert no_key.json()["error"]["code"] == "INVALID_IDEMPOTENCY_KEY"

    # First create -> 201
    r1 = client.post(
        "/v1/transactions",
        headers={**demo_auth_headers, "Idempotency-Key": "tx-replay-001"},
        json=payload,
    )
    assert r1.status_code == 201
    tx1 = r1.json()

    # Exact replay -> 201 with identical transaction ID (no duplicate ledger row)
    r2 = client.post(
        "/v1/transactions",
        headers={**demo_auth_headers, "Idempotency-Key": "tx-replay-001"},
        json=payload,
    )
    assert r2.status_code == 201
    assert r2.json()["id"] == tx1["id"]

    # Same key with changed amount -> 409 IDEMPOTENCY_CONFLICT
    conflict = client.post(
        "/v1/transactions",
        headers={**demo_auth_headers, "Idempotency-Key": "tx-replay-001"},
        json={**payload, "amount": "30.00"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert conflict.json()["error"]["request_id"].startswith("req_")

    # Capacity dropped from $400 to $375
    dash_before = client.get(f"/v1/dashboard?month={DEMO_MONTH}", headers=demo_auth_headers).json()
    assert dash_before["remaining_capacity"] == "375.00"

    # Reverse transaction -> 201 and restores capacity to $400.00
    rev1 = client.post(
        f"/v1/transactions/{tx1['id']}/reverse",
        headers={**demo_auth_headers, "Idempotency-Key": "rev-001"},
        json={"reason": "Entered by mistake"},
    )
    assert rev1.status_code == 201
    rev_body = rev1.json()
    assert rev_body["original_id"] == tx1["id"]
    assert rev_body["transaction"]["amount"] == "-25.00"

    # Replay reversal with same key -> identical response
    rev_replay = client.post(
        f"/v1/transactions/{tx1['id']}/reverse",
        headers={**demo_auth_headers, "Idempotency-Key": "rev-001"},
        json={"reason": "Entered by mistake"},
    )
    assert rev_replay.status_code == 201
    assert rev_replay.json()["reversal_id"] == rev_body["reversal_id"]

    # Second reversal with NEW key -> 409 ALREADY_REVERSED
    rev_dup = client.post(
        f"/v1/transactions/{tx1['id']}/reverse",
        headers={**demo_auth_headers, "Idempotency-Key": "rev-002"},
        json={"reason": "Duplicate reversal"},
    )
    assert rev_dup.status_code == 409
    assert rev_dup.json()["error"]["code"] == "ALREADY_REVERSED"

    dash_restored = client.get(
        f"/v1/dashboard?month={DEMO_MONTH}", headers=demo_auth_headers
    ).json()
    assert dash_restored["remaining_capacity"] == "400.00"


def test_ownership_isolation_between_users(
    client: TestClient,
    session_factory: sessionmaker[Session],
    demo_auth_headers: dict[str, str],
    other_auth_headers: dict[str, str],
) -> None:
    # Demo creates a transaction; Other must NOT be able to reverse it or use Demo's account.
    demo_tx = client.post(
        "/v1/transactions",
        headers={**demo_auth_headers, "Idempotency-Key": "own-demo-tx-1"},
        json={
            "type": "expense",
            "amount": "15.00",
            "currency": "USD",
            "category": "dining",
            "occurred_at": "2026-12-10T12:00:00Z",
        },
    ).json()

    other_rev = client.post(
        f"/v1/transactions/{demo_tx['id']}/reverse",
        headers={**other_auth_headers, "Idempotency-Key": "own-other-rev-1"},
        json={"reason": "Unauthorized attempt"},
    )
    assert other_rev.status_code == 404
    assert other_rev.json()["error"]["code"] == "RESOURCE_NOT_FOUND"

    # Other attempts to post into Demo's account_id -> 404 RESOURCE_NOT_FOUND
    with session_factory() as db:
        demo_user = db.scalar(select(User).where(User.email == DEMO_EMAIL))
        assert demo_user is not None
        demo_acct = db.scalar(select(Account).where(Account.user_id == demo_user.id))
        assert demo_acct is not None
        demo_account_id = demo_acct.id

    steal_acct = client.post(
        "/v1/transactions",
        headers={**other_auth_headers, "Idempotency-Key": "own-other-acct-1"},
        json={
            "type": "expense",
            "amount": "10.00",
            "currency": "USD",
            "category": "dining",
            "occurred_at": "2026-12-10T12:00:00Z",
            "account_id": demo_account_id,
        },
    )
    assert steal_acct.status_code == 404
    assert steal_acct.json()["error"]["code"] == "RESOURCE_NOT_FOUND"

    # Demo has a seeded order; Other cannot see it in list OR fetch it by ID.
    demo_orders = client.get("/v1/orders", headers=demo_auth_headers).json()["items"]
    assert len(demo_orders) == 1
    demo_order_id = demo_orders[0]["id"]

    other_orders = client.get("/v1/orders", headers=other_auth_headers).json()["items"]
    assert other_orders == []

    other_detail = client.get(f"/v1/orders/{demo_order_id}", headers=other_auth_headers)
    assert other_detail.status_code == 404
    assert other_detail.json()["error"]["code"] == "RESOURCE_NOT_FOUND"


def test_budgets_rules_orders_pagination_and_validation_errors(
    client: TestClient,
    demo_auth_headers: dict[str, str],
    other_auth_headers: dict[str, str],
) -> None:
    # GET /v1/budgets/2026-12 returns seeded plan; invalid month -> 422 INVALID_MONTH
    plan = client.get(f"/v1/budgets/{DEMO_MONTH}", headers=demo_auth_headers)
    assert plan.status_code == 200
    assert plan.json()["reserve_contribution"] == "200.00"

    bad_month = client.get("/v1/dashboard?month=2026-99", headers=demo_auth_headers)
    assert bad_month.status_code == 422
    assert bad_month.json()["error"]["code"] == "INVALID_MONTH"
    assert bad_month.json()["error"]["field"] == "month"

    # Invalid amount (negative or float) -> 422 INVALID_AMOUNT
    bad_amt = client.post(
        "/v1/transactions",
        headers={**demo_auth_headers, "Idempotency-Key": "bad-amt-1"},
        json={
            "type": "expense",
            "amount": "-5.00",
            "currency": "USD",
            "category": "dining",
            "occurred_at": "2026-12-10T12:00:00Z",
        },
    )
    assert bad_amt.status_code == 422
    assert bad_amt.json()["error"]["code"] == "INVALID_AMOUNT"
    assert bad_amt.json()["error"]["field"] == "amount"

    # PUT /v1/budgets/2027-01
    put_plan = client.put(
        "/v1/budgets/2027-01",
        headers=demo_auth_headers,
        json={
            "currency": "USD",
            "reserve_contribution": "250.00",
            "category_limits": [{"category": "groceries", "limit_amount": "450.00"}],
        },
    )
    assert put_plan.status_code == 200
    assert put_plan.json()["reserve_contribution"] == "250.00"

    # GET /v1/rules/dca returns 404 when unset (other user), 200 when set (demo user)
    unset_rule = client.get("/v1/rules/dca", headers=other_auth_headers)
    assert unset_rule.status_code == 404
    assert unset_rule.json()["error"]["code"] == "RESOURCE_NOT_FOUND"

    demo_rule = client.get("/v1/rules/dca", headers=demo_auth_headers)
    assert demo_rule.status_code == 200
    assert demo_rule.json()["symbol"] == "SPY"
    assert demo_rule.json()["next_due_at"] is not None

    # Disallowed symbol -> 422 INVALID_RULE
    bad_rule = client.put(
        "/v1/rules/dca",
        headers=other_auth_headers,
        json={
            "enabled": True,
            "amount": "50.00",
            "cap": "200.00",
            "symbol": "AAPL",
            "weekday": 1,
            "local_time": "10:00",
            "timezone": "UTC",
        },
    )
    assert bad_rule.status_code == 422
    assert bad_rule.json()["error"]["code"] == "INVALID_RULE"
    assert bad_rule.json()["error"]["field"] == "symbol"

    # Valid rule upsert for other user
    good_rule = client.put(
        "/v1/rules/dca",
        headers=other_auth_headers,
        json={
            "enabled": True,
            "amount": "50.00",
            "cap": "200.00",
            "symbol": "SPY",
            "weekday": 1,
            "local_time": "10:00",
            "timezone": "UTC",
        },
    )
    assert good_rule.status_code == 200
    assert good_rule.json()["amount"] == "50.00"
    assert good_rule.json()["next_due_at"] is not None

    # Transactions pagination
    page1 = client.get(
        f"/v1/transactions?month={DEMO_MONTH}&limit=2", headers=demo_auth_headers
    ).json()
    assert len(page1["items"]) == 2
    assert page1["next_cursor"] is not None
    page2 = client.get(
        f"/v1/transactions?month={DEMO_MONTH}&limit=2&cursor={page1['next_cursor']}",
        headers=demo_auth_headers,
    ).json()
    assert len(page2["items"]) == 1
    assert page2["next_cursor"] is None

    # Order detail includes chronological events
    orders = client.get("/v1/orders?status=FILLED", headers=demo_auth_headers).json()["items"]
    assert len(orders) == 1
    detail = client.get(f"/v1/orders/{orders[0]['id']}", headers=demo_auth_headers)
    assert detail.status_code == 200
    assert len(detail.json()["events"]) == 3
    assert detail.json()["events"][-1]["to_status"] == "FILLED"


def test_yearly_dashboard_overview_and_validation(
    client: TestClient,
    demo_auth_headers: dict[str, str],
) -> None:
    resp = client.get("/v1/dashboard/yearly?year=2026", headers=demo_auth_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["year"] == 2026
    assert body["currency"] == "USD"
    assert body["total_income"] == "3000.00"
    assert body["total_expenses"] == "1500.00"
    assert body["total_reserve"] == "200.00"
    assert body["total_paper_commitments"] == "100.00"
    assert body["total_remaining_capacity"] == "400.00"
    assert body["savings_rate_pct"] == "50.0"
    assert len(body["months"]) == 12
    dec = body["months"][11]
    assert dec["month"] == "2026-12"
    assert dec["has_activity"] is True
    assert dec["remaining_capacity"] == "400.00"
    assert body["months"][0]["has_activity"] is False
    assert len(body["top_categories"]) >= 2

    bad_year = client.get("/v1/dashboard/yearly?year=1999", headers=demo_auth_headers)
    assert bad_year.status_code == 422
    assert bad_year.json()["error"]["code"] == "INVALID_YEAR"
