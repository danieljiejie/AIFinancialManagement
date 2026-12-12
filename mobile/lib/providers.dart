import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:uuid/uuid.dart';

import 'api.dart';
import 'models.dart';
import 'session.dart';

const String kDefaultApiBaseUrl = String.fromEnvironment(
  'API_BASE_URL',
  defaultValue: 'http://10.0.2.2:8000',
);

const Uuid _uuid = Uuid();

final apiBaseUrlProvider = Provider<String>((ref) => kDefaultApiBaseUrl);

final sessionStorageProvider = Provider<SessionStorage>(
  (ref) => SecureSessionStorage(),
);

final apiClientProvider = Provider<CashflowApi>((ref) {
  final baseUrl = ref.watch(apiBaseUrlProvider);
  return DioCashflowApi(
    baseUrl: baseUrl,
    readSession: () => ref.read(sessionProvider).valueOrNull,
    onSessionUpdated: (AuthSession updated) =>
        ref.read(sessionProvider.notifier).updateSession(updated),
    onAuthFailure: () =>
        ref.read(sessionProvider.notifier).forceSignOut(),
  );
});

class SessionNotifier extends AsyncNotifier<AuthSession?> {
  @override
  Future<AuthSession?> build() async {
    final storage = ref.read(sessionStorageProvider);
    return storage.readSession();
  }

  Future<void> login({
    required String email,
    required String password,
  }) async {
    final api = ref.read(apiClientProvider);
    final storage = ref.read(sessionStorageProvider);
    final session = await api.login(email: email, password: password);
    await storage.writeSession(session);
    state = AsyncData<AuthSession?>(session);
  }

  Future<void> updateSession(AuthSession updated) async {
    final storage = ref.read(sessionStorageProvider);
    await storage.writeSession(updated);
    state = AsyncData<AuthSession?>(updated);
  }

  Future<void> logout() async {
    final current = state.valueOrNull;
    final storage = ref.read(sessionStorageProvider);
    if (current != null && current.refreshToken.isNotEmpty) {
      try {
        await ref.read(apiClientProvider).logout(
              refreshToken: current.refreshToken,
            );
      } catch (_) {
        // Always clear local session even if server revocation fails.
      }
    }
    await storage.clearSession();
    state = const AsyncData<AuthSession?>(null);
  }

  Future<void> forceSignOut() async {
    final storage = ref.read(sessionStorageProvider);
    await storage.clearSession();
    state = const AsyncData<AuthSession?>(null);
  }
}

final sessionProvider =
    AsyncNotifierProvider<SessionNotifier, AuthSession?>(SessionNotifier.new);

String currentBudgetMonth() {
  final now = DateTime.now();
  final y = now.year.toString().padLeft(4, '0');
  final m = now.month.toString().padLeft(2, '0');
  return '$y-$m';
}

class SelectedMonthNotifier extends Notifier<String> {
  @override
  String build() => currentBudgetMonth();

  void setMonth(String month) {
    state = month;
  }

  void shiftMonth(int deltaMonths) {
    final parts = state.split('-');
    if (parts.length != 2) return;
    final year = int.tryParse(parts[0]);
    final month = int.tryParse(parts[1]);
    if (year == null || month == null) return;
    final shifted = DateTime(year, month + deltaMonths, 1);
    final y = shifted.year.toString().padLeft(4, '0');
    final m = shifted.month.toString().padLeft(2, '0');
    state = '$y-$m';
  }

  void shiftYear(int deltaYears) {
    shiftMonth(deltaYears * 12);
  }

  int get selectedYear {
    final parts = state.split('-');
    return parts.isNotEmpty
        ? (int.tryParse(parts[0]) ?? DateTime.now().year)
        : DateTime.now().year;
  }
}

final selectedMonthProvider =
    NotifierProvider<SelectedMonthNotifier, String>(SelectedMonthNotifier.new);

enum DashboardViewMode { month, year }

class DashboardViewModeNotifier extends Notifier<DashboardViewMode> {
  @override
  DashboardViewMode build() => DashboardViewMode.month;

  void setMode(DashboardViewMode mode) {
    state = mode;
  }
}

