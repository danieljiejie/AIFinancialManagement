import 'package:dio/dio.dart';

import 'models.dart';

/// Abstract API contract for all 12 `/v1` endpoints.
/// Widget tests can inject a fake implementation without hitting HTTP.
abstract class CashflowApi {
  Future<AuthSession> login({
    required String email,
    required String password,
  });

  Future<AuthSession> refresh({
    required String refreshToken,
    UserProfile? existingUser,
  });

  Future<void> logout({required String refreshToken});

  Future<DashboardData> getDashboard({required String month});

  Future<YearlyOverviewData> getYearlyOverview({required int year});

  Future<MonthlyPlan> putBudget({
    required String month,
    required String reserveContribution,
    required List<CategoryLimitItem> categoryLimits,
    String currency = 'USD',
  });

  Future<PaginatedResult<LedgerTransaction>> listTransactions({
    required String month,
    String? cursor,
    int limit = 50,
  });

  Future<LedgerTransaction> createTransaction({
    required String type,
    required String amount,
    required String category,
    required DateTime occurredAt,
    String currency = 'USD',
    String? note,
    required String idempotencyKey,
  });

  Future<ReversalResult> reverseTransaction({
    required String transactionId,
    required String reason,
    required String idempotencyKey,
  });

  /// Returns `null` when the user has not configured a DCA rule (`404`).
  Future<DcaRule?> getDcaRule();

  Future<DcaRule> putDcaRule({
    required bool enabled,
    required String amount,
    required String cap,
    required String symbol,
    required int weekday,
    required String localTime,
    required String timezone,
  });

  Future<PaginatedResult<ExecutionOrder>> listOrders({
    String? status,
    String? cursor,
    int limit = 50,
  });

  Future<ExecutionOrder> getOrderDetail(String orderId);
}

class DioCashflowApi implements CashflowApi {
  DioCashflowApi({
    required String baseUrl,
    required AuthSession? Function() readSession,
    required Future<void> Function(AuthSession session) onSessionUpdated,
    required Future<void> Function() onAuthFailure,
    Dio? dio,
  })  : _readSession = readSession,
        _onSessionUpdated = onSessionUpdated,
        _onAuthFailure = onAuthFailure,
        _baseUrl = _normalizeBaseUrl(baseUrl) {
    final options = BaseOptions(
      baseUrl: '$_baseUrl/v1',
      connectTimeout: const Duration(seconds: 15),
      receiveTimeout: const Duration(seconds: 20),
      sendTimeout: const Duration(seconds: 15),
      headers: const {
        'Accept': 'application/json',
        'Content-Type': 'application/json',
      },
    );

    _dio = dio ?? Dio(options);
    _refreshDio = Dio(options);

    _dio.interceptors.add(
      QueuedInterceptorsWrapper(
        onRequest: (RequestOptions reqOptions, RequestInterceptorHandler handler) {
          if (!_isPublicAuthPath(reqOptions.path)) {
            final session = _readSession();
            if (session != null && session.accessToken.isNotEmpty) {
              reqOptions.headers['Authorization'] =
                  'Bearer ${session.accessToken}';
            }
          }
          handler.next(reqOptions);
        },
        onError: (DioException err, ErrorInterceptorHandler handler) async {
          final statusCode = err.response?.statusCode;
          final alreadyRetried = err.requestOptions.extra['_retried'] == true;
          final isAuthEndpoint = _isPublicAuthPath(err.requestOptions.path);

          if (statusCode == 401 && !alreadyRetried && !isAuthEndpoint) {
            final currentSession = _readSession();
            if (currentSession == null || currentSession.refreshToken.isEmpty) {
              await _onAuthFailure();
              handler.next(err);
              return;
            }

            // If another queued request already refreshed the access token,
            // retry immediately with the updated token.
            final sentAuth =
                err.requestOptions.headers['Authorization'] as String?;
            final latestAuth = 'Bearer ${currentSession.accessToken}';
            if (sentAuth != null && sentAuth != latestAuth) {
              try {
                final retryResponse = await _retryRequest(
                  err.requestOptions,
                  currentSession.accessToken,
                );
                handler.resolve(retryResponse);
                return;
              } on DioException catch (retryErr) {
                handler.next(retryErr);
                return;
              }
            }

            // Attempt exactly ONE refresh via POST /v1/auth/refresh.
            try {
              final refreshed = await refresh(
                refreshToken: currentSession.refreshToken,
                existingUser: currentSession.user,
              );
              await _onSessionUpdated(refreshed);
              final retryResponse = await _retryRequest(
                err.requestOptions,
                refreshed.accessToken,
              );
              handler.resolve(retryResponse);
              return;
            } catch (_) {
              await _onAuthFailure();
              handler.next(err);
              return;
            }
          }

          handler.next(err);
        },
      ),
    );
  }

