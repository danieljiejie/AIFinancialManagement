**One Flutter app, one Python backend, and one background worker**. The API and worker share the same business logic and PostgreSQL database. That keeps the project manageable for one developer and gives you a clear engineering problem to demonstrate on your résumé: **when a broker accepts an order but the response gets lost, can your system recover without buying twice or charging the budget twice?**

The design below assumes an Android-first Flutter demo, USD, manual transactions, one weekly fixed-dollar purchase rule per user, and a single eligible ETF. It is an implementation proposal. The earlier workspace directory was unavailable when I tried to save the companion file, so the blueprint is included here in full.

# 1. Goal and release acceptance criteria

Build the first release around one user story:

> I can record my spending, see how much of this month’s budget is available for simulated investing, enable a weekly $50 purchase, and see what happened to each scheduled order.

| Goal                         | The release passes when…                                                                                                                                               |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Explain the budget           | The dashboard shows the inputs behind a **$400** available balance. A user can trace each input to a transaction, spending plan, reserve contribution, or paper order. |
| Record spending reliably     | Submitting the same expense twice after a mobile timeout creates one ledger entry. Reversing it restores the expected totals.                                          |
| Execute one occurrence       | Running two workers for the same scheduled $50 purchase produces one order intent, one fake-broker order, and **$350** remaining capacity.                             |
| Recover from a lost response | The fake broker accepts the order and drops the reply. After a worker restart, the app finds the original order and shows its confirmed status.                        |
| Explain an unresolved result | If lookup remains inconclusive, the timeline shows “Needs review,” the $50 stays reserved, and automated submission stops for that occurrence.                         |
| Demonstrate the project      | A reviewer can start the backend, load synthetic data, run the Flutter app, and reproduce the successful purchase and timeout scenarios using the README.              |

# 2. Basic architecture
![[mermaid-diagram.png]]

**FastAPI** handles actions where the user needs an immediate answer, such as posting an expense or changing a rule. **The worker** handles actions that can outlive a request, such as waiting for market hours or checking an uncertain order. **PostgreSQL** stores both the user’s financial records and the worker’s progress. Redis carries job notifications. A periodic database scan lets the worker find due or unfinished work after a queue interruption.

Use **one broker interface with two implementations**. The fake broker makes failures repeatable during development and interviews. The Alpaca adapter demonstrates an external integration. Give the fake broker its own durable order records so restarting the worker actually tests recovery.

# 3. Repository structure and file responsibilities

Create files as their milestone begins. This is the target layout for the first release. Generated Flutter platform folders and standard Python package markers are omitted.

