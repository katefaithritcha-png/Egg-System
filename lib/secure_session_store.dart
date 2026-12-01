import 'dart:convert';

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
  static const String _trustMapKey = 'egg_system.mfa_device_trusts_v2';

  static const FlutterSecureStorage _storage = FlutterSecureStorage(
    aOptions: AndroidOptions(encryptedSharedPreferences: true),
    iOptions: IOSOptions(accessibility: KeychainAccessibility.first_unlock),
  );

  /// In-memory mirror for the current tab/session (fast path).
  static String? _webMemoryToken;
  static String? _webMemoryTrust;
  static Map<String, Map<String, String>>? _memoryTrustMap;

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

  static String _normEmail(String? email) =>
      (email ?? '').trim().toLowerCase();

  static Map<String, Map<String, String>> _decodeTrustMap(String? raw) {
    final Map<String, Map<String, String>> out = <String, Map<String, String>>{};
    if (raw == null || raw.trim().isEmpty) {
      return out;
    }
    try {
      final Object? parsed = jsonDecode(raw);
      if (parsed is Map) {
        parsed.forEach((Object? key, Object? value) {
          final String email = _normEmail(key?.toString());
          if (email.isEmpty) {
            return;
          }
          if (value is Map) {
            final String token = '${value['token'] ?? ''}'.trim();
            final String expiresAt = '${value['expiresAt'] ?? ''}'.trim();
            if (token.isNotEmpty) {
              out[email] = <String, String>{
                'token': token,
                if (expiresAt.isNotEmpty) 'expiresAt': expiresAt,
              };
            }
          } else if (value is String && value.trim().isNotEmpty) {
            out[email] = <String, String>{'token': value.trim()};
          }
        });
      }
    } catch (_) {}
    return out;
  }

  static Future<Map<String, Map<String, String>>> _readTrustMap() async {
    if (_memoryTrustMap != null) {
      return Map<String, Map<String, String>>.from(_memoryTrustMap!);
    }
    final Map<String, Map<String, String>> merged =
        <String, Map<String, String>>{};
    try {
      final SharedPreferences prefs = await SharedPreferences.getInstance();
      merged.addAll(_decodeTrustMap(prefs.getString(_trustMapKey)));
    } catch (_) {}
    if (!kIsWeb) {
      try {
        final String? secureRaw = await _storage.read(key: _trustMapKey);
        merged.addAll(_decodeTrustMap(secureRaw));
      } catch (_) {}
    }
    _memoryTrustMap = Map<String, Map<String, String>>.from(merged);
    return merged;
  }

  static Future<void> _saveTrustMap(
    Map<String, Map<String, String>> map,
  ) async {
    _memoryTrustMap = Map<String, Map<String, String>>.from(map);
    final String encoded = jsonEncode(map);
    try {
      final SharedPreferences prefs = await SharedPreferences.getInstance();
      if (map.isEmpty) {
        await prefs.remove(_trustMapKey);
      } else {
        await prefs.setString(_trustMapKey, encoded);
      }
    } catch (_) {}
    if (!kIsWeb) {
      try {
        if (map.isEmpty) {
          await _storage.delete(key: _trustMapKey);
        } else {
          await _storage.write(key: _trustMapKey, value: encoded);
        }
      } catch (_) {}
    }
  }

  /// 15-day MFA device trust — stored per email so switching between Admin,
  /// Worker, and Sales on the same device keeps every account trusted.
  static Future<void> writeDeviceTrust(
    String token, {
    String? email,
    DateTime? expiresAt,
  }) async {
    final String value = token.trim();
    final String normalizedEmail = _normEmail(email);
    if (value.isEmpty) {
      await clearDeviceTrust(email: normalizedEmail.isEmpty ? null : normalizedEmail);
      return;
    }
    final DateTime expiry = expiresAt?.toUtc() ??
        DateTime.now().toUtc().add(const Duration(days: 15));
    final String expiryIso = expiry.toIso8601String();

    if (normalizedEmail.isNotEmpty) {
      final Map<String, Map<String, String>> map = await _readTrustMap();
      map[normalizedEmail] = <String, String>{
        'token': value,
        'expiresAt': expiryIso,
      };
      await _saveTrustMap(map);
    }

    // Keep legacy single-key mirror for older callers / fallback.
    _webMemoryTrust = value;
    try {
      final SharedPreferences prefs = await SharedPreferences.getInstance();
      await prefs.setString(_trustKey, value);
      await prefs.setString(_trustExpiresKey, expiryIso);
    } catch (_) {}
    if (!kIsWeb) {
      try {
        await _storage.write(key: _trustKey, value: value);
        await _storage.write(key: _trustExpiresKey, value: expiryIso);
      } catch (_) {}
    }
  }

  static Future<String?> readDeviceTrust({String? email}) async {
    final String normalizedEmail = _normEmail(email);
    if (normalizedEmail.isNotEmpty) {
      final Map<String, Map<String, String>> map = await _readTrustMap();
      final Map<String, String>? entry = map[normalizedEmail];
      final String token = (entry?['token'] ?? '').trim();
      if (token.isNotEmpty) {
        // Let the server enforce 15-day expiry in UTC so client clock skew
        // cannot delete a still-valid device trust token.
        return token;
      }
    }

    // Fallback to legacy single-key storage (first login after upgrade).
    String? token = _webMemoryTrust;
    if (token == null || token.isEmpty) {
      if (!kIsWeb) {
        try {
          token = await _storage.read(key: _trustKey);
        } catch (_) {}
      }
      if (token == null || token.isEmpty) {
        try {
          final SharedPreferences prefs = await SharedPreferences.getInstance();
          token = prefs.getString(_trustKey);
        } catch (_) {}
      }
      if (token != null && token.isNotEmpty) {
        _webMemoryTrust = token;
      }
    }
    if (token == null || token.isEmpty) {
      return null;
    }
    return token;
  }

  static Future<void> clearDeviceTrust({String? email}) async {
    final String normalizedEmail = _normEmail(email);
    if (normalizedEmail.isNotEmpty) {
      final Map<String, Map<String, String>> map = await _readTrustMap();
      map.remove(normalizedEmail);
      await _saveTrustMap(map);
      return;
    }
    _webMemoryTrust = null;
    _memoryTrustMap = <String, Map<String, String>>{};
    try {
      final SharedPreferences prefs = await SharedPreferences.getInstance();
      await prefs.remove(_trustKey);
      await prefs.remove(_trustExpiresKey);
      await prefs.remove(_trustMapKey);
    } catch (_) {}
    if (!kIsWeb) {
      try {
        await _storage.delete(key: _trustKey);
        await _storage.delete(key: _trustExpiresKey);
        await _storage.delete(key: _trustMapKey);
      } catch (_) {}
    }
  }
}
