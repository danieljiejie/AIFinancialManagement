import 'package:flutter/foundation.dart';

/// Typed API error matching the backend `/v1` error envelope:
/// `{ "error": { "code", "message", "request_id", "field" } }`
@immutable
class ApiError implements Exception {
  const ApiError({
    required this.code,
    required this.message,
    this.requestId,
    this.field,
    this.statusCode,
  });

  final String code;
  final String message;
  final String? requestId;
  final String? field;
  final int? statusCode;

  bool get isAuthRequired => statusCode == 401 || code == 'AUTH_REQUIRED';
  bool get isNotFound => statusCode == 404 || code == 'RESOURCE_NOT_FOUND';
  bool get isIdempotencyConflict =>
      statusCode == 409 && code == 'IDEMPOTENCY_CONFLICT';
  bool get isAlreadyReversed =>
      statusCode == 409 && code == 'ALREADY_REVERSED';
  bool get isRetryable =>
      statusCode == null ||
      statusCode == 408 ||
      statusCode == 503 ||
      statusCode == 502 ||
      statusCode == 504 ||
      code == 'STORAGE_UNAVAILABLE' ||
      code == 'NETWORK_ERROR';

  factory ApiError.fromJson(Map<String, dynamic> json, {int? statusCode}) {
    final dynamic rawError = json['error'];
    if (rawError is Map<String, dynamic>) {
      return ApiError(
        code: (rawError['code'] as String?) ?? 'UNKNOWN_ERROR',
        message: (rawError['message'] as String?) ?? 'An unexpected error occurred.',
        requestId: rawError['request_id'] as String?,
        field: rawError['field'] as String?,
        statusCode: statusCode,
      );
    }
    return ApiError(
      code: (json['code'] as String?) ?? 'UNKNOWN_ERROR',
      message: (json['message'] as String?) ??
          (json['detail']?.toString() ?? 'An unexpected error occurred.'),
      requestId: json['request_id'] as String?,
      field: json['field'] as String?,
      statusCode: statusCode,
    );
  }

  Map<String, dynamic> toJson() => {
        'error': {
          'code': code,
          'message': message,
          if (requestId != null) 'request_id': requestId,
          if (field != null) 'field': field,
        },
      };

  @override
  String toString() =>
      'ApiError($code, status: $statusCode, requestId: $requestId): $message';
}

@immutable
class UserProfile {
  const UserProfile({
    required this.id,
    required this.email,
    required this.timezone,
  });

  final String id;
  final String email;
  final String timezone;

  factory UserProfile.fromJson(Map<String, dynamic> json) => UserProfile(
        id: json['id'].toString(),
        email: (json['email'] as String?) ?? '',
        timezone: (json['timezone'] as String?) ?? 'UTC',
      );

  Map<String, dynamic> toJson() => {
        'id': id,
        'email': email,
        'timezone': timezone,
      };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is UserProfile &&
          id == other.id &&
          email == other.email &&
          timezone == other.timezone;

  @override
  int get hashCode => Object.hash(id, email, timezone);
}

@immutable
class AuthSession {
  const AuthSession({
    required this.accessToken,
    required this.refreshToken,
    required this.expiresAt,
    required this.user,
  });

  final String accessToken;
  final String refreshToken;
  final DateTime expiresAt;
  final UserProfile user;

  AuthSession copyWith({
    String? accessToken,
    String? refreshToken,
    DateTime? expiresAt,
    UserProfile? user,
  }) {
    return AuthSession(
      accessToken: accessToken ?? this.accessToken,
      refreshToken: refreshToken ?? this.refreshToken,
      expiresAt: expiresAt ?? this.expiresAt,
      user: user ?? this.user,
    );
  }

  factory AuthSession.fromJson(
    Map<String, dynamic> json, {
    UserProfile? fallbackUser,
  }) {
    final dynamic rawUser = json['user'];
    final UserProfile resolvedUser;
    if (rawUser is Map<String, dynamic>) {
      resolvedUser = UserProfile.fromJson(rawUser);
    } else if (fallbackUser != null) {
      resolvedUser = fallbackUser;
    } else {
      resolvedUser = const UserProfile(id: '', email: '', timezone: 'UTC');
    }

    return AuthSession(
      accessToken: json['access_token'] as String,
      refreshToken: json['refresh_token'] as String,
      expiresAt: _parseDateTime(json['expires_at']) ??
          DateTime.now().toUtc().add(const Duration(minutes: 30)),
      user: resolvedUser,
    );
  }