cashflow-paper/
├── README.md                       Setup, architecture, seed data and demo walkthrough
├── .env.example                    Variable names and safe local defaults
├── .gitignore                      Exclude secrets, local config and build output
├── compose.yaml                    Local API, worker, scheduler, PostgreSQL and Redis
├── .github/workflows/ci.yml         Backend, database and Flutter checks
│
├── backend/
│   ├── pyproject.toml              Python dependencies, lint and test configuration
│   ├── Dockerfile                  One image reused by API, worker and scheduler
│   ├── alembic.ini                 Database migration configuration
│   ├── migrations/
│   │   ├── env.py                  Connect Alembic to the database and model metadata
│   │   └── versions/0001_init.py   Initial tables, indexes and constraints
│   ├── app/
│   │   ├── main.py                 Construct FastAPI, register routes and error handlers
│   │   ├── settings.py             Validate config, secrets and allowed broker mode
│   │   ├── db.py                   Database sessions and transaction boundaries
│   │   ├── models.py               Database tables, relationships and constraints
│   │   ├── schemas.py              Request, response and error models
│   │   ├── auth.py                 Password verification and token lifecycle
│   │   ├── routes/
│   │   │   ├── auth.py             Login, refresh and logout endpoints
│   │   │   ├── cashflow.py         Transactions, reversals, plans and dashboard
│   │   │   └── trading.py          Weekly rule, order history and order detail
│   │   ├── ledger.py               Idempotent transaction writes and reversals
│   │   ├── budget.py               Pure budget calculation and its breakdown
│   │   ├── schedule.py             Resolve weekly due times and occurrence identity
│   │   ├── execution.py            Reserve funds, claim orders and apply transitions
│   │   ├── brokers/
│   │   │   ├── base.py             Contract for eligibility, submit and lookup
│   │   │   ├── fake.py             Durable simulated broker and fault injection
│   │   │   └── alpaca.py           Translate paper API requests, responses and errors
│   │   ├── jobs.py                 Celery tasks for due work and reconciliation
│   │   └── cli.py                  Seed data and invoke the normal worker entry points
│   └── tests/
│       ├── test_budget.py          Calculation examples and rounding boundaries
│       ├── test_api.py             Contracts, ownership, replay and validation
│       ├── test_schedule.py        Calendar, timezone and missed-run behavior
│       ├── test_execution.py       State transitions, partial fills and recovery
│       ├── test_concurrency.py     Competing transactions in real PostgreSQL
│       └── test_brokers.py         Adapter behavior and opt-in Alpaca smoke test
│
└── mobile/
    ├── pubspec.yaml                Flutter dependencies and assets
    ├── lib/
    │   ├── main.dart               App and session initialization
    │   ├── router.dart             Routes and sign-in redirects
    │   ├── api.dart                HTTP calls, token refresh and typed errors
    │   ├── session.dart            Secure token storage and sign-out
    │   ├── models.dart             Parse ledger, dashboard, rule and order data
    │   ├── providers.dart          Riverpod state, mutations and refresh behavior
    │   └── screens/
    │       ├── sign_in.dart        Authenticate the demo user
    │       ├── dashboard.dart      Budget breakdown and spending-plan settings
    │       ├── ledger.dart         List, add and reverse entries
    │       ├── rule.dart           Configure the weekly purchase
    │       └── orders.dart         Order list, status, reasons and event timeline
    ├── test/dashboard_test.dart    Loading, error, empty and populated states
    └── integration_test/demo.dart  Seeded end-to-end user journey

One boundary is worth enforcing from day one: **`budget.py` accepts values and returns a breakdown.** It has no dependency on FastAPI, Celery, Flutter, or the broker. That lets you test the most user-visible number before building any infrastructure.

# 4. Data model and ground rules

|Table|Responsibility|Important constraint|
|---|---|---|
|`users`, `refresh_sessions`|Identity, timezone and revocable sessions|Unique normalized email|
|`accounts`, `transactions`|Manual wallet and append-only income, expenses and corrections|One full reversal per original entry|
|`monthly_plans`, `category_limits`|Reserve contribution and spending allowances|One plan per user/month and one limit per plan/category|
|`investment_rules`|Weekly amount, symbol, schedule, cap and enabled flag|One DCA rule per user in the MVP|
|`execution_orders`|One intended purchase, its reservation and broker outcome|Unique occurrence key and unique client order ID|
|`order_events`|Chronological record of order transitions and reasons|Append events in the same commit as state changes|
|`request_keys`|Replay results for mobile writes|Unique owner, operation and request key|
|`fake_broker_orders`|Independent simulated broker records|Unique client order ID, committed before an injected timeout|

**Ground rules**

1. **Money and precision.** Accept USD cash amounts as decimal strings such as `"12.40"`. Calculate using Python `Decimal` and store exact decimals in PostgreSQL. Define separate precision for share quantities and broker fill prices.
2. **Ownership.** Derive the user from the authenticated session. Scope every read and write by that owner. A user-supplied account or order ID must still pass an ownership check.
3. **Corrections.** Append a reversal linked to the original entry. For this MVP, assign the correction to the original budget month and show when the correction was recorded.
4. **Time.** Store UTC timestamps and an IANA timezone such as `Asia/Singapore`. Compute the budget month in the user’s timezone. Give each weekly rule occurrence a stable identity that survives delayed execution.
5. **Atomic writes.** Commit an order reservation, order row, and initial audit event together. Use a short database transaction to claim work, commit it, then contact the broker.
6. **Paper-only operation.** Start in fake mode. Keep Alpaca paper credentials on the backend, validate the configured broker host, and use synthetic data for the public demo.

