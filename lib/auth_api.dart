import 'dart:convert';

import 'package:http/http.dart' as http;

class AuthException implements Exception {
  AuthException(
    this.message, {
    this.code,
    this.verificationCode,
    this.mfaRequired = false,
    this.smsSent = false,
    this.phoneMasked,
    this.otpChannel,
  });

  final String message;
  final String? code;
  final String? verificationCode;
  final bool mfaRequired;
  final bool smsSent;
  final String? phoneMasked;
  final String? otpChannel;

  bool get isSmsChannel =>
      (otpChannel ?? '').trim().toLowerCase() == 'sms' || smsSent;

  bool get isUnauthorized =>
      code == 'unauthorized' || code == 'invalid_credentials';

  bool get isUnverified =>
      code == 'email_unverified' ||
      code == 'unverified' ||
      code == 'unverified_email';

  bool get isMfaRequired {
    if (mfaRequired || code == 'mfa_required') {
      return true;
    }
    // Fallback when proxies strip `code` but keep the MFA message text.
    final String lower = message.toLowerCase();
    return lower.contains('6-digit') &&
        (lower.contains('sign') ||
            lower.contains('gmail') ||
            lower.contains('sms'));
  }

  @override
  String toString() => message;
}

class AuthSession {
  const AuthSession({
    required this.token,
    required this.expiresAt,
    this.idleTimeoutSeconds = 1800,
  });

  factory AuthSession.fromJson(Map<String, dynamic> json) {
    final String token = '${json['token'] ?? ''}'.trim();
    final String rawExpiry = '${json['expiresAt'] ?? ''}'.trim();
    // Flutter web JSON numbers are doubles — parse via num, never `as int`.
    final Object? idleRaw = json['idleTimeoutSeconds'];
    final int idle = idleRaw is num
        ? idleRaw.toInt()
        : int.tryParse('$idleRaw') ?? 1800;
    return AuthSession(
      token: token,
      expiresAt: DateTime.tryParse(rawExpiry)?.toUtc() ??
          DateTime.now().toUtc().add(const Duration(hours: 12)),
      idleTimeoutSeconds: idle > 0 ? idle : 1800,
    );
  }

  final String token;
  final DateTime expiresAt;
  final int idleTimeoutSeconds;
}

class AuthDeviceTrust {
  const AuthDeviceTrust({
    required this.token,
    this.expiresAt,
    this.intervalDays = 15,
  });

  factory AuthDeviceTrust.fromJson(Map<String, dynamic> json) {
    final String token = '${json['token'] ?? ''}'.trim();
    final String rawExpiry = '${json['expiresAt'] ?? ''}'.trim();
    final Object? daysRaw = json['intervalDays'];
    final int days = daysRaw is num
        ? daysRaw.toInt()
        : int.tryParse('$daysRaw') ?? 15;
    return AuthDeviceTrust(
      token: token,
      expiresAt: DateTime.tryParse(rawExpiry)?.toUtc(),
      intervalDays: days > 0 ? days : 15,
    );
  }

  final String token;
  final DateTime? expiresAt;
  final int intervalDays;
}

class AuthLoginResult {
  const AuthLoginResult({
    required this.user,
    required this.session,
    this.deviceTrust,
    this.mfaIntervalDays = 15,
    this.mfaSkipped = false,
  });

  final Map<String, dynamic> user;
  final AuthSession session;
  final AuthDeviceTrust? deviceTrust;
  final int mfaIntervalDays;
  final bool mfaSkipped;
}

class AuthMailResult {
  const AuthMailResult({
    required this.message,
    this.user,
    this.session,
    this.verificationCode,
    this.emailSent = false,
    this.smsSent = false,
    this.phoneMasked,
    this.otpChannel,
    this.mfaRequired = false,
  });

  final String message;
  final Map<String, dynamic>? user;
  final AuthSession? session;
  final String? verificationCode;
  final bool emailSent;
  final bool smsSent;
  final String? phoneMasked;
  final String? otpChannel;
  final bool mfaRequired;

  bool get signedIn =>
      user != null && session != null && session!.token.isNotEmpty;
}

class AuthApi {
  AuthApi({required this.baseUrl});

  final String baseUrl;

  Uri _uri(String path) => Uri.parse('$baseUrl$path');

  Map<String, String> _jsonHeaders({
    String? token,
    String? deviceTrustToken,
  }) {
    return <String, String>{
      'Content-Type': 'application/json',
      if (token != null && token.isNotEmpty) 'Authorization': 'Bearer $token',
      if (deviceTrustToken != null && deviceTrustToken.isNotEmpty)
        'X-Device-Trust': deviceTrustToken,
    };
  }