  Map<String, dynamic> toJson() => {
        'access_token': accessToken,
        'refresh_token': refreshToken,
        'expires_at': expiresAt.toUtc().toIso8601String(),
        'user': user.toJson(),
      };
}

@immutable
class CategoryBreakdown {
  const CategoryBreakdown({
    required this.category,
    required this.limitAmount,
    required this.netSpent,
    required this.remainingAllowance,
    this.budgeted = true,
  });

  final String category;
  final String limitAmount;
  final String netSpent;
  final String remainingAllowance;
  final bool budgeted;

  double get limitValue => parseMoney(limitAmount);
  double get netSpentValue => parseMoney(netSpent);
  double get remainingAllowanceValue => parseMoney(remainingAllowance);

  double get progress {
    final limit = limitValue;
    if (limit <= 0) {
      return netSpentValue > 0 ? 1.0 : 0.0;
    }
    return (netSpentValue / limit).clamp(0.0, 1.0);
  }

  bool get isOverBudget => limitValue > 0 && netSpentValue > limitValue;

  factory CategoryBreakdown.fromJson(Map<String, dynamic> json) =>
      CategoryBreakdown(
        category: (json['category'] as String?) ?? '',
        limitAmount: _moneyString(json['limit'] ?? json['limit_amount']),
        netSpent: _moneyString(json['spent'] ?? json['net_spent']),
        remainingAllowance: _moneyString(json['remaining_allowance']),
        budgeted: (json['budgeted'] as bool?) ?? true,
      );

  Map<String, dynamic> toJson() => {
        'category': category,
        'limit': limitAmount,
        'limit_amount': limitAmount,
        'spent': netSpent,
        'net_spent': netSpent,
        'remaining_allowance': remainingAllowance,
        'budgeted': budgeted,
      };
}

@immutable
class DashboardData {
  const DashboardData({
    required this.month,
    required this.currency,
    required this.postedIncome,
    required this.netExpenses,
    required this.remainingAllowances,
    required this.reserveContribution,
    required this.paperCommitments,
    required this.remainingCapacity,
    required this.categories,
    this.updatedAt,
  });

  final String month;
  final String currency;
  final String postedIncome;
  final String netExpenses;
  final String remainingAllowances;
  final String reserveContribution;
  final String paperCommitments;
  final String remainingCapacity;
  final List<CategoryBreakdown> categories;
  final DateTime? updatedAt;

  bool get isEmptyPlan =>
      parseMoney(postedIncome) == 0 &&
      parseMoney(netExpenses) == 0 &&
      parseMoney(remainingAllowances) == 0 &&
      parseMoney(reserveContribution) == 0 &&
      parseMoney(paperCommitments) == 0 &&
      parseMoney(remainingCapacity) == 0 &&
      categories.isEmpty;

  factory DashboardData.fromJson(Map<String, dynamic> json) {
    final rawCategories = json['categories'];
    final List<CategoryBreakdown> parsedCategories = rawCategories is List
        ? rawCategories
            .whereType<Map<String, dynamic>>()
            .map(CategoryBreakdown.fromJson)
            .toList(growable: false)
        : const <CategoryBreakdown>[];

    return DashboardData(
      month: (json['month'] as String?) ?? '',
      currency: (json['currency'] as String?) ?? 'USD',
      postedIncome: _moneyString(json['posted_income']),
      netExpenses: _moneyString(json['net_expenses']),
      remainingAllowances: _moneyString(json['remaining_allowances']),
      reserveContribution: _moneyString(json['reserve_contribution']),
      paperCommitments: _moneyString(json['paper_commitments']),
      remainingCapacity: _moneyString(json['remaining_capacity']),
      categories: parsedCategories,
      updatedAt: _parseDateTime(json['updated_at']),
    );
  }

  Map<String, dynamic> toJson() => {
        'month': month,
        'currency': currency,
        'posted_income': postedIncome,
        'net_expenses': netExpenses,
        'remaining_allowances': remainingAllowances,
        'reserve_contribution': reserveContribution,
        'paper_commitments': paperCommitments,
        'remaining_capacity': remainingCapacity,
        'categories': categories.map((c) => c.toJson()).toList(),
        if (updatedAt != null) 'updated_at': updatedAt!.toUtc().toIso8601String(),
      };
}