final dashboardViewModeProvider =
    NotifierProvider<DashboardViewModeNotifier, DashboardViewMode>(
  DashboardViewModeNotifier.new,
);

class YearlyOverviewNotifier extends AsyncNotifier<YearlyOverviewData> {
  int _selectedYear() {
    final month = ref.watch(selectedMonthProvider);
    final parts = month.split('-');
    return parts.isNotEmpty
        ? (int.tryParse(parts[0]) ?? DateTime.now().year)
        : DateTime.now().year;
  }

  @override
  Future<YearlyOverviewData> build() async {
    final session = await ref.watch(sessionProvider.future);
    if (session == null) {
      throw const ApiError(
        code: 'AUTH_REQUIRED',
        message: 'Sign in to view your yearly overview.',
        statusCode: 401,
      );
    }
    final year = _selectedYear();
    final api = ref.watch(apiClientProvider);
    return api.getYearlyOverview(year: year);
  }

  Future<void> refresh() async {
    final month = ref.read(selectedMonthProvider);
    final parts = month.split('-');
    final year = parts.isNotEmpty
        ? (int.tryParse(parts[0]) ?? DateTime.now().year)
        : DateTime.now().year;
    final api = ref.read(apiClientProvider);
    state = const AsyncLoading<YearlyOverviewData>();
    state = await AsyncValue.guard(() => api.getYearlyOverview(year: year));
  }
}

final yearlyOverviewProvider =
    AsyncNotifierProvider<YearlyOverviewNotifier, YearlyOverviewData>(
  YearlyOverviewNotifier.new,
);

class DashboardNotifier extends AsyncNotifier<DashboardData> {
  @override
  Future<DashboardData> build() async {
    final session = await ref.watch(sessionProvider.future);
    if (session == null) {
      throw const ApiError(
        code: 'AUTH_REQUIRED',
        message: 'Sign in to view your budget dashboard.',
        statusCode: 401,
      );
    }
    final month = ref.watch(selectedMonthProvider);
    final api = ref.watch(apiClientProvider);
    return api.getDashboard(month: month);
  }

  Future<void> refresh() async {
    final month = ref.read(selectedMonthProvider);
    final api = ref.read(apiClientProvider);
    state = const AsyncLoading<DashboardData>();
    state = await AsyncValue.guard(() => api.getDashboard(month: month));
  }

  Future<MonthlyPlan> saveMonthlyPlan({
    required String reserveContribution,
    required List<CategoryLimitItem> categoryLimits,
    String currency = 'USD',
  }) async {
    final month = ref.read(selectedMonthProvider);
    final api = ref.read(apiClientProvider);
    final saved = await api.putBudget(
      month: month,
      reserveContribution: reserveContribution,
      categoryLimits: categoryLimits,
      currency: currency,
    );
    final updatedDashboard = await api.getDashboard(month: month);
    state = AsyncData<DashboardData>(updatedDashboard);
    ref.invalidate(yearlyOverviewProvider);
    return saved;
  }
}

final dashboardProvider =
    AsyncNotifierProvider<DashboardNotifier, DashboardData>(
  DashboardNotifier.new,
);

/// Holds the ledger list plus stable client-generated `Idempotency-Key` values
/// so mobile retries after timeouts reuse the exact same key.
@immutable
class LedgerState {
  const LedgerState({
    required this.month,
    required this.items,
    this.nextCursor,
    this.activeDraftKey,
    this.reversalKeys = const <String, String>{},
  });

  final String month;
  final List<LedgerTransaction> items;
  final String? nextCursor;
  final String? activeDraftKey;
  final Map<String, String> reversalKeys;

  LedgerState copyWith({
    String? month,
    List<LedgerTransaction>? items,
    String? nextCursor,
    bool clearNextCursor = false,
    String? activeDraftKey,
    bool clearActiveDraftKey = false,
    Map<String, String>? reversalKeys,
  }) {
    return LedgerState(
      month: month ?? this.month,
      items: items ?? this.items,
      nextCursor: clearNextCursor ? null : (nextCursor ?? this.nextCursor),
      activeDraftKey:
          clearActiveDraftKey ? null : (activeDraftKey ?? this.activeDraftKey),
      reversalKeys: reversalKeys ?? this.reversalKeys,
    );
  }
}

