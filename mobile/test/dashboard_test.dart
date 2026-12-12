import 'dart:async';

import 'package:cashflow_paper_mobile/api.dart';
import 'package:cashflow_paper_mobile/main.dart';
import 'package:cashflow_paper_mobile/models.dart';
import 'package:cashflow_paper_mobile/providers.dart';
import 'package:cashflow_paper_mobile/screens/dashboard.dart';
import 'package:cashflow_paper_mobile/screens/ledger.dart';
import 'package:cashflow_paper_mobile/screens/orders.dart';
import 'package:cashflow_paper_mobile/session.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

class _FakeCashflowApi implements CashflowApi {
  _FakeCashflowApi({
    this.dashboardHandler,
    this.yearlyHandler,
    this.ordersHandler,
    this.orderDetailHandler,
    this.listTransactionsHandler,
    this.createTransactionHandler,
  });

  Future<DashboardData> Function(String month)? dashboardHandler;
  Future<YearlyOverviewData> Function(int year)? yearlyHandler;
  Future<PaginatedResult<ExecutionOrder>> Function(String? status)?
      ordersHandler;
  Future<ExecutionOrder> Function(String orderId)? orderDetailHandler;
  Future<PaginatedResult<LedgerTransaction>> Function(String month)?
      listTransactionsHandler;
  Future<LedgerTransaction> Function({
    required String type,
    required String amount,
    required String category,
    required DateTime occurredAt,
    required String idempotencyKey,
    String? note,
  })? createTransactionHandler;

  final List<String> recordedIdempotencyKeys = <String>[];

  @override
  Future<AuthSession> login({
    required String email,
    required String password,
  }) async {
    return AuthSession(
      accessToken: 'test-access-token',
      refreshToken: 'test-refresh-token',
      expiresAt: DateTime.utc(2026, 12, 31),
      user: UserProfile(
        id: 'user-1',
        email: email,
        timezone: 'Asia/Singapore',
      ),
    );
  }

  @override
  Future<AuthSession> refresh({
    required String refreshToken,
    UserProfile? existingUser,
  }) async {
    return AuthSession(
      accessToken: 'refreshed-token',
      refreshToken: 'refreshed-refresh-token',
      expiresAt: DateTime.utc(2026, 12, 31),
      user: existingUser ??
          const UserProfile(
            id: 'user-1',
            email: 'demo@cashflow.local',
            timezone: 'Asia/Singapore',
          ),
    );
  }

  @override
  Future<void> logout({required String refreshToken}) async {}

  @override
  Future<DashboardData> getDashboard({required String month}) async {
    if (dashboardHandler != null) {
      return dashboardHandler!(month);
    }
    return _sampleFourHundredDashboard(month);
  }

  @override
  Future<YearlyOverviewData> getYearlyOverview({required int year}) async {
    if (yearlyHandler != null) {
      return yearlyHandler!(year);
    }
    return _sampleYearlyOverview(year);
  }

  @override
  Future<MonthlyPlan> putBudget({
    required String month,
    required String reserveContribution,
    required List<CategoryLimitItem> categoryLimits,
    String currency = 'USD',
  }) async {
    return MonthlyPlan(
      id: 'plan-1',
      month: month,
      currency: currency,
      reserveContribution: reserveContribution,
      categoryLimits: categoryLimits,
      updatedAt: DateTime.utc(2026, 12, 10, 9, 0),
    );
  }

  @override
  Future<PaginatedResult<LedgerTransaction>> listTransactions({
    required String month,
    String? cursor,
    int limit = 50,
  }) async {
    if (listTransactionsHandler != null) {
      return listTransactionsHandler!(month);
    }
    return const PaginatedResult<LedgerTransaction>(items: <LedgerTransaction>[]);
  }