  AuthException _failure(http.Response response) {
    Map<String, dynamic> body = <String, dynamic>{};
    try {
      final Object? parsed = jsonDecode(response.body);
      if (parsed is Map) {
        body = Map<String, dynamic>.from(parsed);
      }
    } catch (_) {}
    final Object? rawCode = body['code'];
    final Object? rawVerify = body['verificationCode'] ?? body['token'];
    return AuthException(
      body['error'] as String? ?? 'Request failed (${response.statusCode})',
      code: rawCode?.toString(),
      verificationCode: rawVerify?.toString(),
      mfaRequired: body['mfaRequired'] == true ||
          rawCode?.toString() == 'mfa_required',
      smsSent: body['smsSent'] == true,
      phoneMasked: body['phoneMasked']?.toString(),
      otpChannel: body['otpChannel']?.toString(),
    );
  }

  Map<String, dynamic> _object(http.Response response) {
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw _failure(response);
    }
    if (response.body.isEmpty) {
      return <String, dynamic>{};
    }
    final Object? parsed = jsonDecode(response.body);
    if (parsed is Map) {
      return Map<String, dynamic>.from(parsed);
    }
    return <String, dynamic>{};
  }

  AuthLoginResult _loginResult(Map<String, dynamic> body) {
    final Object? user = body['user'];
    final Object? session = body['session'];
    if (user is! Map || session is! Map) {
      throw AuthException(
        body['error'] as String? ?? 'Sign-in did not return a session.',
        code: body['code'] as String?,
      );
    }
    final Object? trustRaw = body['deviceTrust'];
    return AuthLoginResult(
      user: Map<String, dynamic>.from(user),
      session: AuthSession.fromJson(Map<String, dynamic>.from(session)),
      deviceTrust: trustRaw is Map
          ? AuthDeviceTrust.fromJson(Map<String, dynamic>.from(trustRaw))
          : null,
      mfaIntervalDays: (body['mfaIntervalDays'] as num?)?.toInt() ?? 15,
      mfaSkipped: body['mfaSkipped'] == true,
    );
  }

  AuthMailResult _mailResult(Map<String, dynamic> body) {
    final Object? user = body['user'];
    final Object? session = body['session'];
    return AuthMailResult(
      message: body['message'] as String? ?? 'Check your email.',
      user: user is Map ? Map<String, dynamic>.from(user) : null,
      session: session is Map
          ? AuthSession.fromJson(Map<String, dynamic>.from(session))
          : null,
      verificationCode: body['verificationCode'] as String? ??
          body['token'] as String?,
      emailSent: body['emailSent'] == true,
      smsSent: body['smsSent'] == true,
      phoneMasked: body['phoneMasked'] as String?,
      otpChannel: body['otpChannel'] as String?,
      mfaRequired: body['mfaRequired'] == true || body['code'] == 'mfa_required',
    );
  }

  Future<AuthLoginResult> login({
    required String email,
    required String password,
    String? deviceTrustToken,
    // Login may send MFA email/SMS + Firestore; keep this generous.
    Duration timeout = const Duration(seconds: 30),
  }) async {
    final String trust = (deviceTrustToken ?? '').trim();
    final http.Response response = await http
        .post(
          _uri('/auth/login'),
          headers: _jsonHeaders(deviceTrustToken: trust),
          body: jsonEncode(<String, String>{
            'email': email,
            'password': password,
            if (trust.isNotEmpty) 'deviceTrustToken': trust,
          }),
        )
        .timeout(timeout);
    return _loginResult(_object(response));
  }

  Future<AuthLoginResult> me(
    String token, {
    Duration? timeout,
  }) async {
    final Future<http.Response> request = http.get(
      _uri('/auth/me'),
      headers: _jsonHeaders(token: token),
    );
    final http.Response response = timeout == null
        ? await request
        : await request.timeout(timeout);
    return _loginResult(_object(response));
  }

  Future<AuthMailResult> signup({
    required String name,
    required String email,
    required String password,
    String role = 'worker',
  }) async {
    final http.Response response = await http.post(
      _uri('/auth/signup'),
      headers: _jsonHeaders(),
      body: jsonEncode(<String, String>{
        'name': name,
        'email': email,
        'password': password,
        'role': role,
      }),
    );
    return _mailResult(_object(response));
  }

  Future<String> verifyEmail(String token) async {
    final http.Response response = await http.post(
      _uri('/auth/verify-email'),
      headers: _jsonHeaders(),
      body: jsonEncode(<String, String>{'token': token}),
    );
    final Map<String, dynamic> body = _object(response);
    return body['message'] as String? ?? 'Email verified.';
  }

  Future<AuthLoginResult> confirmFirebaseEmail({
    required String email,
    required String password,
  }) async {
    final http.Response response = await http.post(
      _uri('/auth/confirm-firebase-email'),
      headers: _jsonHeaders(),
      body: jsonEncode(<String, String>{
        'email': email,
        'password': password,
      }),
    );
    return _loginResult(_object(response));
  }

  Future<AuthLoginResult> verifyLogin(String code) async {
    final String digits = code.replaceAll(RegExp(r'\D'), '');
    final http.Response response = await http
        .post(
          _uri('/auth/verify-login'),
          headers: _jsonHeaders(),
          body: jsonEncode(<String, String>{
            'token': digits,
            'code': digits,
          }),
        )
        .timeout(const Duration(seconds: 25));
    return _loginResult(_object(response));
  }

  Future<AuthLoginResult> firebaseLogin({
    required String idToken,
    required String role,
    required bool setRole,
    String? deviceTrustToken,
  }) async {
    final String trust = (deviceTrustToken ?? '').trim();
    final http.Response response = await http
        .post(
          _uri('/auth/firebase-login'),
          headers: _jsonHeaders(deviceTrustToken: trust),
          body: jsonEncode(<String, Object>{
            'idToken': idToken,
            'role': role,
            'setRole': setRole,
            if (trust.isNotEmpty) 'deviceTrustToken': trust,
          }),
        )
        .timeout(const Duration(seconds: 12));
    return _loginResult(_object(response));
  }

  Future<AuthMailResult> resendVerification(
    String email, {
    String? password,
  }) async {
    final http.Response response = await http
        .post(
          _uri('/auth/resend-verification'),
          headers: _jsonHeaders(),
          body: jsonEncode(<String, String>{
            'email': email,
            if (password != null) 'password': password,
          }),
        )
        .timeout(const Duration(seconds: 12));
    return _mailResult(_object(response));
  }

  Future<String> forgotPassword(String email) async {
    final http.Response response = await http
        .post(
          _uri('/auth/forgot-password'),
          headers: _jsonHeaders(),
          body: jsonEncode(<String, String>{'email': email}),
        )
        .timeout(const Duration(seconds: 15));
    final Map<String, dynamic> body = _object(response);
    return body['message'] as String? ?? 'Reset email sent.';
  }

  Future<String> resetPassword({
    required String token,
    required String password,
  }) async {
    final http.Response response = await http
        .post(
          _uri('/auth/reset-password'),
          headers: _jsonHeaders(),
          body: jsonEncode(<String, String>{
            'token': token,
            'password': password,
          }),
        )
        .timeout(const Duration(seconds: 12));
    final Map<String, dynamic> body = _object(response);
    return body['message'] as String? ?? 'Password updated.';
  }

  Future<List<Map<String, dynamic>>> listUsers(String token) async {
    http.Response response = await http
        .get(
          _uri('/auth/users'),
          headers: _jsonHeaders(token: token),
        )
        .timeout(const Duration(seconds: 12));
    // One quick retry — farm front door can 502 briefly when CAM/TF is busy.
    if (response.statusCode == 502 || response.statusCode == 503) {
      await Future<void>.delayed(const Duration(milliseconds: 250));
      response = await http
          .get(
            _uri('/auth/users'),
            headers: _jsonHeaders(token: token),
          )
          .timeout(const Duration(seconds: 12));
    }
    final Map<String, dynamic> body = _object(response);
    final Object? raw = body['users'];
    if (raw is! List) {
      return <Map<String, dynamic>>[];
    }
    return raw
        .whereType<Map>()
        .map((Map row) => Map<String, dynamic>.from(row))
        .toList();
  }

  /// Admin creates a worker/seller in Firebase and gets back the auth code.
  Future<AuthMailResult> adminCreateUser({
    required String token,
    required String name,
    required String email,
    required String password,
    required String phone,
    required String role,
    String otpChannel = 'gmail',
  }) async {
    final Map<String, String> body = <String, String>{
      'name': name,
      'email': email,
      'password': password,
      'phone': phone,
      'role': role,
      'otpChannel': otpChannel.trim().toLowerCase() == 'sms' ? 'sms' : 'gmail',
    };
    http.Response response = await http.post(
      _uri('/auth/admin/create-user'),
      headers: _jsonHeaders(token: token),
      body: jsonEncode(body),
    );
    if (response.statusCode == 502 || response.statusCode == 503) {
      await Future<void>.delayed(const Duration(milliseconds: 250));
      response = await http
          .post(
            _uri('/auth/admin/create-user'),
            headers: _jsonHeaders(token: token),
            body: jsonEncode(body),
          )
          .timeout(const Duration(seconds: 20));
    }
    return _mailResult(_object(response));
  }

  Future<Map<String, dynamic>> adminUpdateUser({
    required String token,
    required String email,
    String? role,
    bool? disabled,
    String? phone,
    String? otpChannel,
  }) async {
    final Map<String, Object> body = <String, Object>{
      'email': email,
      if (role != null) 'role': role,
      if (disabled != null) 'disabled': disabled,
      if (phone != null) 'phone': phone,
      if (otpChannel != null)
        'otpChannel':
            otpChannel.trim().toLowerCase() == 'sms' ? 'sms' : 'gmail',
    };
    final http.Response response = await http.post(
      _uri('/auth/admin/update-user'),
      headers: _jsonHeaders(token: token),
      body: jsonEncode(body),
    );
    return _object(response);
  }

  Future<Map<String, dynamic>> fetchAuthHealth() async {
    final http.Response response = await http
        .get(_uri('/auth/health'), headers: _jsonHeaders())
        .timeout(const Duration(seconds: 12));
    return _object(response);
  }

  Future<Map<String, dynamic>> adminPhilsmsTest({
    required String token,
    String? phone,
  }) async {
    final http.Response response = await http
        .post(
          _uri('/auth/admin/philsms-test'),
          headers: _jsonHeaders(token: token),
          body: jsonEncode(<String, String>{
            if ((phone ?? '').trim().isNotEmpty) 'phone': phone!.trim(),
          }),
        )
        .timeout(const Duration(seconds: 20));
    return _object(response);
  }

  Future<Map<String, dynamic>> updatePhone({
    required String token,
    String? phone,
    String? otpChannel,
  }) async {
    final http.Response response = await http
        .post(
          _uri('/auth/update-phone'),
          headers: _jsonHeaders(token: token),
          body: jsonEncode(<String, String>{
            if (phone != null) 'phone': phone,
            if (otpChannel != null)
              'otpChannel':
                  otpChannel.trim().toLowerCase() == 'sms' ? 'sms' : 'gmail',
          }),
        )
        .timeout(const Duration(seconds: 15));
    return _object(response);
  }

  Future<Map<String, dynamic>> changePassword({
    required String token,
    required String currentPassword,
    required String newPassword,
  }) async {
    final http.Response response = await http.post(
      _uri('/auth/change-password'),
      headers: _jsonHeaders(token: token),
      body: jsonEncode(<String, String>{
        'currentPassword': currentPassword,
        'newPassword': newPassword,
      }),
    );
    final Map<String, dynamic> body = _object(response);
    final Object? user = body['user'];
    if (user is Map) {
      return Map<String, dynamic>.from(user);
    }
    return body;
  }

  Future<void> logout(String? token) async {
    if (token == null || token.isEmpty) {
      return;
    }
    try {
      await http.post(_uri('/auth/logout'), headers: _jsonHeaders(token: token));
    } catch (_) {}
  }

  Future<void> saveFarmSnapshot({
    required String token,
    required Map<String, dynamic> snapshot,
  }) async {
    final http.Response response = await http.put(
      _uri('/farm/snapshot'),
      headers: _jsonHeaders(token: token),
      body: jsonEncode(snapshot),
    );
    _object(response);
  }

  Future<Map<String, dynamic>?> loadFarmSnapshot(String token) async {
    final http.Response response = await http
        .get(
          _uri('/farm/snapshot'),
          headers: _jsonHeaders(token: token),
        )
        .timeout(const Duration(seconds: 8));
    if (response.statusCode == 404) {
      return null;
    }
    final Map<String, dynamic> body = _object(response);
    final Object? snapshot = body['snapshot'] ?? body['farm'];
    if (snapshot is Map) {
      return Map<String, dynamic>.from(snapshot);
    }
    return body;
  }

  /// Downloads the admin backup ZIP bytes from the backend.
  Future<({List<int> bytes, String fileName})> downloadFarmBackupZip(
    String token,
  ) async {
    final http.Response response = await http
        .get(
          _uri('/auth/admin/backup'),
          headers: <String, String>{
            if (token.isNotEmpty) 'Authorization': 'Bearer $token',
            'Accept': 'application/zip,application/json',
          },
        )
        .timeout(const Duration(seconds: 60));
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw _failure(response);
    }
    final String? disposition = response.headers['content-disposition'];
    String fileName = 'egg_system_backup.zip';
    if (disposition != null && disposition.contains('filename=')) {
      final String raw = disposition.split('filename=').last.trim();
      fileName = raw.replaceAll('"', '').split(';').first.trim();
      if (fileName.isEmpty) {
        fileName = 'egg_system_backup.zip';
      }
    }
    return (bytes: response.bodyBytes, fileName: fileName);
  }

  Future<Map<String, dynamic>> restoreFarmBackup({
    required String token,
    required Map<String, dynamic> backup,
  }) async {
    final http.Response response = await http
        .post(
          _uri('/auth/admin/restore'),
          headers: _jsonHeaders(token: token),
          body: jsonEncode(backup),
        )
        .timeout(const Duration(seconds: 60));
    return _object(response);
  }
}
