# Cashflow to Paper Trading

**One Flutter app, one FastAPI backend, and one durable background worker** built around a core fintech reliability question:

> **When a broker accepts a paper order but the HTTP response gets lost, can the system recover without buying twice or charging the monthly budget twice?**

Users record manual USD income and expenses, see an explainable monthly paper-trading budget (seeded to **`$400.00`**), enable a weekly fixed-dollar DCA rule (default **`$50.00`** of **`SPY`**), and inspect a chronological audit timeline showing why every scheduled order succeeded, was skipped, recovered after a timeout, or escalated to **Needs review**.

---

## Architecture

FastAPI handles synchronous user actions (auth, ledger writes, budget plans, rule configuration, order reads). Celery Beat schedules periodic scans, and the Celery worker executes due rules and reconciles uncertain submissions. PostgreSQL is the single source of truth for both financial records and execution state; Redis delivers job notifications, while periodic PostgreSQL scans guarantee progress even after queue interruptions.

```mermaid
flowchart TD
    Mobile["Flutter Mobile App (Riverpod, GoRouter, Dio)"]
    API["FastAPI Backend (/v1 REST API, Auth, Ledger, Budget)"]
    PG[("PostgreSQL 16 (Ledger, Plans, Order Intents, Audit Events, Request Keys)")]
    Redis[("Redis 7 (Celery Broker & Task Queue)")]
    Beat["Celery Beat (Single Scheduler Instance)"]
    Worker["Celery Worker (Due-Rule Runner & Reconciler)"]
    BrokerIF["Broker Interface (Eligibility, Submit, Lookup by client_order_id)"]
    Fake["Fake Broker (Durable fake_broker_orders + Fault Injection)"]
    Alpaca["Alpaca Paper API (https://paper-api.alpaca.markets)"]

    Mobile -->|"HTTPS JSON + Bearer JWT + Idempotency-Key"| API
    API -->|"ACID Transactions & Row Locks"| PG
    API -.->|"Optional Task Dispatch"| Redis
    Beat -->|"Periodic Due & Reconcile Scans"| Redis
    Redis -->|"Task Delivery"| Worker
    Worker -->|"Atomic Claims, Reservations & Events"| PG
    Worker -->|"Submit / Reconcile"| BrokerIF
    BrokerIF -->|"BROKER_MODE=fake (Default)"| Fake
    BrokerIF -->|"BROKER_MODE=alpaca (Paper Only)"| Alpaca
    Fake -->|"Independent Durable Records"| PG
```

---

## Budget Formula & The `$400.00` Breakdown

Budget math lives in a pure, framework-free module (`backend/app/budget.py`) using Python `Decimal` and PostgreSQL `NUMERIC(14, 2)` with explicit `ROUND_HALF_UP` cent rounding.

```text
remaining_capacity = max(0,
    posted_income
  - net_expenses
  - remaining_allowances
  - reserve_contribution
  - paper_commitments
)

remaining_allowance(category) = max(0, category_limit - net_category_spending)
paper_commitments             = filled_spending + outstanding_reservations
```

### Seeded `$400.00` Example

Running `python -m app.cli seed` initializes a demo user with a transparent monthly breakdown:

| Component | Amount (USD) | Notes |
| --- | ---: | --- |
| Posted Income | `$3,000.00` | Monthly salary entries |
| `−` Net Posted Expenses | `−$1,500.00` | Posted expenses net of any reversals |
| `−` Remaining Category Allowances | `−$800.00` | Unspent room across budgeted categories |
| `−` Monthly Reserve Contribution | `−$200.00` | This month's emergency-fund allocation |
| `−` Paper Commitments | `−$100.00` | Prior filled paper buys + open reservations |
| **Remaining Paper Budget** | **`$400.00`** | **Available for new scheduled DCA orders** |

### Why Budgeted vs. Unbudgeted Spending Matters

- **Budgeted purchase:** Suppose **Groceries** has `$100.00` of allowance remaining. Recording a `$10.00` grocery expense increases `net_expenses` by `$10.00` and reduces `remaining_allowances` from `$100.00` to `$90.00`. The two cancel out, so **`remaining_capacity` stays `$400.00`**—planned spending is never double-counted.
- **Unbudgeted purchase:** Recording a `$10.00` expense in a category with `$0.00` remaining allowance increases `net_expenses` by `$10.00` without lowering `remaining_allowances`, so **`remaining_capacity` drops to `$390.00`**.
- **Reversals:** Ledger rows are append-only. Reversing a transaction inserts a linked reversal entry (at most one per original entry) applied to the original budget month and category, restoring exact totals.