@immutable
class YearlyMonthSummary {
  const YearlyMonthSummary({
    required this.month,
    required this.postedIncome,
    required this.netExpenses,
    required this.remainingAllowances,
    required this.reserveContribution,
    required this.paperCommitments,
    required this.remainingCapacity,
    required this.hasActivity,
  });

  final String month;
  final String postedIncome;
  final String netExpenses;
  final String remainingAllowances;
  final String reserveContribution;
  final String paperCommitments;
  final String remainingCapacity;
  final bool hasActivity;

  int get monthNumber {
    final parts = month.split('-');
    if (parts.length == 2) {
      return int.tryParse(parts[1]) ?? 1;
    }
    return 1;
  }

  factory YearlyMonthSummary.fromJson(Map<String, dynamic> json) =>
      YearlyMonthSummary(
        month: (json['month'] as String?) ?? '',
        postedIncome: _moneyString(json['posted_income']),
        netExpenses: _moneyString(json['net_expenses']),
        remainingAllowances: _moneyString(json['remaining_allowances']),
        reserveContribution: _moneyString(json['reserve_contribution']),
        paperCommitments: _moneyString(json['paper_commitments']),
        remainingCapacity: _moneyString(json['remaining_capacity']),
        hasActivity: (json['has_activity'] as bool?) ?? false,
      );
}

@immutable
class YearlyOverviewData {
  const YearlyOverviewData({
    required this.year,
    required this.currency,
    required this.totalIncome,
    required this.totalExpenses,
    required this.totalReserve,
    required this.totalPaperCommitments,
    required this.totalRemainingCapacity,
    required this.savingsRatePct,
    required this.topCategories,
    required this.months,
    this.updatedAt,
  });

  final int year;
  final String currency;
  final String totalIncome;
  final String totalExpenses;
  final String totalReserve;
  final String totalPaperCommitments;
  final String totalRemainingCapacity;
  final String savingsRatePct;
  final List<CategoryBreakdown> topCategories;
  final List<YearlyMonthSummary> months;
  final DateTime? updatedAt;

  bool get hasAnyActivity => months.any((m) => m.hasActivity);

  factory YearlyOverviewData.fromJson(Map<String, dynamic> json) {
    final rawCategories = json['top_categories'];
    final categories = rawCategories is List
        ? rawCategories
            .whereType<Map<String, dynamic>>()
            .map(CategoryBreakdown.fromJson)
            .toList(growable: false)
        : const <CategoryBreakdown>[];

    final rawMonths = json['months'];
    final parsedMonths = rawMonths is List
        ? rawMonths
            .whereType<Map<String, dynamic>>()
            .map(YearlyMonthSummary.fromJson)
            .toList(growable: false)
        : const <YearlyMonthSummary>[];

    return YearlyOverviewData(
      year: (json['year'] as num?)?.toInt() ?? DateTime.now().year,
      currency: (json['currency'] as String?) ?? 'USD',
      totalIncome: _moneyString(json['total_income']),
      totalExpenses: _moneyString(json['total_expenses']),
      totalReserve: _moneyString(json['total_reserve']),
      totalPaperCommitments: _moneyString(json['total_paper_commitments']),
      totalRemainingCapacity: _moneyString(json['total_remaining_capacity']),
      savingsRatePct: (json['savings_rate_pct']?.toString()) ?? '0.0',
      topCategories: categories,
      months: parsedMonths,
      updatedAt: _parseDateTime(json['updated_at']),
    );
  }