### Budget invariant

```
remaining capacity = max(0,
    posted income
  − net posted expenses
  − remaining category allowances
  − this month’s reserve contribution
  − paper commitments
)

remaining allowance for a category = max(0, category limit − net category spending)
paper commitments = filled spending + outstanding reservations
```

The subtle test is a grocery purchase. If groceries have **$100 of allowance remaining**, recording a **$10 grocery expense** increases posted expenses by $10 and reduces the remaining allowance to $90. Available investing capacity stays the same. An **unbudgeted** $10 expense reduces capacity by $10. This distinction prevents the app from counting planned spending twice.

# 5. API contract

Use `/v1`, JSON, Bearer access tokens, ISO timestamps, and decimal strings for money. Seed the initial demo users through the CLI. For list endpoints, accept `cursor` and `limit` and return `{ "items": [...], "next_cursor": null }`.

|Endpoint|Request|Success|
|---|---|---|
|`POST /auth/login`|`email`, `password`|`200` access token, refresh token, expiry|
|`POST /auth/refresh`|`refresh_token`|`200` rotated token pair|
|`POST /auth/logout`|`refresh_token`|`204` session revoked|
|`POST /transactions`|`Idempotency-Key` header, `type`, `amount`, `currency`, `category`, `occurred_at`|`201` normalized entry and ID|
|`GET /transactions`|`month`, optional pagination|`200` entries|
|`POST /transactions/{id}/reverse`|`Idempotency-Key` header, `reason`|`201` reversal ID and original ID|
|`PUT /budgets/{month}`|`reserve_contribution`, `category_limits`, `currency`|`200` complete saved plan|
|`GET /dashboard?month=YYYY-MM`|Authenticated request|`200` calculation inputs and remaining capacity|
|`GET /rules/dca`|Authenticated request|`200` rule, or `404` if unset|
|`PUT /rules/dca`|`enabled`, `amount`, `cap`, `symbol`, `weekday`, `local_time`, `timezone`|`200` saved rule and next due time|
|`GET /orders`|Optional `status` and pagination|`200` order summaries|
|`GET /orders/{id}`|Authenticated request|`200` amounts, status, reason and chronological events|

**Example dashboard response**

```
{
  "month": "2026-12",
  "currency": "USD",
  "posted_income": "3000.00",
  "net_expenses": "1500.00",
  "remaining_allowances": "800.00",
  "reserve_contribution": "200.00",
  "paper_commitments": "100.00",
  "remaining_capacity": "400.00"
}
```

For a mobile write, generate the request key **before the first attempt** and retain it across retries. The backend stores the key, normalized request hash, and original result in the same transaction as the write. An identical replay receives the original result. Reusing the key with different input receives `409 IDEMPOTENCY_CONFLICT`.

# 6. Order state machine and invariants

An **order intent** is the database record that says “this weekly occurrence intends to buy $50.” It exists before the broker receives anything. That distinction lets the system track what it intended, what it sent, and what it can confirm.