  final String _baseUrl;
  final AuthSession? Function() _readSession;
  final Future<void> Function(AuthSession session) _onSessionUpdated;
  final Future<void> Function() _onAuthFailure;

  late final Dio _dio;
  late final Dio _refreshDio;

  static String _normalizeBaseUrl(String raw) {
    var trimmed = raw.trim();
    while (trimmed.endsWith('/')) {
      trimmed = trimmed.substring(0, trimmed.length - 1);
    }
    if (trimmed.endsWith('/v1')) {
      trimmed = trimmed.substring(0, trimmed.length - 3);
    }
    return trimmed;
  }

  bool _isPublicAuthPath(String path) {
    return path == '/auth/login' || path == '/auth/refresh';
  }

  Future<Response<dynamic>> _retryRequest(
    RequestOptions requestOptions,
    String newAccessToken,
  ) {
    final headers = Map<String, dynamic>.from(requestOptions.headers);
    headers['Authorization'] = 'Bearer $newAccessToken';
    final extra = Map<String, dynamic>.from(requestOptions.extra);
    extra['_retried'] = true;

    return _dio.request<dynamic>(
      requestOptions.path,
      data: requestOptions.data,
      queryParameters: requestOptions.queryParameters,
      cancelToken: requestOptions.cancelToken,
      onReceiveProgress: requestOptions.onReceiveProgress,
      onSendProgress: requestOptions.onSendProgress,
      options: Options(
        method: requestOptions.method,
        headers: headers,
        responseType: requestOptions.responseType,
        contentType: requestOptions.contentType,
        extra: extra,
      ),
    );
  }

  ApiError _mapError(DioException e) {
    final status = e.response?.statusCode;
    final data = e.response?.data;
    if (data is Map<String, dynamic>) {
      return ApiError.fromJson(data, statusCode: status);
    }

    if (e.type == DioExceptionType.connectionTimeout ||
        e.type == DioExceptionType.sendTimeout ||
        e.type == DioExceptionType.receiveTimeout) {
      return const ApiError(
        code: 'NETWORK_ERROR',
        message:
            'Request timed out. You can safely retry without creating duplicates.',
      );
    }

    if (e.type == DioExceptionType.connectionError) {
      return const ApiError(
        code: 'NETWORK_ERROR',
        message: 'Could not reach the server. Check your connection and retry.',
      );
    }

    return ApiError(
      code: 'HTTP_ERROR',
      message: e.message ?? 'Request failed.',
      statusCode: status,
    );
  }

  Map<String, dynamic> _asMap(dynamic data) {
    if (data is Map<String, dynamic>) {
      return data;
    }
    throw const ApiError(
      code: 'INVALID_RESPONSE',
      message: 'Unexpected response format from server.',
    );
  }

  @override
  Future<AuthSession> login({
    required String email,
    required String password,
  }) async {
    try {
      final response = await _dio.post<dynamic>(
        '/auth/login',
        data: {
          'email': email.trim(),
          'password': password,
        },
      );
      return AuthSession.fromJson(_asMap(response.data));
    } on DioException catch (e) {
      throw _mapError(e);
    }
  }

  @override
  Future<AuthSession> refresh({
    required String refreshToken,
    UserProfile? existingUser,
  }) async {
    try {
      final response = await _refreshDio.post<dynamic>(
        '/auth/refresh',
        data: {'refresh_token': refreshToken},
      );
      return AuthSession.fromJson(
        _asMap(response.data),
        fallbackUser: existingUser,
      );
    } on DioException catch (e) {
      throw _mapError(e);
    }
  }

  @override
  Future<void> logout({required String refreshToken}) async {
    try {
      await _dio.post<dynamic>(
        '/auth/logout',
        data: {'refresh_token': refreshToken},
      );
    } on DioException catch (e) {
      throw _mapError(e);
    }
  }

  @override
  Future<DashboardData> getDashboard({required String month}) async {
    try {
      final response = await _dio.get<dynamic>(
        '/dashboard',
        queryParameters: {'month': month},
      );
      return DashboardData.fromJson(_asMap(response.data));
    } on DioException catch (e) {
      throw _mapError(e);
    }
  }