class LedgerNotifier extends AsyncNotifier<LedgerState> {
  @override
  Future<LedgerState> build() async {
    final session = await ref.watch(sessionProvider.future);
    if (session == null) {
      throw const ApiError(
        code: 'AUTH_REQUIRED',
        message: 'Sign in to view your ledger.',
        statusCode: 401,
      );
    }
    final month = ref.watch(selectedMonthProvider);
    final api = ref.watch(apiClientProvider);
    final page = await api.listTransactions(month: month);
    return LedgerState(
      month: month,
      items: page.items,
      nextCursor: page.nextCursor,
    );
  }

  Future<void> refresh() async {
    final month = ref.read(selectedMonthProvider);
    final api = ref.read(apiClientProvider);
    final previous = state.valueOrNull;
    state = const AsyncLoading<LedgerState>();
    state = await AsyncValue.guard(() async {
      final page = await api.listTransactions(month: month);
      return LedgerState(
        month: month,
        items: page.items,
        nextCursor: page.nextCursor,
        activeDraftKey: previous?.activeDraftKey,
        reversalKeys: previous?.reversalKeys ?? const <String, String>{},
      );
    });
  }

  /// Generates a fresh UUID before the first attempt and retains that exact
  /// key across retries until the submission succeeds or is explicitly reset.
  String ensureDraftIdempotencyKey() {
    final current = state.valueOrNull;
    final existing = current?.activeDraftKey;
    if (existing != null && existing.isNotEmpty) {
      return existing;
    }
    final generated = _uuid.v4();
    if (current != null) {
      state = AsyncData<LedgerState>(
        current.copyWith(activeDraftKey: generated),
      );
    }
    return generated;
  }

  void resetDraftIdempotencyKey() {
    final current = state.valueOrNull;
    if (current != null) {
      state = AsyncData<LedgerState>(
        current.copyWith(clearActiveDraftKey: true),
      );
    }
  }

  String ensureReversalIdempotencyKey(String transactionId) {
    final current = state.valueOrNull;
    final existing = current?.reversalKeys[transactionId];
    if (existing != null && existing.isNotEmpty) {
      return existing;
    }
    final generated = _uuid.v4();
    if (current != null) {
      final updatedKeys = Map<String, String>.from(current.reversalKeys)
        ..[transactionId] = generated;
      state = AsyncData<LedgerState>(
        current.copyWith(reversalKeys: updatedKeys),
      );
    }
    return generated;
  }

  Future<LedgerTransaction> createEntry({
    required String type,
    required String amount,
    required String category,
    required DateTime occurredAt,
    String currency = 'USD',
    String? note,
    String? idempotencyKey,
  }) async {
    final key = (idempotencyKey != null && idempotencyKey.isNotEmpty)
        ? idempotencyKey
        : ensureDraftIdempotencyKey();

    final api = ref.read(apiClientProvider);
    final created = await api.createTransaction(
      type: type,
      amount: amount,
      category: category,
      occurredAt: occurredAt,
      currency: currency,
      note: note,
      idempotencyKey: key,
    );

    // Clear draft key ONLY after success so failed attempts keep the same key.
    final month = ref.read(selectedMonthProvider);
    final page = await api.listTransactions(month: month);
    final previous = state.valueOrNull;
    state = AsyncData<LedgerState>(
      LedgerState(
        month: month,
        items: page.items,
        nextCursor: page.nextCursor,
        activeDraftKey: null,
        reversalKeys: previous?.reversalKeys ?? const <String, String>{},
      ),
    );
    ref.invalidate(dashboardProvider);
    ref.invalidate(yearlyOverviewProvider);
    return created;
  }

  Future<ReversalResult?> reverseEntry({
    required String transactionId,
    required String reason,
    String? idempotencyKey,
  }) async {
    final key = (idempotencyKey != null && idempotencyKey.isNotEmpty)
        ? idempotencyKey
        : ensureReversalIdempotencyKey(transactionId);

    final api = ref.read(apiClientProvider);
    try {
      final result = await api.reverseTransaction(
        transactionId: transactionId,
        reason: reason,
        idempotencyKey: key,
      );
      await _reloadAfterReversal(transactionId);
      return result;
    } on ApiError catch (e) {
      if (e.isAlreadyReversed) {
        // Blueprint Section 7: reload the original entry and its reversal.
        await _reloadAfterReversal(transactionId);
      }
      rethrow;
    }
  }