|Current state|Event|Next state and effect|
|---|---|---|
|Due occurrence|Plan missing, rule disabled, or budget too low|`SKIPPED`. Record the reason.|
|Due occurrence|Budget and cap pass|`QUEUED`. Create the unique intent and reserve the amount atomically.|
|`QUEUED`|Market closed|`WAITING_MARKET`. Schedule a check at the next eligible session.|
|`QUEUED` or `WAITING_MARKET`|Rule disabled, window expired, or buying power insufficient before dispatch|`SKIPPED` or `EXPIRED`. Release the reservation.|
|`QUEUED` or `WAITING_MARKET`|Eligible worker claims order|`SUBMITTING`. Persist the claim and client order ID before the outbound call.|
|`SUBMITTING`|Broker acknowledges or reports a fill|`SUBMITTED`, `PARTIAL`, or `FILLED` according to broker evidence.|
|`SUBMITTING`|Timeout or worker disappears after claiming|`UNKNOWN`. Retain the reservation and look up the same client order ID.|
|`UNKNOWN`|Lookup finds the order|Adopt the confirmed broker state and record the event.|
|`UNKNOWN`|Bounded lookup attempts remain inconclusive|`REVIEW`. Retain the reservation and expose the reason.|
|`SUBMITTED` or `PARTIAL`|Broker reports a terminal outcome|`FILLED`, `CANCELED`, `EXPIRED`, or `REJECTED`. Apply confirmed fills and release the unused reservation.|