  /// Client-side fallback aggregation from individual monthly `/v1/dashboard`
  /// responses when connecting to a backend build without `/v1/dashboard/yearly`.
  factory YearlyOverviewData.fromMonthlySnapshots({
    required int year,
    required List<DashboardData> snapshots,
  }) {
    var totalIncome = 0.0;
    var totalExpenses = 0.0;
    var totalReserve = 0.0;
    var totalPaper = 0.0;
    var totalRemaining = 0.0;
    final catLimits = <String, double>{};
    final catSpent = <String, double>{};
    final catBudgeted = <String, bool>{};
    final monthSummaries = <YearlyMonthSummary>[];
    String currency = 'USD';

    for (final snap in snapshots) {
      if (snap.currency.isNotEmpty) {
        currency = snap.currency;
      }
      final income = parseMoney(snap.postedIncome);
      final expenses = parseMoney(snap.netExpenses);
      final reserve = parseMoney(snap.reserveContribution);
      final paper = parseMoney(snap.paperCommitments);
      final remaining = parseMoney(snap.remainingCapacity);

      totalIncome += income;
      totalExpenses += expenses;
      totalReserve += reserve;
      totalPaper += paper;
      totalRemaining += remaining;

      monthSummaries.add(
        YearlyMonthSummary(
          month: snap.month,
          postedIncome: snap.postedIncome,
          netExpenses: snap.netExpenses,
          remainingAllowances: snap.remainingAllowances,
          reserveContribution: snap.reserveContribution,
          paperCommitments: snap.paperCommitments,
          remainingCapacity: snap.remainingCapacity,
          hasActivity: !snap.isEmptyPlan,
        ),
      );

      for (final cat in snap.categories) {
        catLimits[cat.category] = (catLimits[cat.category] ?? 0) + cat.limitValue;
        catSpent[cat.category] = (catSpent[cat.category] ?? 0) + cat.netSpentValue;
        catBudgeted[cat.category] =
            (catBudgeted[cat.category] ?? false) || cat.budgeted;
      }
    }

    final double savingsRate = totalIncome > 0
        ? (((totalIncome - totalExpenses).clamp(0.0, totalIncome)) /
                totalIncome) *
            100.0
        : 0.0;

    final categoryKeys = <String>{...catLimits.keys, ...catSpent.keys}.toList()
      ..sort();
    final topCategories = categoryKeys
        .map(
          (String name) {
            final lim = catLimits[name] ?? 0.0;
            final spent = catSpent[name] ?? 0.0;
            final rem = (lim - spent) > 0 ? (lim - spent) : 0.0;
            return CategoryBreakdown(
              category: name,
              limitAmount: lim.toStringAsFixed(2),
              netSpent: spent.toStringAsFixed(2),
              remainingAllowance: rem.toStringAsFixed(2),
              budgeted: catBudgeted[name] ?? false,
            );
          },
        )
        .toList()
      ..sort((a, b) => b.netSpentValue.compareTo(a.netSpentValue));

    return YearlyOverviewData(
      year: year,
      currency: currency,
      totalIncome: totalIncome.toStringAsFixed(2),
      totalExpenses: totalExpenses.toStringAsFixed(2),
      totalReserve: totalReserve.toStringAsFixed(2),
      totalPaperCommitments: totalPaper.toStringAsFixed(2),
      totalRemainingCapacity: totalRemaining.toStringAsFixed(2),
      savingsRatePct: savingsRate.toStringAsFixed(1),
      topCategories: topCategories,
      months: monthSummaries,
      updatedAt: DateTime.now().toUtc(),
    );
  }
}

@immutable
class CategoryLimitItem {
  const CategoryLimitItem({
    required this.category,
    required this.limitAmount,
  });

  final String category;
  final String limitAmount;

  factory CategoryLimitItem.fromJson(Map<String, dynamic> json) =>
      CategoryLimitItem(
        category: (json['category'] as String?) ?? '',
        limitAmount: _moneyString(json['limit_amount']),
      );

  Map<String, dynamic> toJson() => {
        'category': category,
        'limit_amount': limitAmount,
      };
}

@immutable
class MonthlyPlan {
  const MonthlyPlan({
    required this.id,
    required this.month,
    required this.currency,
    required this.reserveContribution,
    required this.categoryLimits,
    this.updatedAt,
  });

  final String id;
  final String month;
  final String currency;
  final String reserveContribution;
  final List<CategoryLimitItem> categoryLimits;
  final DateTime? updatedAt;

  factory MonthlyPlan.fromJson(Map<String, dynamic> json) {
    final rawLimits = json['category_limits'];
    final List<CategoryLimitItem> limits = rawLimits is List
        ? rawLimits
            .whereType<Map<String, dynamic>>()
            .map(CategoryLimitItem.fromJson)
            .toList(growable: false)
        : const <CategoryLimitItem>[];

    return MonthlyPlan(
      id: (json['id'] ?? '').toString(),
      month: (json['month'] as String?) ?? '',
      currency: (json['currency'] as String?) ?? 'USD',
      reserveContribution: _moneyString(json['reserve_contribution']),
      categoryLimits: limits,
      updatedAt: _parseDateTime(json['updated_at']),
    );
  }

