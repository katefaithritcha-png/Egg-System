import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Session token storage: Keystore/Keychain on mobile; SharedPreferences on web
/// so a browser refresh keeps you signed in.
class SecureSessionStore {
  SecureSessionStore._();

  static const String _key = 'egg_system.session_token';
  static const String _trustKey = 'egg_system.mfa_device_trust';
  static const String _trustExpiresKey = 'egg_system.mfa_device_trust_expires';

  static const FlutterSecureStorage _storage = FlutterSecureStorage(
    aOptions: AndroidOptions(encryptedSharedPreferences: true),
    iOptions: IOSOptions(accessibility: KeychainAccessibility.first_unlock),
  );

  /// In-memory mirror for the current tab (fast path).
  static String? _webMemoryToken;
  static String? _webMemoryTrust;
  static String? _webMemoryTrustExpires;

  static Future<void> write(String token) async {
    if (kIsWeb) {
      _webMemoryToken = token;
      final SharedPreferences prefs = await SharedPreferences.getInstance();
      await prefs.setString(_key, token);
      return;
    }
    await _storage.write(key: _key, value: token);
  }

  static Future<String?> read() async {
    if (kIsWeb) {
      if (_webMemoryToken != null && _webMemoryToken!.isNotEmpty) {
        return _webMemoryToken;
      }
      final SharedPreferences prefs = await SharedPreferences.getInstance();
      final String? stored = prefs.getString(_key);
      if (stored != null && stored.isNotEmpty) {
        _webMemoryToken = stored;
      }
      return stored;
    }
    return _storage.read(key: _key);
  }

  static Future<void> clear() async {
    if (kIsWeb) {
      _webMemoryToken = null;
      final SharedPreferences prefs = await SharedPreferences.getInstance();
      await prefs.remove(_key);
      return;
    }
    await _storage.delete(key: _key);
  }

  /// 15-day MFA device trust — survives logout so OTP is not required every sign-in.
  /// After [expiresAt], the next login must request a new SMS/Gmail code.
  static Future<void> writeDeviceTrust(
    String token, {
    DateTime? expiresAt,
  }) async {
    final String value = token.trim();
    if (value.isEmpty) {
      await clearDeviceTrust();
      return;
    }
    final DateTime expiry = expiresAt?.toUtc() ??
        DateTime.now().toUtc().add(const Duration(days: 15));
    final String expiryIso = expiry.toIso8601String();
    if (kIsWeb) {
      _webMemoryTrust = value;
      _webMemoryTrustExpires = expiryIso;
      final SharedPreferences prefs = await SharedPreferences.getInstance();
      await prefs.setString(_trustKey, value);
      await prefs.setString(_trustExpiresKey, expiryIso);
      return;
    }
    await _storage.write(key: _trustKey, value: value);
    await _storage.write(key: _trustExpiresKey, value: expiryIso);
  }

  static Future<String?> readDeviceTrust() async {
    final String? token;
    final String? expiryRaw;
    if (kIsWeb) {
      final SharedPreferences prefs = await SharedPreferences.getInstance();
      token = (_webMemoryTrust != null && _webMemoryTrust!.isNotEmpty)
          ? _webMemoryTrust
          : prefs.getString(_trustKey);
      expiryRaw = (_webMemoryTrustExpires != null &&
              _webMemoryTrustExpires!.isNotEmpty)
          ? _webMemoryTrustExpires
          : prefs.getString(_trustExpiresKey);
      if (token != null && token.isNotEmpty) {
        _webMemoryTrust = token;
      }
      if (expiryRaw != null && expiryRaw.isNotEmpty) {
        _webMemoryTrustExpires = expiryRaw;
      }
    } else {
      token = await _storage.read(key: _trustKey);
      expiryRaw = await _storage.read(key: _trustExpiresKey);
    }

    if (token == null || token.isEmpty) {
      return null;
    }

    // No stored expiry (legacy) → keep token; server still enforces 15 days.
    if (expiryRaw != null && expiryRaw.isNotEmpty) {
      final DateTime? expires = DateTime.tryParse(expiryRaw)?.toUtc();
      if (expires != null && !expires.isAfter(DateTime.now().toUtc())) {
        await clearDeviceTrust();
        return null;
      }
    }
    return token;
  }

  static Future<void> clearDeviceTrust() async {
    if (kIsWeb) {
      _webMemoryTrust = null;
      _webMemoryTrustExpires = null;
      final SharedPreferences prefs = await SharedPreferences.getInstance();
      await prefs.remove(_trustKey);
      await prefs.remove(_trustExpiresKey);
      return;
    }
    await _storage.delete(key: _trustKey);
    await _storage.delete(key: _trustExpiresKey);
  }
}