---

## Order State Machine & Core Invariants

An **order intent** (`execution_orders`) is persisted *before* any outbound broker call. Every transition appends an audit record to `order_events` in the same database commit.

| Current State | Trigger / Event | Next State & Budget Effect |
| --- | --- | --- |
| Due occurrence | Plan missing, rule disabled, cap exceeded, or budget too low | `SKIPPED` — record reason code (`PLAN_MISSING`, `BUDGET_LOW`, `CAP_EXCEEDED`); `$0` reserved |
| Due occurrence | Budget and cap checks pass | `QUEUED` — insert unique intent & reserve `$50.00` atomically |
| `QUEUED` | Broker reports market closed | `WAITING_MARKET` — keep reservation; check at next session |
| `QUEUED` / `WAITING_MARKET` | Rule disabled, window expired, or broker buying power insufficient before dispatch | `SKIPPED` or `EXPIRED` — release reservation |
| `QUEUED` / `WAITING_MARKET` | Eligible worker claims order | `SUBMITTING` — commit claim lease & stable `client_order_id` *before* broker HTTP call |
| `SUBMITTING` | Broker acknowledges or reports fill | `SUBMITTED`, `PARTIAL`, or `FILLED` based on confirmed broker evidence |
| `SUBMITTING` | Timeout or worker crash after claim | `UNKNOWN` — **retain reservation**; schedule lookup by `client_order_id` |
| `UNKNOWN` | Broker lookup finds the order | Adopt confirmed broker state (`SUBMITTED`, `PARTIAL`, `FILLED`, `CANCELED`, `EXPIRED`, `REJECTED`) |
| `UNKNOWN` | Lookup remains inconclusive after `RECONCILE_MAX_ATTEMPTS` (default `5`) | `REVIEW` ("Needs review") — **retain reservation**, stop automated submission, surface reason |
| `SUBMITTED` / `PARTIAL` | Broker reports terminal outcome | `FILLED`, `CANCELED`, `EXPIRED`, or `REJECTED` — apply incremental fills & release unused reservation |

### Four Invariants Enforced by Database Constraints & Tests

1. **One occurrence → one intent:** PostgreSQL enforces `UNIQUE (occurrence_key)` and `UNIQUE (client_order_id)`. Overlapping Beat scans or worker restarts resolve to the exact same row.
2. **Concurrent work cannot spend the same capacity twice:** Capacity-mutating writes and order reservations lock the user's `monthly_plans` row (`SELECT ... FOR UPDATE`), recalculate capacity, and reserve funds inside one ACID transaction.
3. **Repeated fill updates cannot charge twice:** Fill updates apply only the delta above previously confirmed cumulative fills. A `$50.00` reservation with a `$20.00` partial fill replayed twice still has `$20.00` filled and `$30.00` open; subsequent cancellation releases exactly `$30.00`, leaving `$380.00` remaining from `$400.00`.
4. **An ambiguous submission keeps its reservation:** A timeout changes what the app *knows*, not what the broker *did*. Until broker evidence proves rejection or cancellation, the `$50.00` reservation stays locked and automated resubmission is prohibited.

---

## Quickstart

### Prerequisites

- Docker & Docker Compose v2
- Flutter SDK (`>=3.3.0 <4.0.0`) for running the mobile app locally

### 1. Configure Environment

```bash
cp .env.example .env
```

The default `.env.example` runs in `BROKER_MODE=fake` with safe local PostgreSQL/Redis credentials and `ALLOWED_SYMBOL=SPY`.

### 2. Start the Backend Stack

```bash
docker compose up -d --build
```

This starts:
- `postgres` (`postgres:16-alpine`, port `5432`)
- `redis` (`redis:7-alpine`, port `6379`)
- `migrate` (one-shot `alembic upgrade head`)
- `api` (FastAPI on `http://localhost:8000`)
- `worker` (Celery worker)
- `scheduler` (single Celery Beat instance)