  Map<String, dynamic> toJson() => {
        'id': id,
        'month': month,
        'currency': currency,
        'reserve_contribution': reserveContribution,
        'category_limits': categoryLimits.map((e) => e.toJson()).toList(),
        if (updatedAt != null) 'updated_at': updatedAt!.toUtc().toIso8601String(),
      };
}

@immutable
class LedgerTransaction {
  const LedgerTransaction({
    required this.id,
    required this.accountId,
    required this.type,
    required this.amount,
    required this.currency,
    required this.category,
    required this.occurredAt,
    required this.budgetMonth,
    this.note,
    this.reason,
    this.reversesTransactionId,
    this.reversedByTransactionId,
    this.isReversedFlag = false,
    required this.createdAt,
  });

  final String id;
  final String accountId;
  final String type; // 'income' | 'expense'
  final String amount;
  final String currency;
  final String category;
  final DateTime occurredAt;
  final String budgetMonth;
  final String? note;
  final String? reason;
  final String? reversesTransactionId;
  final String? reversedByTransactionId;
  final bool isReversedFlag;
  final DateTime createdAt;

  bool get isIncome => type == 'income';
  bool get isExpense => type == 'expense';
  bool get isReversal => reversesTransactionId != null;
  bool get isReversed => isReversedFlag || reversedByTransactionId != null;
  bool get canReverse => !isReversal && !isReversed;

  factory LedgerTransaction.fromJson(Map<String, dynamic> json) =>
      LedgerTransaction(
        id: json['id'].toString(),
        accountId: (json['account_id'] ?? '').toString(),
        type: (json['type'] as String?) ?? 'expense',
        amount: _moneyString(json['amount']),
        currency: (json['currency'] as String?) ?? 'USD',
        category: (json['category'] as String?) ?? 'uncategorized',
        occurredAt: _parseDateTime(json['occurred_at']) ?? DateTime.now().toUtc(),
        budgetMonth: (json['budget_month'] as String?) ?? '',
        note: json['note'] as String?,
        reason: json['reason'] as String?,
        reversesTransactionId: json['reverses_transaction_id']?.toString(),
        reversedByTransactionId: json['reversed_by_transaction_id']?.toString(),
        isReversedFlag: (json['is_reversed'] as bool?) ?? false,
        createdAt: _parseDateTime(json['created_at']) ?? DateTime.now().toUtc(),
      );

  Map<String, dynamic> toJson() => {
        'id': id,
        'account_id': accountId,
        'type': type,
        'amount': amount,
        'currency': currency,
        'category': category,
        'occurred_at': occurredAt.toUtc().toIso8601String(),
        'budget_month': budgetMonth,
        if (note != null) 'note': note,
        if (reason != null) 'reason': reason,
        if (reversesTransactionId != null)
          'reverses_transaction_id': reversesTransactionId,
        if (reversedByTransactionId != null)
          'reversed_by_transaction_id': reversedByTransactionId,
        'is_reversed': isReversed,
        'created_at': createdAt.toUtc().toIso8601String(),
      };
}

@immutable
class ReversalResult {
  const ReversalResult({
    required this.reversalId,
    required this.originalId,
    this.transaction,
  });

  final String reversalId;
  final String originalId;
  final LedgerTransaction? transaction;

  factory ReversalResult.fromJson(Map<String, dynamic> json) {
    final dynamic rawTx = json['transaction'];
    return ReversalResult(
      reversalId: (json['reversal_id'] ?? '').toString(),
      originalId: (json['original_id'] ?? '').toString(),
      transaction: rawTx is Map<String, dynamic>
          ? LedgerTransaction.fromJson(rawTx)
          : null,
    );
  }
}

@immutable
class DcaRule {
  const DcaRule({
    required this.id,
    required this.enabled,
    required this.amount,
    required this.cap,
    required this.symbol,
    required this.weekday,
    required this.localTime,
    required this.timezone,
    this.nextDueAt,
    this.updatedAt,
  });

  final String id;
  final bool enabled;
  final String amount;
  final String cap;
  final String symbol;
  final int weekday; // 0 = Monday .. 6 = Sunday
  final String localTime; // HH:MM
  final String timezone;
  final DateTime? nextDueAt;
  final DateTime? updatedAt;