  @override
  Future<LedgerTransaction> createTransaction({
    required String type,
    required String amount,
    required String category,
    required DateTime occurredAt,
    String currency = 'USD',
    String? note,
    required String idempotencyKey,
  }) async {
    recordedIdempotencyKeys.add(idempotencyKey);
    if (createTransactionHandler != null) {
      return createTransactionHandler!(
        type: type,
        amount: amount,
        category: category,
        occurredAt: occurredAt,
        idempotencyKey: idempotencyKey,
        note: note,
      );
    }
    return LedgerTransaction(
      id: 'tx-created-1',
      accountId: 'acc-1',
      type: type,
      amount: amount,
      currency: currency,
      category: category,
      occurredAt: occurredAt,
      budgetMonth: '2026-12',
      note: note,
      createdAt: occurredAt,
    );
  }

  @override
  Future<ReversalResult> reverseTransaction({
    required String transactionId,
    required String reason,
    required String idempotencyKey,
  }) async {
    return ReversalResult(
      reversalId: 'rev-1',
      originalId: transactionId,
    );
  }

  @override
  Future<DcaRule?> getDcaRule() async => null;

  @override
  Future<DcaRule> putDcaRule({
    required bool enabled,
    required String amount,
    required String cap,
    required String symbol,
    required int weekday,
    required String localTime,
    required String timezone,
  }) async {
    return DcaRule(
      id: 'rule-1',
      enabled: enabled,
      amount: amount,
      cap: cap,
      symbol: symbol,
      weekday: weekday,
      localTime: localTime,
      timezone: timezone,
      nextDueAt: DateTime.utc(2026, 12, 14, 1, 30),
      updatedAt: DateTime.utc(2026, 12, 10, 9, 0),
    );
  }

  @override
  Future<PaginatedResult<ExecutionOrder>> listOrders({
    String? status,
    String? cursor,
    int limit = 50,
  }) async {
    if (ordersHandler != null) {
      return ordersHandler!(status);
    }
    return const PaginatedResult<ExecutionOrder>(items: <ExecutionOrder>[]);
  }

  @override
  Future<ExecutionOrder> getOrderDetail(String orderId) async {
    if (orderDetailHandler != null) {
      return orderDetailHandler!(orderId);
    }
    throw const ApiError(
      code: 'RESOURCE_NOT_FOUND',
      message: 'Order not found',
      statusCode: 404,
    );
  }
}

YearlyOverviewData _sampleYearlyOverview(int year) {
  final months = List<YearlyMonthSummary>.generate(12, (int index) {
    final m = (index + 1).toString().padLeft(2, '0');
    final isDec = index == 11;
    return YearlyMonthSummary(
      month: '$year-$m',
      postedIncome: isDec ? '3000.00' : '0.00',
      netExpenses: isDec ? '1500.00' : '0.00',
      remainingAllowances: isDec ? '800.00' : '0.00',
      reserveContribution: isDec ? '200.00' : '0.00',
      paperCommitments: isDec ? '100.00' : '0.00',
      remainingCapacity: isDec ? '400.00' : '0.00',
      hasActivity: isDec,
    );
  });

  return YearlyOverviewData(
    year: year,
    currency: 'USD',
    totalIncome: '3000.00',
    totalExpenses: '1500.00',
    totalReserve: '200.00',
    totalPaperCommitments: '100.00',
    totalRemainingCapacity: '400.00',
    savingsRatePct: '50.0',
    topCategories: const <CategoryBreakdown>[
      CategoryBreakdown(
        category: 'groceries',
        limitAmount: '500.00',
        netSpent: '400.00',
        remainingAllowance: '100.00',
      ),
      CategoryBreakdown(
        category: 'housing',
        limitAmount: '1800.00',
        netSpent: '1100.00',
        remainingAllowance: '700.00',
      ),
    ],
    months: months,
    updatedAt: DateTime.utc(2026, 12, 10, 12, 0),
  );
}

DashboardData _sampleFourHundredDashboard(String month) {
  return DashboardData(
    month: month,
    currency: 'USD',
    postedIncome: '3000.00',
    netExpenses: '1500.00',
    remainingAllowances: '800.00',
    reserveContribution: '200.00',
    paperCommitments: '100.00',
    remainingCapacity: '400.00',
    updatedAt: DateTime.utc(2026, 12, 10, 12, 0),
    categories: const <CategoryBreakdown>[
      CategoryBreakdown(
        category: 'groceries',
        limitAmount: '500.00',
        netSpent: '400.00',
        remainingAllowance: '100.00',
      ),
      CategoryBreakdown(
        category: 'housing',
        limitAmount: '1800.00',
        netSpent: '1100.00',
        remainingAllowance: '700.00',
      ),
    ],
  );
}