Verify API readiness (database connectivity + applied Alembic revision):

```bash
curl http://localhost:8000/ready
```

### 3. Seed the `$400.00` Demo Dataset

```bash
docker compose exec api python -m app.cli seed
```

This idempotently creates the seeded demo account (`demo@cashflow.local` / `demo1234`, budget month `2026-12`, timezone `Asia/Singapore`) with the `$400.00` dashboard breakdown and a weekly `$50.00` `SPY` DCA rule (Wednesdays at `09:30 Asia/Singapore`).

### 4. Run the Flutter App

Point the mobile client to your local API via `--dart-define`:

```bash
cd mobile
flutter pub get

# Android Emulator (reaches host localhost via 10.0.2.2)
flutter run --dart-define=API_BASE_URL=http://10.0.2.2:8000

# iOS Simulator / Desktop / Web
flutter run --dart-define=API_BASE_URL=http://localhost:8000
```

> Flutter receives **only** `API_BASE_URL`. Broker credentials never leave the backend.

#### Local Android & Flutter Troubleshooting

- **Multiple Flutter SDKs on `PATH` (`Unresolved reference 'fileMode'` under Gradle 9.x):** If an older Flutter SDK (e.g. `3.32.x` in `Downloads`) sits ahead of your current Flutter SDK (`3.50+`) on `PATH`, Gradle 9.x will fail compiling the older plugin. Keep only one Flutter SDK on `PATH`, reopen/refresh your terminal so `where.exe flutter` resolves to it, stop stale Gradle daemons (`.\android\gradlew.bat --stop`), then run `flutter clean && flutter pub get`.
- **Android emulator shows `offline` / "No supported devices connected":** `flutter emulators --launch <id>` returns before Android finishes booting. Wait until `adb devices` changes `emulator-5554` from `offline` to `device` before running `flutter run -d emulator-5554 ...` (if stuck `offline`, run `adb kill-server && adb start-server` or Cold Boot the AVD from Android Studio Device Manager).
- **Local HTTP (`http://10.0.2.2:8000`) on Android 9+:** Ensure `mobile/android/app/src/debug/AndroidManifest.xml` includes `<application android:usesCleartextTraffic="true" />` for local debug builds.
- **Generating platform folders:** If you regenerate `android/` or `ios/` via `flutter create . --platforms=android,ios --project-name cashflow_paper_mobile` inside `mobile/`, delete any default `mobile/test/widget_test.dart` if created (our root widget is `CashflowApp`).

---

## Step-by-Step Demo Walkthrough

All four core release scenarios can be reproduced deterministically in `BROKER_MODE=fake`.

### Scenario 1: Normal `$50.00` Purchase (`$400.00` → `$350.00`)

1. Sign in on the Flutter app (`demo@cashflow.local`) and confirm the Dashboard shows **`$400.00`** remaining paper budget (`$3,000.00 − $1,500.00 − $800.00 − $200.00 − $100.00`).
2. Verify the weekly `$50.00` `SPY` rule is enabled on the **Rule** tab (or via `GET /v1/rules/dca`).
3. Trigger due-rule execution using the same entrypoint invoked by the worker (pinning `--now` inside the seeded `2026-12` Wednesday window so the demo works deterministically on any date):
   ```bash
   docker compose exec api python -m app.cli run-due --now 2026-12-09T02:00:00Z
   ```
4. Refresh the **Orders** and **Dashboard** tabs:
   - One `SPY` order transitions `QUEUED` → `SUBMITTING` → `FILLED` for `$50.00`.
   - Paper commitments rise from `$100.00` to `$150.00`, and **Remaining Paper Budget** updates to **`$350.00`**.
5. Re-run `docker compose exec api python -m app.cli run-due --now 2026-12-09T02:00:00Z` for the same occurrence to confirm idempotency: no second order intent is created and remaining capacity stays **`$350.00`**.

### Scenario 2: Duplicate Mobile Retry & Transaction Reversal