  factory DcaRule.fromJson(Map<String, dynamic> json) => DcaRule(
        id: (json['id'] ?? '').toString(),
        enabled: (json['enabled'] as bool?) ?? false,
        amount: _moneyString(json['amount']),
        cap: _moneyString(json['cap']),
        symbol: (json['symbol'] as String?) ?? 'SPY',
        weekday: (json['weekday'] as num?)?.toInt() ?? 0,
        localTime: (json['local_time'] as String?) ?? '09:30',
        timezone: (json['timezone'] as String?) ?? 'Asia/Singapore',
        nextDueAt: _parseDateTime(json['next_due_at']),
        updatedAt: _parseDateTime(json['updated_at']),
      );

  Map<String, dynamic> toJson() => {
        'id': id,
        'enabled': enabled,
        'amount': amount,
        'cap': cap,
        'symbol': symbol,
        'weekday': weekday,
        'local_time': localTime,
        'timezone': timezone,
        if (nextDueAt != null) 'next_due_at': nextDueAt!.toUtc().toIso8601String(),
        if (updatedAt != null) 'updated_at': updatedAt!.toUtc().toIso8601String(),
      };
}

@immutable
class OrderEvent {
  const OrderEvent({
    required this.id,
    this.fromStatus,
    required this.toStatus,
    this.reasonCode,
    this.reasonMessage,
    this.correlationId,
    required this.createdAt,
  });

  final String id;
  final String? fromStatus;
  final String toStatus;
  final String? reasonCode;
  final String? reasonMessage;
  final String? correlationId;
  final DateTime createdAt;

  factory OrderEvent.fromJson(Map<String, dynamic> json) => OrderEvent(
        id: (json['id'] ?? '').toString(),
        fromStatus: json['from_status'] as String?,
        toStatus: (json['to_status'] as String?) ?? '',
        reasonCode: json['reason_code'] as String?,
        reasonMessage: json['reason_message'] as String?,
        correlationId: json['correlation_id'] as String?,
        createdAt: _parseDateTime(json['created_at']) ?? DateTime.now().toUtc(),
      );

  Map<String, dynamic> toJson() => {
        'id': id,
        if (fromStatus != null) 'from_status': fromStatus,
        'to_status': toStatus,
        if (reasonCode != null) 'reason_code': reasonCode,
        if (reasonMessage != null) 'reason_message': reasonMessage,
        if (correlationId != null) 'correlation_id': correlationId,
        'created_at': createdAt.toUtc().toIso8601String(),
      };
}

@immutable
class ExecutionOrder {
  const ExecutionOrder({
    required this.id,
    required this.occurrenceKey,
    required this.clientOrderId,
    required this.symbol,
    required this.budgetMonth,
    required this.requestedAmount,
    required this.reservedAmount,
    required this.filledAmount,
    this.filledQty,
    this.avgFillPrice,
    required this.status,
    this.rawBrokerStatus,
    this.reasonCode,
    this.reasonMessage,
    this.brokerOrderId,
    required this.scheduledFor,
    required this.createdAt,
    required this.updatedAt,
    this.events = const <OrderEvent>[],
  });

  final String id;
  final String occurrenceKey;
  final String clientOrderId;
  final String symbol;
  final String budgetMonth;
  final String requestedAmount;
  final String reservedAmount;
  final String filledAmount;
  final String? filledQty;
  final String? avgFillPrice;
  final String status;
  final String? rawBrokerStatus;
  final String? reasonCode;
  final String? reasonMessage;
  final String? brokerOrderId;
  final DateTime scheduledFor;
  final DateTime createdAt;
  final DateTime updatedAt;
  final List<OrderEvent> events;