  @override
  Future<YearlyOverviewData> getYearlyOverview({required int year}) async {
    try {
      final response = await _dio.get<dynamic>(
        '/dashboard/yearly',
        queryParameters: {'year': year},
      );
      return YearlyOverviewData.fromJson(_asMap(response.data));
    } on DioException catch (e) {
      if (e.response?.statusCode == 404) {
        // Graceful fallback if connected to an older backend container without
        // `/v1/dashboard/yearly`: fetch the 12 months in parallel.
        final snapshots = await Future.wait<DashboardData>(
          List<Future<DashboardData>>.generate(
            12,
            (int index) {
              final m = (index + 1).toString().padLeft(2, '0');
              return getDashboard(month: '$year-$m');
            },
          ),
        );
        return YearlyOverviewData.fromMonthlySnapshots(
          year: year,
          snapshots: snapshots,
        );
      }
      throw _mapError(e);
    }
  }

  @override
  Future<MonthlyPlan> putBudget({
    required String month,
    required String reserveContribution,
    required List<CategoryLimitItem> categoryLimits,
    String currency = 'USD',
  }) async {
    try {
      final response = await _dio.put<dynamic>(
        '/budgets/$month',
        data: {
          'currency': currency,
          'reserve_contribution': reserveContribution,
          'category_limits': categoryLimits.map((e) => e.toJson()).toList(),
        },
      );
      return MonthlyPlan.fromJson(_asMap(response.data));
    } on DioException catch (e) {
      throw _mapError(e);
    }
  }

  @override
  Future<PaginatedResult<LedgerTransaction>> listTransactions({
    required String month,
    String? cursor,
    int limit = 50,
  }) async {
    try {
      final response = await _dio.get<dynamic>(
        '/transactions',
        queryParameters: {
          'month': month,
          'limit': limit,
          if (cursor != null && cursor.isNotEmpty) 'cursor': cursor,
        },
      );
      return PaginatedResult<LedgerTransaction>.fromJson(
        _asMap(response.data),
        LedgerTransaction.fromJson,
      );
    } on DioException catch (e) {
      throw _mapError(e);
    }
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
    try {
      final response = await _dio.post<dynamic>(
        '/transactions',
        data: {
          'type': type,
          'amount': amount,
          'currency': currency,
          'category': category.trim(),
          'occurred_at': occurredAt.toUtc().toIso8601String(),
          if (note != null && note.trim().isNotEmpty) 'note': note.trim(),
        },
        options: Options(
          headers: {'Idempotency-Key': idempotencyKey},
        ),
      );
      return LedgerTransaction.fromJson(_asMap(response.data));
    } on DioException catch (e) {
      throw _mapError(e);
    }
  }

  @override
  Future<ReversalResult> reverseTransaction({
    required String transactionId,
    required String reason,
    required String idempotencyKey,
  }) async {
    try {
      final response = await _dio.post<dynamic>(
        '/transactions/$transactionId/reverse',
        data: {'reason': reason.trim()},
        options: Options(
          headers: {'Idempotency-Key': idempotencyKey},
        ),
      );
      return ReversalResult.fromJson(_asMap(response.data));
    } on DioException catch (e) {
      throw _mapError(e);
    }
  }

  @override
  Future<DcaRule?> getDcaRule() async {
    try {
      final response = await _dio.get<dynamic>('/rules/dca');
      return DcaRule.fromJson(_asMap(response.data));
    } on DioException catch (e) {
      final apiError = _mapError(e);
      if (apiError.isNotFound) {
        return null;
      }
      throw apiError;
    }
  }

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
    try {
      final response = await _dio.put<dynamic>(
        '/rules/dca',
        data: {
          'enabled': enabled,
          'amount': amount,
          'cap': cap,
          'symbol': symbol.trim().toUpperCase(),
          'weekday': weekday,
          'local_time': localTime,
          'timezone': timezone.trim(),
        },
      );
      return DcaRule.fromJson(_asMap(response.data));
    } on DioException catch (e) {
      throw _mapError(e);
    }
  }

  @override
  Future<PaginatedResult<ExecutionOrder>> listOrders({
    String? status,
    String? cursor,
    int limit = 50,
  }) async {
    try {
      final response = await _dio.get<dynamic>(
        '/orders',
        queryParameters: {
          'limit': limit,
          if (status != null && status.isNotEmpty) 'status': status,
          if (cursor != null && cursor.isNotEmpty) 'cursor': cursor,
        },
      );
      return PaginatedResult<ExecutionOrder>.fromJson(
        _asMap(response.data),
        ExecutionOrder.fromJson,
      );
    } on DioException catch (e) {
      throw _mapError(e);
    }
  }

  @override
  Future<ExecutionOrder> getOrderDetail(String orderId) async {
    try {
      final response = await _dio.get<dynamic>('/orders/$orderId');
      return ExecutionOrder.fromJson(_asMap(response.data));
    } on DioException catch (e) {
      throw _mapError(e);
    }
  }
}
