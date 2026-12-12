import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'models.dart';

/// Injectable storage abstraction so widget and unit tests can replace
/// `flutter_secure_storage` with an in-memory store.
abstract class SessionStorage {
  Future<AuthSession?> readSession();
  Future<void> writeSession(AuthSession session);
  Future<void> clearSession();
}

class SecureSessionStorage implements SessionStorage {
  SecureSessionStorage({FlutterSecureStorage? storage})
      : _storage = storage ??
            const FlutterSecureStorage(
              aOptions: AndroidOptions(encryptedSharedPreferences: true),
            );

  final FlutterSecureStorage _storage;

  static const String _keyAccessToken = 'cashflow_access_token';
  static const String _keyRefreshToken = 'cashflow_refresh_token';
  static const String _keyExpiresAt = 'cashflow_expires_at';
  static const String _keyUserId = 'cashflow_user_id';
  static const String _keyUserEmail = 'cashflow_user_email';
  static const String _keyUserTimezone = 'cashflow_user_timezone';

  @override
  Future<AuthSession?> readSession() async {
    final accessToken = await _storage.read(key: _keyAccessToken);
    final refreshToken = await _storage.read(key: _keyRefreshToken);
    final expiresAtRaw = await _storage.read(key: _keyExpiresAt);
    final userId = await _storage.read(key: _keyUserId);
    final userEmail = await _storage.read(key: _keyUserEmail);
    final userTimezone = await _storage.read(key: _keyUserTimezone);

    if (accessToken == null ||
        accessToken.isEmpty ||
        refreshToken == null ||
        refreshToken.isEmpty) {
      return null;
    }

    final expiresAt = expiresAtRaw != null
        ? DateTime.tryParse(expiresAtRaw)
        : null;

    return AuthSession(
      accessToken: accessToken,
      refreshToken: refreshToken,
      expiresAt: expiresAt ?? DateTime.now().toUtc(),
      user: UserProfile(
        id: userId ?? '',
        email: userEmail ?? '',
        timezone: userTimezone ?? 'UTC',
      ),
    );
  }

  @override
  Future<void> writeSession(AuthSession session) async {
    await Future.wait<void>([
      _storage.write(key: _keyAccessToken, value: session.accessToken),
      _storage.write(key: _keyRefreshToken, value: session.refreshToken),
      _storage.write(
        key: _keyExpiresAt,
        value: session.expiresAt.toUtc().toIso8601String(),
      ),
      _storage.write(key: _keyUserId, value: session.user.id),
      _storage.write(key: _keyUserEmail, value: session.user.email),
      _storage.write(key: _keyUserTimezone, value: session.user.timezone),
    ]);
  }

  @override
  Future<void> clearSession() async {
    await Future.wait<void>([
      _storage.delete(key: _keyAccessToken),
      _storage.delete(key: _keyRefreshToken),
      _storage.delete(key: _keyExpiresAt),
      _storage.delete(key: _keyUserId),
      _storage.delete(key: _keyUserEmail),
      _storage.delete(key: _keyUserTimezone),
    ]);
  }
}

/// In-memory [SessionStorage] implementation useful for widget tests and demos.
class InMemorySessionStorage implements SessionStorage {
  InMemorySessionStorage([AuthSession? initialSession])
      : _session = initialSession;

  AuthSession? _session;

  @override
  Future<AuthSession?> readSession() async => _session;

  @override
  Future<void> writeSession(AuthSession session) async {
    _session = session;
  }

  @override
  Future<void> clearSession() async {
    _session = null;
  }
}