  factory ExecutionOrder.fromJson(Map<String, dynamic> json) {
    final rawEvents = json['events'];
    final List<OrderEvent> parsedEvents = rawEvents is List
        ? rawEvents
            .whereType<Map<String, dynamic>>()
            .map(OrderEvent.fromJson)
            .toList(growable: false)
        : const <OrderEvent>[];

    return ExecutionOrder(
      id: json['id'].toString(),
      occurrenceKey: (json['occurrence_key'] as String?) ?? '',
      clientOrderId: (json['client_order_id'] as String?) ?? '',
      symbol: (json['symbol'] as String?) ?? 'SPY',
      budgetMonth: (json['budget_month'] as String?) ?? '',
      requestedAmount: _moneyString(json['requested_amount']),
      reservedAmount: _moneyString(json['reserved_amount']),
      filledAmount: _moneyString(json['filled_amount']),
      filledQty: json['filled_qty']?.toString(),
      avgFillPrice: json['avg_fill_price']?.toString(),
      status: (json['status'] as String?) ?? 'QUEUED',
      rawBrokerStatus: json['raw_broker_status'] as String?,
      reasonCode: json['reason_code'] as String?,
      reasonMessage: json['reason_message'] as String?,
      brokerOrderId: json['broker_order_id']?.toString(),
      scheduledFor:
          _parseDateTime(json['scheduled_for']) ?? DateTime.now().toUtc(),
      createdAt: _parseDateTime(json['created_at']) ?? DateTime.now().toUtc(),
      updatedAt: _parseDateTime(json['updated_at']) ?? DateTime.now().toUtc(),
      events: parsedEvents,
    );
  }

  Map<String, dynamic> toJson() => {
        'id': id,
        'occurrence_key': occurrenceKey,
        'client_order_id': clientOrderId,
        'symbol': symbol,
        'budget_month': budgetMonth,
        'requested_amount': requestedAmount,
        'reserved_amount': reservedAmount,
        'filled_amount': filledAmount,
        if (filledQty != null) 'filled_qty': filledQty,
        if (avgFillPrice != null) 'avg_fill_price': avgFillPrice,
        'status': status,
        if (rawBrokerStatus != null) 'raw_broker_status': rawBrokerStatus,
        if (reasonCode != null) 'reason_code': reasonCode,
        if (reasonMessage != null) 'reason_message': reasonMessage,
        if (brokerOrderId != null) 'broker_order_id': brokerOrderId,
        'scheduled_for': scheduledFor.toUtc().toIso8601String(),
        'created_at': createdAt.toUtc().toIso8601String(),
        'updated_at': updatedAt.toUtc().toIso8601String(),
        'events': events.map((e) => e.toJson()).toList(),
      };
}

@immutable
class PaginatedResult<T> {
  const PaginatedResult({
    required this.items,
    this.nextCursor,
  });

  final List<T> items;
  final String? nextCursor;

  factory PaginatedResult.fromJson(
    Map<String, dynamic> json,
    T Function(Map<String, dynamic>) itemParser,
  ) {
    final rawItems = json['items'];
    final List<T> parsed = rawItems is List
        ? rawItems
            .whereType<Map<String, dynamic>>()
            .map(itemParser)
            .toList(growable: false)
        : <T>[];
    return PaginatedResult<T>(
      items: parsed,
      nextCursor: json['next_cursor'] as String?,
    );
  }
}

/// Utility helpers for formatting USD decimal strings safely without float drift.
double parseMoney(String raw) {
  return double.tryParse(raw.trim()) ?? 0.0;
}

String formatUsd(String raw, {bool showPlus = false}) {
  final trimmed = raw.trim();
  final isNegative = trimmed.startsWith('-');
  final unsigned = isNegative ? trimmed.substring(1) : trimmed;
  final value = double.tryParse(unsigned);
  if (value == null) {
    return '\$$trimmed';
  }
  final fixed = value.toStringAsFixed(2);
  final parts = fixed.split('.');
  final whole = parts[0];
  final cents = parts[1];
  final buffer = StringBuffer();
  for (var i = 0; i < whole.length; i++) {
    final remaining = whole.length - i;
    if (i > 0 && remaining % 3 == 0) {
      buffer.write(',');
    }
    buffer.write(whole[i]);
  }
  final prefix = isNegative ? '-\$' : (showPlus && value > 0 ? '+\$' : '\$');
  return '$prefix$buffer.$cents';
}

String _moneyString(dynamic value) {
  if (value == null) return '0.00';
  if (value is String) return value;
  if (value is num) return value.toStringAsFixed(2);
  return value.toString();
}

DateTime? _parseDateTime(dynamic value) {
  if (value == null) return null;
  if (value is DateTime) return value;
  if (value is String && value.isNotEmpty) {
    return DateTime.tryParse(value);
  }
  return null;
}