  Future<void> _reloadAfterReversal(String transactionId) async {
    final month = ref.read(selectedMonthProvider);
    final api = ref.read(apiClientProvider);
    final page = await api.listTransactions(month: month);
    final previous = state.valueOrNull;
    final remainingKeys = Map<String, String>.from(
      previous?.reversalKeys ?? const <String, String>{},
    )..remove(transactionId);

    state = AsyncData<LedgerState>(
      LedgerState(
        month: month,
        items: page.items,
        nextCursor: page.nextCursor,
        activeDraftKey: previous?.activeDraftKey,
        reversalKeys: remainingKeys,
      ),
    );
    ref.invalidate(dashboardProvider);
    ref.invalidate(yearlyOverviewProvider);
  }
}

final ledgerProvider =
    AsyncNotifierProvider<LedgerNotifier, LedgerState>(LedgerNotifier.new);

class DcaRuleNotifier extends AsyncNotifier<DcaRule?> {
  @override
  Future<DcaRule?> build() async {
    final session = await ref.watch(sessionProvider.future);
    if (session == null) {
      throw const ApiError(
        code: 'AUTH_REQUIRED',
        message: 'Sign in to manage your DCA rule.',
        statusCode: 401,
      );
    }
    final api = ref.watch(apiClientProvider);
    return api.getDcaRule();
  }

  Future<void> refresh() async {
    final api = ref.read(apiClientProvider);
    state = const AsyncLoading<DcaRule?>();
    state = await AsyncValue.guard(() => api.getDcaRule());
  }

  Future<DcaRule> saveRule({
    required bool enabled,
    required String amount,
    required String cap,
    required String symbol,
    required int weekday,
    required String localTime,
    required String timezone,
  }) async {
    final api = ref.read(apiClientProvider);
    final saved = await api.putDcaRule(
      enabled: enabled,
      amount: amount,
      cap: cap,
      symbol: symbol,
      weekday: weekday,
      localTime: localTime,
      timezone: timezone,
    );
    state = AsyncData<DcaRule?>(saved);
    return saved;
  }
}

final dcaRuleProvider =
    AsyncNotifierProvider<DcaRuleNotifier, DcaRule?>(DcaRuleNotifier.new);

class OrderStatusFilterNotifier extends Notifier<String?> {
  @override
  String? build() => null;

  void setStatus(String? status) {
    state = status;
  }
}

final orderStatusFilterProvider =
    NotifierProvider<OrderStatusFilterNotifier, String?>(
  OrderStatusFilterNotifier.new,
);

class OrdersNotifier extends AsyncNotifier<List<ExecutionOrder>> {
  @override
  Future<List<ExecutionOrder>> build() async {
    final session = await ref.watch(sessionProvider.future);
    if (session == null) {
      throw const ApiError(
        code: 'AUTH_REQUIRED',
        message: 'Sign in to view your orders.',
        statusCode: 401,
      );
    }
    final status = ref.watch(orderStatusFilterProvider);
    final api = ref.watch(apiClientProvider);
    final result = await api.listOrders(status: status);
    return result.items;
  }

  Future<void> refresh() async {
    final status = ref.read(orderStatusFilterProvider);
    final api = ref.read(apiClientProvider);
    state = const AsyncLoading<List<ExecutionOrder>>();
    state = await AsyncValue.guard(() async {
      final result = await api.listOrders(status: status);
      return result.items;
    });
  }
}

final ordersProvider =
    AsyncNotifierProvider<OrdersNotifier, List<ExecutionOrder>>(
  OrdersNotifier.new,
);

final orderDetailProvider = FutureProvider.autoDispose
    .family<ExecutionOrder, String>((ref, orderId) async {
  final session = await ref.watch(sessionProvider.future);
  if (session == null) {
    throw const ApiError(
      code: 'AUTH_REQUIRED',
      message: 'Sign in to view order details.',
      statusCode: 401,
    );
  }
  final api = ref.watch(apiClientProvider);
  return api.getOrderDetail(orderId);
});