1. **Identical retry (idempotent replay):** Submit an expense twice with the exact same `Idempotency-Key` header (the Flutter Ledger screen generates a UUID before the first attempt and retains it across retries):
   ```bash
   # Obtain an access token first via POST /v1/auth/login
   curl -X POST http://localhost:8000/v1/transactions \
     -H "Authorization: Bearer $ACCESS_TOKEN" \
     -H "Content-Type: application/json" \
     -H "Idempotency-Key: demo-retry-key-001" \
     -d '{"type":"expense","amount":"25.00","currency":"USD","category":"Dining","occurred_at":"2026-12-10T12:00:00Z","note":"Lunch"}'
   ```
   Sending the identical request again returns the original `201` payload and creates **only one** ledger row.
2. **Changed payload conflict:** Reusing `demo-retry-key-001` with `"amount": "30.00"` returns `409 IDEMPOTENCY_CONFLICT` with a traceable `request_id`.
3. **Transaction reversal:** Tap **Reverse** on the entry in the Ledger tab (or call `POST /v1/transactions/{id}/reverse` with a fresh `Idempotency-Key` and `reason`). A linked reversal entry is appended and the dashboard totals immediately restore. Attempting a second reversal with a new key returns `409 ALREADY_REVERSED`.

### Scenario 3: Lost Broker Response Timeout → Worker Restart → Reconciliation

This demonstrates the flagship recovery path: the fake broker commits the order durably in `fake_broker_orders`, then drops the HTTP reply to simulate a mid-flight network timeout.

1. Run the timeout fault-injection demo:
   ```bash
   docker compose exec api python -m app.cli demo-timeout
   ```
   - The system creates **1** order intent (`execution_orders`) with a durable `client_order_id` and reserves `$50.00`.
   - The fake broker persists **1** confirmed order in `fake_broker_orders`, then raises a timeout before returning the response.
   - The order transitions to `UNKNOWN` while retaining its `$50.00` reservation.
2. Restart the background worker container to prove recovery survives process death:
   ```bash
   docker compose restart worker
   ```
3. Run reconciliation (or wait for the periodic Beat reconcile scan):
   ```bash
   docker compose exec api python -m app.cli reconcile
   ```
4. Inspect the **Orders** detail screen and **Dashboard**:
   - The worker looks up the original `client_order_id` in the fake broker, finds the accepted order, and transitions `UNKNOWN` → `FILLED` (recording every hop in `order_events`).
   - Result verified: **1 order intent, 1 broker order, and 1 `$50.00` budget charge**—zero double buys.

### Scenario 4: Unresolved Lookup → `REVIEW` ("Needs review") Retaining Reservation

1. When a submission outcome is ambiguous (recorded as `SUBMISSION_UNKNOWN` upon entering `UNKNOWN`) and cannot be confirmed by the broker (e.g., persistent broker lookup errors or missing broker record across `RECONCILE_MAX_ATTEMPTS=5` attempts), each failed lookup increments `attempt_count` and logs an audit event.
2. Once `attempt_count` reaches `RECONCILE_MAX_ATTEMPTS`:
   - The order transitions from `UNKNOWN` to **`REVIEW`** with reason code `RECONCILE_EXHAUSTED` (preserving the prior `SUBMISSION_UNKNOWN` audit event in `order_events`).
   - The **`$50.00` reservation remains locked** (it is *not* prematurely released) and automated submission halts for that occurrence.
   - The Flutter **Orders** screen renders a high-contrast **"Needs review"** badge, explains that `$50.00` remains reserved pending verification, and displays the full `order_events` timeline with `client_order_id` and correlation IDs.

---

## Testing

### Backend Tests (Local or Inside Container)

Run the deterministic suite against PostgreSQL 16 (no external secrets required):

```bash
cd backend
export TEST_DATABASE_URL="postgresql+psycopg://app:local_dev@127.0.0.1:5432/cashflow"
alembic upgrade head
ruff check .

# Pure unit tests (zero DB/FastAPI/Celery imports)
pytest -v tests/test_budget.py tests/test_schedule.py

# API contracts, auth isolation, idempotency replay & reversals
pytest -v tests/test_api.py

# Execution state machine, partial fills & timeout recovery
pytest -v tests/test_execution.py

# Real PostgreSQL row-locking & concurrent worker race tests
pytest -v tests/test_concurrency.py

# Fake broker adapter tests (Alpaca smoke test is skipped unless opted in)
pytest -v tests/test_brokers.py
```

### Opt-In Alpaca Paper Trading Smoke Test