Alpaca provides lookup by client order ID. Use that capability to reconcile uncertain submissions. **One unsuccessful lookup is insufficient evidence to submit another buy.** Verify the adapter’s status mapping and retry behavior against the pinned SDK during integration. [Alpaca order lookup](https://docs.alpaca.markets/us/reference/getorderbyclientorderid) · [Alpaca order lifecycle](https://docs.alpaca.markets/us/docs/orders-at-alpaca)

**Four invariants to encode as tests**

- **One occurrence → one intent.** Enforce uniqueness in PostgreSQL. A worker restart or repeated schedule scan must resolve to the same row.
- **Concurrent work cannot spend the same capacity twice.** Lock the relevant user/month plan row, recalculate capacity, and reserve within one transaction. Apply the same locking discipline to other capacity-changing writes.
- **Repeated fill updates cannot charge twice.** Apply the difference from the previously confirmed cumulative fill. A $50 reservation with $20 filled has $30 outstanding. Cancellation then releases $30.
- **An ambiguous submission keeps its reservation.** A timeout changes what the application knows. It does not establish that the broker rejected the order.

# 7. Error codes and failure handling

Use stable codes for client logic and readable messages for people. Return a `request_id` so the UI and backend logs can identify the same request.

```
{
  "error": {
    "code": "IDEMPOTENCY_CONFLICT",
    "message": "This request key was already used with different input.",
    "request_id": "req_123"
  }
}
```

|Failure|Code or status|Expected behavior|
|---|---|---|
|Expired access token|`401 AUTH_REQUIRED`|Flutter attempts one refresh, then prompts for sign-in if needed.|
|Missing or inaccessible record|`404 RESOURCE_NOT_FOUND`|Show a missing record without revealing another user’s data.|
|Replay with changed input|`409 IDEMPOTENCY_CONFLICT`|Preserve the original result and surface the conflict.|
|Second reversal with a new key|`409 ALREADY_REVERSED`|Reload the original entry and its reversal.|
|Invalid amount, rule, or month|`422 INVALID_AMOUNT`, `INVALID_RULE`, `INVALID_MONTH`|Return the invalid field so the form can highlight it.|
|Database unavailable|`503 STORAGE_UNAVAILABLE`|Retry the same write using its original request key.|
|Rule fails a business check|`PLAN_MISSING`, `BUDGET_LOW`, `CAP_EXCEEDED`, `BUYING_POWER_LOW`|Record a skipped occurrence and show the reason in order history.|
|Redis or worker unavailable|Scheduler lag|The ledger API can continue while PostgreSQL is healthy. Scan due and unfinished work after recovery.|
|Broker throttles a lookup|`BROKER_THROTTLED`|Back off and retain the current order state.|
|Submission outcome unknown|`SUBMISSION_UNKNOWN`|Look up the existing order ID and escalate unresolved cases to `REVIEW`.|

A skipped scheduled order belongs in **order history**. The earlier API request that successfully saved the user’s rule should remain successful.

# 8. Testing plan

|Layer|What to prove|Concrete test|
|---|---|---|
|Pure unit|Budget and calendar policies|Seed `$400`, post a budgeted expense, then an unbudgeted expense. Verify both breakdowns. Test a month boundary in the configured timezone.|
|API contract|Validation, authorization and replay|Reuse an expense key with identical and changed payloads. Attempt to read and reverse another user’s entry.|
|Database integration|Constraints and atomicity|Use independent PostgreSQL sessions to race two claims and two reservations. Check final rows and amounts.|
|Worker recovery|Crashes between database and broker steps|Commit the fake broker order, drop the response, restart the worker, then reconcile. Assert one external order.|
|State machine|Partial and out-of-order updates|Apply a $20 partial fill twice, then cancel. Assert `$20` spent, `$0` reserved, and `$380` remaining from the original `$400`.|
|Flutter widget|Meaningful UI states|Render loading, empty, successful, skipped and needs-review states. Verify the screen explains the user’s next action where applicable.|
|End-to-end|Normal user journey|Sign in, record an expense, enable a rule, run the worker, and inspect the timeline.|
|Private integration|The adapter works against Alpaca Paper|Submit one eligible paper order and retrieve it by client order ID. Record the observed status with credentials redacted.|

Run unit, API, PostgreSQL integration, and Flutter checks in CI. Keep the external paper smoke test explicitly enabled and separate from deterministic CI. The most valuable regression test is the **timeout after broker acceptance** because an ordinary successful API response cannot exercise that failure.

# 9. Environment and infrastructure blueprint

|Environment|Components|Completion check|
|---|---|---|
|Local|Docker Compose runs PostgreSQL, Redis, API, worker, and one Beat scheduler. Flutter runs on the host or Android emulator. Fake broker is the default.|A fresh checkout can migrate, seed, and reproduce both demo scenarios.|
|CI|Disposable PostgreSQL and Redis, synthetic users, fixed clock, fake broker, and pinned dependency versions.|Migrations apply to an empty database. Backend and Flutter tests pass without provider secrets.|
|Private paper demo|HTTPS API, private database and Redis, one scheduler, server-side Alpaca paper credentials, and one authorized demo user.|Readiness passes, a paper order can be looked up, and logs expose its correlation ID without secrets.|

**Minimum environment contract**

```
APP_ENV=local
BROKER_MODE=fake
DATABASE_URL=postgresql+psycopg://app:local_dev@postgres:5432/cashflow
REDIS_URL=redis://redis:6379/0
TOKEN_SIGNING_KEY=<generate-locally>
ALLOWED_SYMBOL=SPY
RECONCILE_MAX_ATTEMPTS=5
ALPACA_PAPER_KEY_ID=
ALPACA_PAPER_SECRET=
```

Flutter receives only `API_BASE_URL`, set to an address reachable from the device or emulator. Run migrations once before starting the API and workers. Add a readiness check for database connectivity and schema revision. For operations, track **scheduler heartbeat, oldest unresolved order, and time since the last successful reconciliation**. Those three signals tell you whether automation is running and whether a user’s simulated funds are stuck.

# 10. Build order

1. **Budget and ledger.** Implement `budget.py`, its tests, the first migration, and seed data. Your first milestone is a reproducible `$400` calculation.
2. **First vertical slice.** Connect Flutter to `POST /transactions` and `GET /dashboard`. Demonstrate a mobile retry and a reversal.
3. **Reliable execution.** Add the weekly rule, durable fake broker, reservation transaction, worker, and order timeline. Pass the concurrency and timeout tests.
4. **Alpaca integration.** Implement the same broker interface against Alpaca Paper and run the private smoke test.
5. **Portfolio release.** Finish the README, CI, architecture diagram, and a short recording that shows the lost response, recovery, and final budget.