Widget _wrapWithProviders({
  required Widget child,
  required CashflowApi api,
  String initialMonth = '2026-12',
}) {
  final storage = InMemorySessionStorage(
    AuthSession(
      accessToken: 'tok',
      refreshToken: 'ref',
      expiresAt: DateTime.utc(2026, 12, 31),
      user: const UserProfile(
        id: 'user-1',
        email: 'demo@cashflow.local',
        timezone: 'Asia/Singapore',
      ),
    ),
  );

  return ProviderScope(
    overrides: [
      apiClientProvider.overrideWithValue(api),
      sessionStorageProvider.overrideWithValue(storage),
      selectedMonthProvider.overrideWith(() => _FixedMonthNotifier(initialMonth)),
    ],
    child: MaterialApp(
      theme: buildCashflowTheme(),
      home: child,
    ),
  );
}

class _FixedMonthNotifier extends SelectedMonthNotifier {
  _FixedMonthNotifier(this._initialMonth);

  final String _initialMonth;

  @override
  String build() => _initialMonth;
}

void main() {
  group('DashboardScreen states', () {
    testWidgets('renders loading state while fetching budget breakdown',
        (WidgetTester tester) async {
      final completer = Completer<DashboardData>();
      final api = _FakeCashflowApi(
        dashboardHandler: (_) => completer.future,
      );

      await tester.pumpWidget(
        _wrapWithProviders(
          api: api,
          child: const DashboardScreen(),
        ),
      );

      expect(find.byType(CircularProgressIndicator), findsOneWidget);
      expect(find.text('Loading budget breakdown...'), findsOneWidget);
    });

    testWidgets('renders error state with request_id and recovers on Retry',
        (WidgetTester tester) async {
      var attempt = 0;
      final api = _FakeCashflowApi(
        dashboardHandler: (String month) async {
          attempt += 1;
          if (attempt == 1) {
            throw const ApiError(
              code: 'STORAGE_UNAVAILABLE',
              message: 'Database temporarily unavailable.',
              requestId: 'req_dash_503',
              statusCode: 503,
            );
          }
          return _sampleFourHundredDashboard(month);
        },
      );

      await tester.pumpWidget(
        _wrapWithProviders(
          api: api,
          child: const DashboardScreen(),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Unable to load dashboard'), findsOneWidget);
      expect(find.text('Database temporarily unavailable.'), findsOneWidget);
      expect(find.text('Request ID: req_dash_503'), findsOneWidget);

      await tester.tap(find.byKey(const Key('dashboard_retry_button')));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('dashboard_remaining_capacity')), findsOneWidget);
      expect(find.text('\$400.00'), findsWidgets);
    });

    testWidgets('renders empty no-plan state with setup action',
        (WidgetTester tester) async {
      final api = _FakeCashflowApi(
        dashboardHandler: (String month) async => DashboardData(
          month: month,
          currency: 'USD',
          postedIncome: '0.00',
          netExpenses: '0.00',
          remainingAllowances: '0.00',
          reserveContribution: '0.00',
          paperCommitments: '0.00',
          remainingCapacity: '0.00',
          categories: const <CategoryBreakdown>[],
        ),
      );

      await tester.pumpWidget(
        _wrapWithProviders(
          api: api,
          child: const DashboardScreen(),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('No monthly plan for 2026-12'), findsOneWidget);
      expect(find.byKey(const Key('dashboard_create_plan_button')), findsOneWidget);
    });

    testWidgets('renders populated \$400 breakdown and category allowances',
        (WidgetTester tester) async {
      final api = _FakeCashflowApi(
        dashboardHandler: (String month) async =>
            _sampleFourHundredDashboard(month),
      );

      await tester.pumpWidget(
        _wrapWithProviders(
          api: api,
          child: const DashboardScreen(),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Remaining Paper Budget'), findsOneWidget);
      expect(find.byKey(const Key('dashboard_remaining_capacity')), findsOneWidget);
      expect(find.text('\$400.00'), findsWidgets);

      // Verify allocation donut chart is rendered
      expect(find.byKey(const Key('budget_allocation_donut_card')), findsOneWidget);

      // Scroll to Budget Calculation waterfall inputs
      await tester.scrollUntilVisible(
        find.text('Posted Income'),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      await tester.pumpAndSettle();
      expect(find.text('Posted Income'), findsOneWidget);
      expect(find.text('\$3,000.00'), findsOneWidget);
      expect(find.text('− Net Expenses'), findsOneWidget);
      expect(find.text('−\$1,500.00'), findsOneWidget);
      expect(find.text('− Remaining Allowances'), findsOneWidget);
      expect(find.text('−\$800.00'), findsOneWidget);
      expect(find.text('− Reserve Contribution'), findsOneWidget);
      expect(find.text('−\$200.00'), findsOneWidget);
      expect(find.text('− Paper Commitments'), findsOneWidget);
      expect(find.text('−\$100.00'), findsOneWidget);

      // Verify category comparison bar chart & allowances
      await tester.scrollUntilVisible(
        find.text('Groceries'),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      expect(find.byKey(const Key('category_comparison_bar_card')), findsOneWidget);
      expect(find.text('Groceries'), findsOneWidget);
      expect(find.text('\$400.00 / \$500.00'), findsOneWidget);
      expect(find.text('\$100.00 remaining'), findsOneWidget);
    });

    testWidgets('supports quick Add Entry directly from the Dashboard landing screen',
        (WidgetTester tester) async {
      final api = _FakeCashflowApi();

      await tester.pumpWidget(
        _wrapWithProviders(
          api: api,
          child: const DashboardScreen(),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('dashboard_add_entry_fab')), findsOneWidget);
      await tester.tap(find.byKey(const Key('dashboard_add_entry_fab')));
      await tester.pumpAndSettle();

      expect(find.text('Add Ledger Entry'), findsOneWidget);
      await tester.enterText(
        find.byKey(const Key('ledger_amount_field')),
        '15.00',
      );
      await tester.tap(find.byKey(const Key('ledger_submit_button')));
      await tester.pumpAndSettle();

      expect(api.recordedIdempotencyKeys.length, 1);
    });

    testWidgets('toggles to Year overview with 12-month bar chart and jumps to Month',
        (WidgetTester tester) async {
      final api = _FakeCashflowApi(
        yearlyHandler: (int year) async => _sampleYearlyOverview(year),
      );

      await tester.pumpWidget(
        _wrapWithProviders(
          api: api,
          child: const DashboardScreen(),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.text('Year'));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('yearly_summary_hero')), findsOneWidget);
      expect(find.text('2026 Annual Cashflow'), findsOneWidget);
      expect(find.text('Savings 50.0%'), findsOneWidget);
      expect(find.byKey(const Key('yearly_cashflow_bar_card')), findsOneWidget);

      await tester.scrollUntilVisible(
        find.byKey(const Key('yearly_open_month_button')),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      await tester.ensureVisible(
        find.byKey(const Key('yearly_open_month_button')),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('yearly_open_month_button')));
      await tester.pumpAndSettle();

      expect(find.text('Remaining Paper Budget'), findsOneWidget);
    });
  });

  group('OrdersScreen and OrderDetailScreen states', () {
    final sampleOrders = <ExecutionOrder>[
      ExecutionOrder(
        id: 'ord-filled',
        occurrenceKey: 'dca:rule-1:2026-12-07',
        clientOrderId: 'cli-filled-001',
        symbol: 'SPY',
        budgetMonth: '2026-12',
        requestedAmount: '50.00',
        reservedAmount: '0.00',
        filledAmount: '50.00',
        filledQty: '0.10000000',
        avgFillPrice: '500.00',
        status: 'FILLED',
        rawBrokerStatus: 'filled',
        brokerOrderId: 'brk-1001',
        scheduledFor: DateTime.utc(2026, 12, 7, 1, 30),
        createdAt: DateTime.utc(2026, 12, 7, 1, 30),
        updatedAt: DateTime.utc(2026, 12, 7, 1, 31),
      ),
      ExecutionOrder(
        id: 'ord-skipped',
        occurrenceKey: 'dca:rule-1:2026-12-14',
        clientOrderId: 'cli-skipped-002',
        symbol: 'SPY',
        budgetMonth: '2026-12',
        requestedAmount: '50.00',
        reservedAmount: '0.00',
        filledAmount: '0.00',
        status: 'SKIPPED',
        reasonCode: 'BUDGET_LOW',
        reasonMessage: 'Remaining paper capacity was \$20.00.',
        scheduledFor: DateTime.utc(2026, 12, 14, 1, 30),
        createdAt: DateTime.utc(2026, 12, 14, 1, 30),
        updatedAt: DateTime.utc(2026, 12, 14, 1, 30),
      ),
      ExecutionOrder(
        id: 'ord-review',
        occurrenceKey: 'dca:rule-1:2026-12-21',
        clientOrderId: 'cli-review-003',
        symbol: 'SPY',
        budgetMonth: '2026-12',
        requestedAmount: '50.00',
        reservedAmount: '50.00',
        filledAmount: '0.00',
        status: 'REVIEW',
        reasonCode: 'RECONCILE_EXHAUSTED',
        reasonMessage: 'Lookup inconclusive after 5 reconciliation attempts.',
        scheduledFor: DateTime.utc(2026, 12, 21, 1, 30),
        createdAt: DateTime.utc(2026, 12, 21, 1, 30),
        updatedAt: DateTime.utc(2026, 12, 21, 1, 45),
        events: <OrderEvent>[
          OrderEvent(
            id: 'evt-1',
            fromStatus: 'QUEUED',
            toStatus: 'SUBMITTING',
            correlationId: 'corr-abc-1',
            createdAt: DateTime.utc(2026, 12, 21, 1, 30),
          ),
          OrderEvent(
            id: 'evt-2',
            fromStatus: 'SUBMITTING',
            toStatus: 'UNKNOWN',
            reasonCode: 'SUBMISSION_UNKNOWN',
            reasonMessage: 'Broker timed out after submission.',
            correlationId: 'corr-abc-1',
            createdAt: DateTime.utc(2026, 12, 21, 1, 31),
          ),
          OrderEvent(
            id: 'evt-3',
            fromStatus: 'UNKNOWN',
            toStatus: 'REVIEW',
            reasonCode: 'RECONCILE_EXHAUSTED',
            reasonMessage: 'Bounded lookup attempts remained inconclusive.',
            correlationId: 'corr-abc-2',
            createdAt: DateTime.utc(2026, 12, 21, 1, 45),
          ),
        ],
      ),
    ];

    testWidgets(
        'renders FILLED, SKIPPED, and REVIEW ("Needs review") with next-action explanations',
        (WidgetTester tester) async {
      final api = _FakeCashflowApi(
        ordersHandler: (_) async => PaginatedResult<ExecutionOrder>(
          items: sampleOrders,
        ),
      );

      await tester.pumpWidget(
        _wrapWithProviders(
          api: api,
          child: const OrdersScreen(),
        ),
      );
      await tester.pumpAndSettle();

      // FILLED order
      expect(find.byKey(const Key('order_card_ord-filled')), findsOneWidget);
      expect(find.text('Filled'), findsWidgets);

      // SKIPPED order + next step explanation
      expect(find.byKey(const Key('order_card_ord-skipped')), findsOneWidget);
      expect(find.text('BUDGET_LOW'), findsOneWidget);
      expect(
        find.textContaining('adjust your monthly plan or lower your weekly DCA amount'),
        findsOneWidget,
      );

      // Scroll to REVIEW ("Needs review") order + verify $50 reserved & next step
      await tester.scrollUntilVisible(
        find.byKey(const Key('order_card_ord-review')),
        200,
        scrollable: find.byType(Scrollable).last,
      );
      expect(find.text('Needs review'), findsWidgets);
      expect(find.text('RECONCILE_EXHAUSTED'), findsOneWidget);
      expect(
        find.textContaining('\$50.00 remains reserved'),
        findsOneWidget,
      );
      expect(
        find.textContaining('cli-review-003'),
        findsOneWidget,
      );
    });

    testWidgets('OrderDetailScreen renders identifiers and chronological timeline',
        (WidgetTester tester) async {
      final reviewOrder = sampleOrders[2];
      final api = _FakeCashflowApi(
        orderDetailHandler: (_) async => reviewOrder,
      );

      await tester.pumpWidget(
        _wrapWithProviders(
          api: api,
          child: const OrderDetailScreen(orderId: 'ord-review'),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Needs review'), findsOneWidget);
      expect(find.textContaining('\$50.00 remains reserved'), findsOneWidget);
      expect(find.text('cli-review-003'), findsWidgets);

      await tester.scrollUntilVisible(
        find.text('Order Event Timeline'),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      expect(find.text('QUEUED → SUBMITTING'), findsOneWidget);
      expect(find.text('SUBMITTING → UNKNOWN'), findsOneWidget);
      expect(find.text('UNKNOWN → REVIEW'), findsOneWidget);
      expect(find.text('Correlation ID: corr-abc-2'), findsOneWidget);
    });
  });

  group('LedgerScreen idempotent retries', () {
    testWidgets('retains the exact same Idempotency-Key across failed retry attempts',
        (WidgetTester tester) async {
      var calls = 0;
      final api = _FakeCashflowApi(
        createTransactionHandler: ({
          required String type,
          required String amount,
          required String category,
          required DateTime occurredAt,
          required String idempotencyKey,
          String? note,
        }) async {
          calls += 1;
          if (calls == 1) {
            throw const ApiError(
              code: 'NETWORK_ERROR',
              message: 'Request timed out.',
            );
          }
          return LedgerTransaction(
            id: 'tx-10',
            accountId: 'acc-1',
            type: type,
            amount: amount,
            currency: 'USD',
            category: category,
            occurredAt: occurredAt,
            budgetMonth: '2026-12',
            note: note,
            createdAt: occurredAt,
          );
        },
      );

      await tester.pumpWidget(
        _wrapWithProviders(
          api: api,
          child: const LedgerScreen(),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const Key('ledger_add_entry_fab')));
      await tester.pumpAndSettle();

      await tester.enterText(
        find.byKey(const Key('ledger_amount_field')),
        '10.00',
      );
      await tester.tap(find.byKey(const Key('ledger_submit_button')));
      await tester.pumpAndSettle();

      // First attempt failed -> retry banner visible with same request CTA
      expect(find.byKey(const Key('ledger_retry_banner')), findsOneWidget);
      expect(find.text('Retry Same Request'), findsOneWidget);
      expect(api.recordedIdempotencyKeys.length, 1);

      // Tap retry -> succeeds using the EXACT same idempotency key
      await tester.tap(find.byKey(const Key('ledger_submit_button')));
      await tester.pumpAndSettle();

      expect(api.recordedIdempotencyKeys.length, 2);
      expect(
        api.recordedIdempotencyKeys[0],
        equals(api.recordedIdempotencyKeys[1]),
      );
    });

    testWidgets('renders negative-amount expense reversal cleanly as +\$25.00',
        (WidgetTester tester) async {
      final api = _FakeCashflowApi(
        listTransactionsHandler: (String month) async =>
            PaginatedResult<LedgerTransaction>(
          items: <LedgerTransaction>[
            LedgerTransaction(
              id: 'tx-rev-1',
              accountId: 'acc-1',
              type: 'expense',
              amount: '-25.00',
              currency: 'USD',
              category: 'dining',
              occurredAt: DateTime.utc(2026, 12, 9, 10, 0),
              budgetMonth: month,
              reason: 'Duplicate receipt',
              reversesTransactionId: 'tx-orig-1',
              createdAt: DateTime.utc(2026, 12, 9, 10, 5),
            ),
          ],
        ),
      );

      await tester.pumpWidget(
        _wrapWithProviders(
          api: api,
          child: const LedgerScreen(),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Reversal'), findsOneWidget);
      expect(find.text('+\$25.00'), findsOneWidget);
      expect(find.text('−-\$25.00'), findsNothing);
    });
  });
}