The external Alpaca Paper smoke test is excluded from deterministic CI and only runs when explicitly enabled with server-side paper credentials. The settings validator strictly enforces `ALPACA_PAPER_BASE_URL=https://paper-api.alpaca.markets` and rejects live trading hosts.

```bash
export BROKER_MODE=alpaca
export ALPACA_PAPER_KEY_ID="your-paper-key-id"
export ALPACA_PAPER_SECRET="your-paper-secret"
export ALPACA_PAPER_BASE_URL="https://paper-api.alpaca.markets"
export RUN_ALPACA_SMOKE=1

pytest -v -m alpaca_smoke tests/test_brokers.py
```

### Flutter Tests

```bash
cd mobile
flutter pub get
flutter analyze
flutter test

# Seeded end-to-end integration test (requires running backend + emulator/device)
flutter test integration_test/demo.dart --dart-define=API_BASE_URL=http://10.0.2.2:8000
```

---

## Architecture Decision Record (ADR-001)

### Title: Durable Order Intents + `client_order_id` Lookup to Prevent Double Buys

- **Status:** Accepted
- **Context:** Scheduled paper orders cross a network boundary between our worker and an external broker API. Network timeouts, load-balancer resets, or worker crashes occurring *after* the broker receives an order but *before* our worker commits the response leave the submission outcome ambiguous. Naive retry logic ("HTTP failed → submit again") causes duplicate orders and double-charges the user's monthly budget.
- **Decision:**
  1. Persist an **order intent** (`execution_orders`) with a unique `occurrence_key` and deterministic `client_order_id` **and** atomically reserve the monthly budget capacity *before* making any broker call.
  2. Claim execution in a short database transaction (`QUEUED`/`WAITING_MARKET` → `SUBMITTING`) with an expiring lease (`claim_expires_at`), commit the claim, and only then issue the outbound broker request carrying `client_order_id`.
  3. On timeout, crash, or expired `SUBMITTING` lease, transition to `UNKNOWN` while **retaining the budget reservation**. Never re-submit a fresh buy on ambiguity.
  4. Reconcile `UNKNOWN` orders by querying the broker using the exact `client_order_id` (supported natively by both our durable `fake_broker_orders` table and Alpaca's `GET /v2/orders:by_client_order_id`).
  5. Bound reconciliation attempts (`RECONCILE_MAX_ATTEMPTS`). If broker evidence remains inconclusive, escalate to `REVIEW` ("Needs review"), preserve the reservation, and stop automated retries.
- **Alternatives Considered:**
  - *Direct submit without pre-committed intent:* Cannot distinguish "never sent" from "sent and lost reply"; worker crashes lose all record of the attempt.
  - *Re-submit on timeout:* Guaranteed duplicate fills whenever the broker accepted the first request.
  - *Release reservation on `UNKNOWN`/`REVIEW`:* Risks over-allocating monthly budget if the broker actually filled the order.
- **Consequences:**
  - **Pros:** Guarantees at-most-one broker order per weekly occurrence, protects budget invariants under crashes and concurrent workers, and gives users an auditable `order_events` timeline.
  - **Trade-offs:** Requires a bounded reconciliation loop and explicit `REVIEW` state handling in the UI so users understand why reserved funds are temporarily held during unresolved broker outages.

---

## Operations & Observability Signals

For private paper deployments, monitor three operational signals alongside `GET /ready`:
1. **Scheduler heartbeat:** Confirms the single Celery Beat instance is actively enqueuing due-rule and reconciliation scans.
2. **Oldest unresolved order:** Tracks age of any `SUBMITTING` or `UNKNOWN` order to detect stalled broker lookups early.
3. **Time since last successful reconciliation:** Alerts if reconciliation stops making progress due to Redis, worker, or broker outages.

---

## Repository Layout

```text
.
├── README.md                     Architecture, setup, demo walkthrough & ADR
├── .env.example                  Minimum environment contract & local defaults
├── .gitignore                    Python, Flutter, secrets & runtime ignores
├── compose.yaml                  PostgreSQL, Redis, migrate, API, worker & Beat
├── .github/workflows/ci.yml      Backend (PG + Redis) & Flutter CI pipelines
├── backend/                      FastAPI API, SQLAlchemy models, Alembic, Celery & tests
└── mobile/                       Flutter app (Riverpod, GoRouter, Dio) & widget/E2E tests
```
