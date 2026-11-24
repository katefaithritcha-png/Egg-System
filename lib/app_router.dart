import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'api_config.dart';
import 'app_state.dart';
import 'app_update.dart';
import 'auth_api.dart';
import 'csv_download.dart';
import 'egg_breakpoints.dart';
import 'iot_egg_reading.dart';
import 'flutter_conversion.dart';
import 'app_theme.dart';
import 'live_cam_mjpeg.dart';
import 'settings_screen.dart';

String _homeRoute(AppState appState) {
  return appState.isSales ? AppPaths.sales : AppPaths.dashboard;
}

class AppRouter {
  static final GlobalKey<NavigatorState> navigatorKey =
      GlobalKey<NavigatorState>();

  static final Set<String> _protectedRoutes = <String>{
    AppPaths.dashboard,
    AppPaths.production,
    AppPaths.grading,
    AppPaths.inventory,
    AppPaths.reports,
    AppPaths.profile,
    AppPaths.accounts,
    AppPaths.sales,
    AppPaths.settings,
  };

  static Route<dynamic> onGenerateRoute(
    RouteSettings settings,
    AppState appState,
  ) {
    final String path = FlutterConversion.normalize(settings.name);
    final String? redirectTarget = FlutterConversion.legacyRedirects[path];

    if (redirectTarget != null) {
      return _page(settings, RedirectScreen(from: path, to: redirectTarget));
    }

    if (path == AppPaths.auth) {
      return _page(settings, AuthScreen(appState: appState));
    }
    if (path == AppPaths.forgotPassword) {
      return _page(settings, ForgotPasswordScreen(appState: appState));
    }
    if (path == AppPaths.verifyEmail) {
      final Object? args = settings.arguments;
      String? email;
      String? password;
      String? verificationCode;
      String mode = 'verify';
      if (args is String) {
        email = args;
      } else if (args is Map) {
        email = args['email'] as String?;
        password = args['password'] as String?;
        verificationCode = args['verificationCode'] as String?;
        mode = (args['mode'] as String?)?.trim().isNotEmpty == true
            ? (args['mode'] as String).trim()
            : 'verify';
      }
      return _page(
        settings,
        VerifyEmailScreen(
          appState: appState,
          email: email,
          password: password,
          verificationCode: verificationCode,
          mode: mode,
        ),
      );
    }
    if (path == AppPaths.resetPassword) {
      return _page(settings, ResetPasswordScreen(appState: appState));
    }

    if (!_protectedRoutes.contains(path)) {
      return _page(
        settings,
        NotFoundScreen(appState: appState, requestedPath: path),
      );
    }

    if (!appState.isAuthenticated) {
      return _page(settings, AuthRequiredScreen(requestedPath: path));
    }

    // Seller desk: sales routes + Profile + Settings.
    if (appState.isSales &&
        path != AppPaths.sales &&
        path != AppPaths.profile &&
        path != AppPaths.settings &&
        path != AppPaths.reports) {
      return _page(settings, RedirectScreen(from: path, to: AppPaths.sales));
    }

    // Egg Sales desk is seller-only; admin uses dashboard sales widgets.
    if (path == AppPaths.sales && !appState.isSales) {
      return _page(
        settings,
        AccessDeniedScreen(appState: appState, requestedPath: path),
      );
    }

    // Worker floor: no Egg Sales desk / accounts / inventory.
    // Settings (theme) is available to every signed-in role.
    if (appState.isWorker &&
        (path == AppPaths.sales ||
            path == AppPaths.accounts ||
            path == AppPaths.inventory)) {
      return _page(
        settings,
        AccessDeniedScreen(appState: appState, requestedPath: path),
      );
    }

    if (path == AppPaths.reports && !appState.isAdmin && !appState.isSales) {
      return _page(
        settings,
        AccessDeniedScreen(appState: appState, requestedPath: path),
      );
    }

    // Accounts + inventory: sole admin Gmail only.
    if (FlutterConversion.adminOnlyRoutes.contains(path) && !appState.isAdmin) {
      return _page(
        settings,
        AccessDeniedScreen(appState: appState, requestedPath: path),
      );
    }

    switch (path) {
      case AppPaths.dashboard:
        return _page(settings, DashboardScreen(appState: appState));
      case AppPaths.production:
        return _page(settings, ProductionScreen(appState: appState));
      case AppPaths.grading:
        // QC lives inside Production — keep route for old bookmarks.
        return _page(settings, ProductionScreen(appState: appState));
      case AppPaths.inventory:
        return _page(settings, InventoryScreen(appState: appState));
      case AppPaths.reports:
        return _page(settings, ReportsScreen(appState: appState));
      case AppPaths.profile:
        return _page(settings, ProfileScreen(appState: appState));
      case AppPaths.accounts:
        return _page(settings, AccountScreen(appState: appState));
      case AppPaths.settings:
        return _page(
          settings,
          EggScaffold(
            appState: appState,
            title: 'Settings',
            selectedRoute: AppPaths.settings,
            body: SettingsBody(appState: appState),
          ),
        );
      case AppPaths.sales:
        return _page(settings, EggSalesScreen(appState: appState));
      default:
        return _page(
          settings,
          NotFoundScreen(appState: appState, requestedPath: path),
        );
    }
  }

  static MaterialPageRoute<void> _page(RouteSettings settings, Widget child) {
    return MaterialPageRoute<void>(
      settings: settings,
      builder: (BuildContext context) => child,
    );
  }
}

class RedirectScreen extends StatefulWidget {
  const RedirectScreen({super.key, required this.from, required this.to});

  final String from;
  final String to;

  @override
  State<RedirectScreen> createState() => _RedirectScreenState();
}

class _RedirectScreenState extends State<RedirectScreen> {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      Navigator.of(context).pushReplacementNamed(widget.to);
    });
  }

  @override
  Widget build(BuildContext context) {
    return _StatusScaffold(
      title: 'Redirecting',
      message: 'Legacy route ${widget.from} now points to ${widget.to}.',
      actionLabel: 'Go now',
      onPressed: () => Navigator.of(context).pushReplacementNamed(widget.to),
    );
  }
}

class AuthRequiredScreen extends StatefulWidget {
  const AuthRequiredScreen({super.key, required this.requestedPath});

  final String requestedPath;

  @override
  State<AuthRequiredScreen> createState() => _AuthRequiredScreenState();
}

class _AuthRequiredScreenState extends State<AuthRequiredScreen> {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      Navigator.of(context).pushReplacementNamed(AppPaths.auth);
    });
  }

  @override
  Widget build(BuildContext context) {
    return _StatusScaffold(
      title: 'Please sign in',
      message: 'Sign in to continue to SmartSort.',
      actionLabel: 'Sign in',
      onPressed: () =>
          Navigator.of(context).pushReplacementNamed(AppPaths.auth),
    );
  }
}

class AccessDeniedScreen extends StatelessWidget {
  const AccessDeniedScreen({
    super.key,
    required this.appState,
    required this.requestedPath,
  });

  final AppState appState;
  final String requestedPath;

  @override
  Widget build(BuildContext context) {
    return _StatusScaffold(
      title: 'This page isn’t available',
      message:
          'Your account doesn’t have access to this part of SmartSort. Ask an admin if you need it.',
      actionLabel: 'Back to Home',
      onPressed: () =>
          Navigator.of(context).pushReplacementNamed(AppPaths.dashboard),
    );
  }
}

class NotFoundScreen extends StatelessWidget {
  const NotFoundScreen({
    super.key,
    required this.appState,
    required this.requestedPath,
  });

  final AppState appState;
  final String requestedPath;

  @override
  Widget build(BuildContext context) {
    return EggScaffold(
      appState: appState,
      title: 'Page Not Found',
      selectedRoute: requestedPath,
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const Text(
            'We couldn’t find that page. It may have moved, or the link is outdated.',
            style: TextStyle(fontSize: 16, height: 1.4),
          ),
          const SizedBox(height: 24),
          const Text(
            'Try one of these:',
            style: TextStyle(fontWeight: FontWeight.bold),
          ),
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: FlutterConversion.primaryRoutes
                .map(
                  (String route) => ActionChip(
                    label: Text(
                      route == AppPaths.dashboard
                          ? 'Home'
                          : route == AppPaths.production
                          ? 'Production'
                          : route == AppPaths.inventory
                          ? 'Inventory'
                          : route == AppPaths.sales
                          ? 'Sales'
                          : route == AppPaths.reports
                          ? 'Reports'
                          : route == AppPaths.profile
                          ? 'Profile'
                          : route == AppPaths.settings
                          ? 'Settings'
                          : route == AppPaths.accounts
                          ? 'Accounts'
                          : route,
                    ),
                    onPressed: () =>
                        Navigator.of(context).pushReplacementNamed(route),
                  ),
                )
                .toList(),
          ),
        ],
      ),
    );
  }
}

String _extractAuthToken(String raw) {
  final String trimmed = raw.trim();
  if (trimmed.contains('token=')) {
    try {
      final String? fromQuery = Uri.parse(trimmed).queryParameters['token'];
      if (fromQuery != null && fromQuery.isNotEmpty) {
        return fromQuery;
      }
    } catch (_) {
      // Fall through and use the raw text.
    }
  }
  return trimmed;
}

String _digitsOnly(String raw) => raw.replaceAll(RegExp(r'\D'), '');

class _OtpCodeField extends StatelessWidget {
  const _OtpCodeField({
    required this.controller,
    required this.enabled,
    required this.onSubmitted,
  });

  final TextEditingController controller;
  final bool enabled;
  final VoidCallback onSubmitted;

  @override
  Widget build(BuildContext context) {
    return ValueListenableBuilder<TextEditingValue>(
      valueListenable: controller,
      builder: (BuildContext context, TextEditingValue value, _) {
        final String digits = _digitsOnly(value.text);
        return Stack(
          alignment: Alignment.center,
          children: <Widget>[
            Row(
              children: List<Widget>.generate(6, (int index) {
                final bool filled = index < digits.length;
                final bool active = index == digits.length && enabled;
                return Expanded(
                  child: AnimatedContainer(
                    duration: const Duration(milliseconds: 150),
                    height: 58,
                    margin: EdgeInsets.only(right: index == 5 ? 0 : 8),
                    decoration: BoxDecoration(
                      color: _AuthPalette.fieldBackground,
                      borderRadius: BorderRadius.circular(14),
                      border: Border.all(
                        color: active
                            ? _AuthPalette.primary
                            : filled
                            ? const Color(0x66EFB73E)
                            : _AuthPalette.border,
                        width: active ? 2 : 1,
                      ),
                    ),
                    alignment: Alignment.center,
                    child: Text(
                      filled ? digits[index] : '',
                      style: const TextStyle(
                        color: _AuthPalette.foreground,
                        fontSize: 24,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                  ),
                );
              }),
            ),
            Positioned.fill(
              child: Opacity(
                opacity: 0.02,
                child: TextField(
                  controller: controller,
                  enabled: enabled,
                  autofocus: true,
                  keyboardType: TextInputType.number,
                  textInputAction: TextInputAction.done,
                  style: const TextStyle(color: Colors.transparent),
                  cursorColor: Colors.transparent,
                  decoration: const InputDecoration(
                    border: InputBorder.none,
                    counterText: '',
                  ),
                  inputFormatters: <TextInputFormatter>[
                    FilteringTextInputFormatter.digitsOnly,
                    LengthLimitingTextInputFormatter(6),
                  ],
                  onSubmitted: (_) => onSubmitted(),
                ),
              ),
            ),
          ],
        );
      },
    );
  }
}

class AuthScreen extends StatefulWidget {
  const AuthScreen({super.key, required this.appState});

  final AppState appState;

  @override
  State<AuthScreen> createState() => _AuthScreenState();
}

class _AuthScreenState extends State<AuthScreen> {
  static const String _rememberEmailKey = 'auth.remember_email';
  static const Color _orange = Color(0xFFE8B423);
  static const Color _ink = Color(0xFFF7F3EA);
  static const Color _muted = Color(0xFFC8BBA8);
  static const Color _line = Color(0x33FFFFFF);

  final GlobalKey<FormState> _formKey = GlobalKey<FormState>();
  final TextEditingController _nameController = TextEditingController();
  final TextEditingController _emailController = TextEditingController();
  final TextEditingController _passwordController = TextEditingController();
  final TextEditingController _mfaCodeController = TextEditingController();

  // Public signup disabled — Admin creates worker accounts in Account Management.
  bool _obscurePassword = true;
  bool _rememberMe = false;
  bool _submitting = false;
  bool _awaitingMfa = false;
  String? _error;
  String? _info;

  @override
  void initState() {
    super.initState();
    _loadRememberedEmail();
  }

  @override
  void dispose() {
    _nameController.dispose();
    _emailController.dispose();
    _passwordController.dispose();
    _mfaCodeController.dispose();
    super.dispose();
  }

  Future<void> _loadRememberedEmail() async {
    final SharedPreferences prefs = await SharedPreferences.getInstance();
    final String? email = prefs.getString(_rememberEmailKey);
    if (!mounted || email == null || email.isEmpty) {
      return;
    }
    setState(() {
      _rememberMe = true;
      _emailController.text = email;
    });
  }

  Future<void> _persistRememberedEmail(String email) async {
    final SharedPreferences prefs = await SharedPreferences.getInstance();
    if (_rememberMe) {
      await prefs.setString(_rememberEmailKey, email);
    } else {
      await prefs.remove(_rememberEmailKey);
    }
  }

  void _openVerifyEmail({
    required String email,
    required String password,
    String? verificationCode,
    String? message,
    String mode = 'verify',
  }) {
    if (message != null && message.isNotEmpty) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(message)));
    }
    Navigator.of(context).pushNamed(
      AppPaths.verifyEmail,
      arguments: <String, String>{
        'email': email,
        'password': password,
        'mode': mode,
        if (verificationCode != null && verificationCode.isNotEmpty)
          'verificationCode': verificationCode,
      },
    );
  }

  void _enterMfaStep({String? presetCode, String? info}) {
    _mfaCodeController.text = (presetCode ?? '').trim();
    setState(() {
      _awaitingMfa = true;
      _error = null;
      _info =
          info ??
          'Almost there — enter the 6-digit code we sent to your Gmail.';
      _submitting = false;
    });
  }

  Future<void> _submit() async {
    final String email = _emailController.text.trim();
    final String password = _passwordController.text;

    // MFA step: skip Form validators (disabled email/password still re-validate
    // on some web builds and can block Finish sign-in silently).
    if (_awaitingMfa) {
      await _submitMfaCode(email: email, password: password);
      return;
    }

    final FormState? form = _formKey.currentState;
    if (form == null || !form.validate()) {
      return;
    }

    setState(() {
      _submitting = true;
      _error = null;
      _info = null;
    });

    try {
      // Public self-signup removed — only Admin creates worker accounts.
      await widget.appState.login(email: email, password: password);
      await _persistRememberedEmail(email);
      if (!mounted) {
        return;
      }
      Navigator.of(context).pushReplacementNamed(_homeRoute(widget.appState));
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      // Channel MFA after password (skipped for 15 days once this device is trusted).
      if (error.isMfaRequired ||
          error.code == 'email_delivery_failed' ||
          error.code == 'otp_delivery_failed' ||
          error.code == 'phone_required') {
        final bool sms =
            error.isSmsChannel ||
            ((error.phoneMasked ?? '').trim().isNotEmpty &&
                error.message.toLowerCase().contains('sms'));
        final String dest = sms
            ? ((error.phoneMasked ?? '').trim().isNotEmpty
                  ? error.phoneMasked!
                  : 'your phone')
            : email;
        _enterMfaStep(
          presetCode: error.verificationCode,
          info:
              error.code == 'otp_delivery_failed' ||
                  error.code == 'email_delivery_failed' ||
                  error.code == 'phone_required'
              ? error.message
              : sms
              ? 'Great — enter the 6-digit code sent by SMS to $dest. '
                    'This device will stay signed in for 15 days.'
              : 'Great — enter the 6-digit code sent to $email. '
                    'This device will stay signed in for 15 days.',
        );
        // _enterMfaStep already clears _submitting so the MFA fields are usable.
        return;
      }
      if (error.isUnverified) {
        final bool sms = error.isSmsChannel;
        _openVerifyEmail(
          email: email,
          password: password,
          verificationCode: error.verificationCode,
          mode: 'verify',
          message: sms
              ? 'Check your phone for the 6-digit code.'
              : 'Check $email for the 6-digit code — and Spam if you don’t see it.',
        );
        return;
      }
      setState(() => _error = error.message);
    } catch (error) {
      if (!mounted) {
        return;
      }
      setState(() {
        _error = error is AuthException
            ? error.message
            : 'Can’t connect right now. Check your internet and try again.';
      });
    } finally {
      if (mounted && !_awaitingMfa) {
        setState(() => _submitting = false);
      }
    }
  }

  Future<void> _submitMfaCode({
    required String email,
    required String password,
  }) async {
    final String code = _mfaCodeController.text.replaceAll(RegExp(r'\D'), '');
    if (code.length != 6) {
      setState(() => _error = 'Please enter all 6 digits from your code.');
      return;
    }
    setState(() {
      _submitting = true;
      _error = null;
    });
    try {
      await widget.appState.completeLoginWithCode(code, password: password);
      await _persistRememberedEmail(email);
      if (!mounted) {
        return;
      }
      Navigator.of(context).pushReplacementNamed(_homeRoute(widget.appState));
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      setState(() {
        _info = null;
        _error = error.message;
      });
    } catch (error) {
      if (!mounted) {
        return;
      }
      final String detail = error.toString();
      setState(() {
        _info = null;
        _error = detail.contains('TimeoutException')
            ? 'That took a little too long. Wait a moment, then try the newest code.'
            : detail.contains('SocketException') ||
                  detail.contains('ClientException') ||
                  detail.contains('Failed to fetch')
            ? 'Can’t connect right now. Check your internet and try again.'
            : 'That code didn’t work. Double-check the newest one and try again.';
      });
    } finally {
      if (mounted) {
        setState(() => _submitting = false);
      }
    }
  }

  Future<void> _resendMfaCode() async {
    final String email = _emailController.text.trim();
    final String password = _passwordController.text;
    if (email.isEmpty) {
      setState(() => _error = 'Please enter your Gmail first.');
      return;
    }
    setState(() {
      _submitting = true;
      _error = null;
    });
    try {
      final AuthMailResult result = await widget.appState.resendVerification(
        email,
        password: password,
      );
      if (!mounted) {
        return;
      }
      // Always clear the old digits — a resend invalidates the previous code.
      if ((result.verificationCode ?? '').trim().isNotEmpty) {
        _mfaCodeController.text = result.verificationCode!.trim();
      } else {
        _mfaCodeController.clear();
      }
      final bool sms =
          result.smsSent ||
          (result.otpChannel ?? '').trim().toLowerCase() == 'sms';
      final String dest = sms
          ? ((result.phoneMasked ?? '').trim().isNotEmpty
                ? result.phoneMasked!
                : 'your phone')
          : email;
      setState(() {
        _error = null;
        _info = sms
            ? 'We sent a fresh code by SMS to $dest. Use the newest one.'
            : 'We sent a fresh code to $email. Use the newest one from Gmail (check Spam too).';
      });
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _error = error.message);
    } catch (_) {
      if (!mounted) {
        return;
      }
      setState(
        () =>
            _error = 'Couldn’t resend just now. Please try again in a moment.',
      );
    } finally {
      if (mounted) {
        setState(() => _submitting = false);
      }
    }
  }

  String? _validateNewPassword(String password) {
    if (password.length < 8) {
      return 'Minimum 8 characters';
    }
    if (!RegExp(r'[A-Za-z]').hasMatch(password)) {
      return 'Include a letter';
    }
    if (!RegExp(r'\d').hasMatch(password)) {
      return 'Include a number';
    }
    return null;
  }

  String? _validateEmail(String? value) {
    final String trimmed = value?.trim() ?? '';
    if (trimmed.isEmpty) {
      return 'Email is required';
    }
    if (!AppState.isRealGmail(trimmed)) {
      return 'Only @gmail.com is allowed (no Yahoo, Outlook, etc.)';
    }
    return null;
  }

  InputDecoration _fieldDecoration({
    required IconData icon,
    required String hintText,
    Widget? suffixIcon,
  }) {
    final OutlineInputBorder border = OutlineInputBorder(
      borderRadius: BorderRadius.circular(10),
      borderSide: const BorderSide(color: _line),
    );
    return InputDecoration(
      hintText: hintText,
      hintStyle: const TextStyle(color: Color(0xFFB7AA9A), fontSize: 15),
      prefixIcon: Icon(icon, color: const Color(0xFFB7AA9A), size: 20),
      suffixIcon: suffixIcon,
      filled: true,
      fillColor: const Color(0xFF3A322B),
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 16),
      enabledBorder: border,
      focusedBorder: border.copyWith(
        borderSide: const BorderSide(color: _orange, width: 1.4),
      ),
      errorBorder: border.copyWith(
        borderSide: const BorderSide(color: Color(0xFFEF4444)),
      ),
      focusedErrorBorder: border.copyWith(
        borderSide: const BorderSide(color: Color(0xFFEF4444), width: 1.4),
      ),
    );
  }

  Widget _fieldLabel(String text) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Text(
        text,
        style: const TextStyle(
          color: _ink,
          fontSize: 14,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final EdgeInsets viewInsets = MediaQuery.viewInsetsOf(context);
    return Scaffold(
      backgroundColor: const Color(0xFF1A120C),
      resizeToAvoidBottomInset: true,
      body: Stack(
        fit: StackFit.expand,
        children: <Widget>[
          const _FactoryBackdrop(),
          SafeArea(
            child: LayoutBuilder(
              builder: (BuildContext context, BoxConstraints constraints) {
                final double formWidth = constraints.maxWidth
                    .clamp(0, 420)
                    .toDouble();
                return SingleChildScrollView(
                  padding: EdgeInsets.fromLTRB(
                    20,
                    12,
                    20,
                    12 + viewInsets.bottom,
                  ),
                  child: ConstrainedBox(
                    constraints: BoxConstraints(
                      minHeight: constraints.maxHeight - 24,
                    ),
                    child: Center(
                      child: SizedBox(
                        width: formWidth,
                        child: Column(
                          mainAxisAlignment: MainAxisAlignment.center,
                          mainAxisSize: MainAxisSize.min,
                          children: <Widget>[
                            // Brand icon sits on the card — one leveled block.
                            DecoratedBox(
                              decoration: BoxDecoration(
                                color: const Color(0xD9241C16),
                                borderRadius: BorderRadius.circular(22),
                                border: Border.all(
                                  color: const Color(0x33FFFFFF),
                                ),
                                boxShadow: const <BoxShadow>[
                                  BoxShadow(
                                    color: Color(0x66000000),
                                    blurRadius: 28,
                                    offset: Offset(0, 12),
                                  ),
                                ],
                              ),
                              child: Padding(
                                padding: const EdgeInsets.fromLTRB(
                                  24,
                                  22,
                                  24,
                                  22,
                                ),
                                child: Form(
                                  key: _formKey,
                                  child: Column(
                                    crossAxisAlignment:
                                        CrossAxisAlignment.stretch,
                                    children: <Widget>[
                                      Center(
                                        child: ClipOval(
                                          child: Image.asset(
                                            'assets/egg-logo.png',
                                            width: 64,
                                            height: 64,
                                            fit: BoxFit.cover,
                                          ),
                                        ),
                                      ),
                                      const SizedBox(height: 10),
                                      const Text(
                                        'SMARTSORT',
                                        textAlign: TextAlign.center,
                                        style: TextStyle(
                                          color: Color(0xFFE8B84A),
                                          fontSize: 24,
                                          fontWeight: FontWeight.w800,
                                          letterSpacing: 1.4,
                                        ),
                                      ),
                                      const SizedBox(height: 4),
                                      const Text(
                                        'Egg sizing, sorting & inventory — made simple',
                                        textAlign: TextAlign.center,
                                        style: TextStyle(
                                          color: Color(0xFFE8B84A),
                                          fontSize: 11,
                                          fontWeight: FontWeight.w600,
                                          letterSpacing: 0.1,
                                        ),
                                      ),
                                      const SizedBox(height: 18),
                                      Text(
                                        _awaitingMfa
                                            ? 'One more step'
                                            : 'Welcome back',
                                        textAlign: TextAlign.center,
                                        style: const TextStyle(
                                          color: _ink,
                                          fontSize: 26,
                                          fontWeight: FontWeight.w800,
                                          height: 1.15,
                                        ),
                                      ),
                                      const SizedBox(height: 6),
                                      Text(
                                        _awaitingMfa
                                            ? 'Enter the code from your Gmail to finish signing in'
                                            : 'Sign in to continue to your farm dashboard',
                                        textAlign: TextAlign.center,
                                        style: const TextStyle(
                                          color: _muted,
                                          fontSize: 14,
                                          height: 1.3,
                                        ),
                                      ),
                                      const SizedBox(height: 24),
                                      _fieldLabel('Email'),
                                      TextFormField(
                                        controller: _emailController,
                                        enabled: !_awaitingMfa,
                                        keyboardType:
                                            TextInputType.emailAddress,
                                        textInputAction: TextInputAction.next,
                                        cursorColor: _orange,
                                        style: const TextStyle(
                                          color: Colors.white,
                                          fontSize: 15,
                                        ),
                                        validator: _validateEmail,
                                        decoration: _fieldDecoration(
                                          icon: Icons.mail_outline_rounded,
                                          hintText: 'yourname@gmail.com',
                                        ),
                                      ),
                                      const SizedBox(height: 16),
                                      _fieldLabel('Password'),
                                      TextFormField(
                                        controller: _passwordController,
                                        enabled: !_awaitingMfa,
                                        obscureText: _obscurePassword,
                                        textInputAction: _awaitingMfa
                                            ? TextInputAction.next
                                            : TextInputAction.done,
                                        cursorColor: _orange,
                                        style: const TextStyle(
                                          color: Colors.white,
                                          fontSize: 15,
                                        ),
                                        onFieldSubmitted: (_) {
                                          if (!_awaitingMfa) {
                                            _submit();
                                          }
                                        },
                                        validator: (String? value) {
                                          if ((value ?? '').isEmpty) {
                                            return 'Please enter your password';
                                          }
                                          return null;
                                        },
                                        decoration: _fieldDecoration(
                                          icon: Icons.lock_outline_rounded,
                                          hintText: 'Your password',
                                          suffixIcon: IconButton(
                                            onPressed: () {
                                              setState(() {
                                                _obscurePassword =
                                                    !_obscurePassword;
                                              });
                                            },
                                            icon: Icon(
                                              _obscurePassword
                                                  ? Icons.visibility_outlined
                                                  : Icons
                                                        .visibility_off_outlined,
                                              color: const Color(0xFFB7AA9A),
                                              size: 20,
                                            ),
                                          ),
                                        ),
                                      ),
                                      if (_awaitingMfa) ...<Widget>[
                                        const SizedBox(height: 16),
                                        _fieldLabel('Sign-in code'),
                                        TextFormField(
                                          controller: _mfaCodeController,
                                          keyboardType: TextInputType.number,
                                          textInputAction: TextInputAction.done,
                                          cursorColor: _orange,
                                          maxLength: 6,
                                          style: const TextStyle(
                                            color: Colors.white,
                                            fontSize: 22,
                                            fontWeight: FontWeight.w700,
                                            letterSpacing: 8,
                                          ),
                                          inputFormatters: <TextInputFormatter>[
                                            FilteringTextInputFormatter
                                                .digitsOnly,
                                            LengthLimitingTextInputFormatter(6),
                                          ],
                                          onFieldSubmitted: (_) => _submit(),
                                          decoration: _fieldDecoration(
                                            icon: Icons.pin_outlined,
                                            hintText: '6-digit code',
                                          ).copyWith(counterText: ''),
                                        ),
                                      ],
                                      if (!_awaitingMfa) ...<Widget>[
                                        const SizedBox(height: 8),
                                        Wrap(
                                          spacing: 8,
                                          runSpacing: 4,
                                          crossAxisAlignment:
                                              WrapCrossAlignment.center,
                                          alignment: WrapAlignment.spaceBetween,
                                          children: <Widget>[
                                            Row(
                                              mainAxisSize: MainAxisSize.min,
                                              children: <Widget>[
                                                SizedBox(
                                                  width: 22,
                                                  height: 22,
                                                  child: Checkbox(
                                                    value: _rememberMe,
                                                    onChanged: (bool? value) {
                                                      setState(
                                                        () => _rememberMe =
                                                            value ?? false,
                                                      );
                                                    },
                                                    activeColor: _orange,
                                                    side: const BorderSide(
                                                      color: Color(0xFFB7AA9A),
                                                    ),
                                                    materialTapTargetSize:
                                                        MaterialTapTargetSize
                                                            .shrinkWrap,
                                                    visualDensity:
                                                        VisualDensity.compact,
                                                  ),
                                                ),
                                                const SizedBox(width: 8),
                                                const Text(
                                                  'Remember me',
                                                  style: TextStyle(
                                                    color: _muted,
                                                    fontSize: 14,
                                                  ),
                                                ),
                                              ],
                                            ),
                                            TextButton(
                                              onPressed: () =>
                                                  Navigator.of(
                                                    context,
                                                  ).pushNamed(
                                                    AppPaths.forgotPassword,
                                                  ),
                                              style: TextButton.styleFrom(
                                                foregroundColor: _orange,
                                                padding:
                                                    const EdgeInsets.symmetric(
                                                      horizontal: 4,
                                                    ),
                                              ),
                                              child: const Text(
                                                'Forgot Password?',
                                                style: TextStyle(
                                                  color: _orange,
                                                  fontWeight: FontWeight.w600,
                                                  fontSize: 14,
                                                ),
                                              ),
                                            ),
                                          ],
                                        ),
                                      ],
                                      if (_info != null) ...<Widget>[
                                        const SizedBox(height: 10),
                                        Text(
                                          _info!,
                                          textAlign: TextAlign.center,
                                          style: const TextStyle(
                                            color: Color(0xFFE8B84A),
                                            height: 1.35,
                                            fontSize: 13.5,
                                          ),
                                        ),
                                      ],
                                      if (_error != null) ...<Widget>[
                                        const SizedBox(height: 8),
                                        Text(
                                          _error!,
                                          textAlign: TextAlign.center,
                                          style: const TextStyle(
                                            color: Color(0xFFDC2626),
                                            height: 1.35,
                                          ),
                                        ),
                                      ],
                                      const SizedBox(height: 16),
                                      FilledButton(
                                        onPressed: _submitting ? null : _submit,
                                        style: FilledButton.styleFrom(
                                          backgroundColor: _orange,
                                          foregroundColor: const Color(
                                            0xFF2A2118,
                                          ),
                                          disabledBackgroundColor: _orange
                                              .withValues(alpha: 0.55),
                                          padding: const EdgeInsets.symmetric(
                                            vertical: 16,
                                          ),
                                          shape: RoundedRectangleBorder(
                                            borderRadius: BorderRadius.circular(
                                              10,
                                            ),
                                          ),
                                          textStyle: const TextStyle(
                                            fontSize: 16,
                                            fontWeight: FontWeight.w700,
                                          ),
                                        ),
                                        child: _submitting
                                            ? const SizedBox(
                                                width: 22,
                                                height: 22,
                                                child:
                                                    CircularProgressIndicator(
                                                      strokeWidth: 2.4,
                                                      color: Color(0xFF2A2118),
                                                    ),
                                              )
                                            : Text(
                                                _awaitingMfa
                                                    ? 'Finish signing in'
                                                    : 'Sign in',
                                              ),
                                      ),
                                      if (!_awaitingMfa) ...<Widget>[
                                        const SizedBox(height: 8),
                                        TextButton.icon(
                                          onPressed: _submitting
                                              ? null
                                              : () {
                                                  unawaited(
                                                    AppUpdateService.openDownloadPage(),
                                                  );
                                                },
                                          icon: const Icon(
                                            Icons.android_rounded,
                                            color: _orange,
                                          ),
                                          label: const Text(
                                            'Get the Android app',
                                            style: TextStyle(color: _orange),
                                          ),
                                        ),
                                      ],
                                      if (_awaitingMfa) ...<Widget>[
                                        const SizedBox(height: 4),
                                        TextButton(
                                          onPressed: _submitting
                                              ? null
                                              : _resendMfaCode,
                                          child: const Text(
                                            'Send a new code',
                                            style: TextStyle(color: _muted),
                                          ),
                                        ),
                                        TextButton(
                                          onPressed: _submitting
                                              ? null
                                              : () {
                                                  setState(() {
                                                    _awaitingMfa = false;
                                                    _mfaCodeController.clear();
                                                    _info = null;
                                                    _error = null;
                                                  });
                                                },
                                          child: const Text(
                                            'Back',
                                            style: TextStyle(color: _orange),
                                          ),
                                        ),
                                      ],
                                    ],
                                  ),
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}

class ForgotPasswordScreen extends StatefulWidget {
  const ForgotPasswordScreen({super.key, required this.appState});

  final AppState appState;

  @override
  State<ForgotPasswordScreen> createState() => _ForgotPasswordScreenState();
}

class _ForgotPasswordScreenState extends State<ForgotPasswordScreen> {
  final GlobalKey<FormState> _formKey = GlobalKey<FormState>();
  final TextEditingController _emailController = TextEditingController();
  bool _submitting = false;
  String? _message;
  String? _error;

  @override
  void dispose() {
    _emailController.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (!(_formKey.currentState?.validate() ?? false)) {
      return;
    }
    setState(() {
      _submitting = true;
      _error = null;
      _message = null;
    });
    try {
      final String message = await widget.appState.forgotPassword(
        _emailController.text.trim(),
      );
      if (!mounted) {
        return;
      }
      setState(() => _message = message);
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(message)));
      Navigator.of(context).pushNamed(AppPaths.resetPassword);
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _error = error.message);
    } catch (_) {
      if (!mounted) {
        return;
      }
      setState(
        () => _error =
            'Can’t connect right now. Check your internet and try again.',
      );
    } finally {
      if (mounted) {
        setState(() => _submitting = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return _AuthFormScaffold(
      title: 'Reset password',
      child: Form(
        key: _formKey,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            const Text(
              'Enter your email. If an account exists, we will send a 6-digit reset code that expires in one hour.',
              textAlign: TextAlign.center,
              style: TextStyle(
                color: _AuthPalette.mutedForeground,
                height: 1.45,
              ),
            ),
            const SizedBox(height: 18),
            _AuthTextField(
              controller: _emailController,
              hintText: 'Email',
              prefixIcon: Icons.mail_outline_rounded,
              keyboardType: TextInputType.emailAddress,
              textInputAction: TextInputAction.done,
              onFieldSubmitted: (_) => _submit(),
              validator: (String? value) {
                final String trimmed = value?.trim() ?? '';
                if (trimmed.isEmpty) {
                  return 'Enter a valid email';
                }
                if (!AppState.isRealGmail(trimmed)) {
                  return 'Only @gmail.com is allowed (no Yahoo, Outlook, etc.)';
                }
                return null;
              },
            ),
            if (_error != null) ...<Widget>[
              const SizedBox(height: 12),
              Text(
                _error!,
                textAlign: TextAlign.center,
                style: const TextStyle(color: Color(0xFFED6A5A)),
              ),
            ],
            if (_message != null) ...<Widget>[
              const SizedBox(height: 12),
              Text(
                _message!,
                textAlign: TextAlign.center,
                style: const TextStyle(
                  color: _AuthPalette.foreground,
                  height: 1.4,
                ),
              ),
            ],
            const SizedBox(height: 18),
            FilledButton(
              onPressed: _submitting ? null : _submit,
              style: FilledButton.styleFrom(
                backgroundColor: _AuthPalette.primary,
                foregroundColor: _AuthPalette.primaryForeground,
                padding: const EdgeInsets.symmetric(vertical: 16),
              ),
              child: Text(_submitting ? 'Sending…' : 'Send reset code'),
            ),
            TextButton(
              onPressed: () =>
                  Navigator.of(context).pushNamed(AppPaths.resetPassword),
              child: const Text(
                'Already have a reset code?',
                style: TextStyle(color: _AuthPalette.mutedForeground),
              ),
            ),
            TextButton(
              onPressed: () => Navigator.of(context).pop(),
              child: const Text(
                'Back to sign in',
                style: TextStyle(color: _AuthPalette.primary),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class VerifyEmailScreen extends StatefulWidget {
  const VerifyEmailScreen({
    super.key,
    required this.appState,
    this.email,
    this.password,
    this.verificationCode,
    this.mode = 'verify',
  });

  final AppState appState;
  final String? email;
  final String? password;
  final String? verificationCode;

  /// `login` = 2-step MFA after password; `verify` = first-time email verify.
  final String mode;

  @override
  State<VerifyEmailScreen> createState() => _VerifyEmailScreenState();
}

class _VerifyEmailScreenState extends State<VerifyEmailScreen> {
  final TextEditingController _tokenController = TextEditingController();
  bool _submitting = false;
  bool _verified = false;
  String? _message;
  String? _error;

  bool get _isLoginMfa => widget.mode.trim().toLowerCase() == 'login';

  @override
  void initState() {
    super.initState();
    final String? preset = widget.verificationCode?.trim();
    if (preset != null && preset.isNotEmpty) {
      _tokenController.text = preset;
    }
  }

  @override
  void dispose() {
    _tokenController.dispose();
    super.dispose();
  }

  Future<void> _verify() async {
    final String token = _digitsOnly(_tokenController.text);
    if (token.length != 6) {
      setState(() => _error = 'Enter all 6 digits from your email.');
      return;
    }
    setState(() {
      _submitting = true;
      _error = null;
      _message = null;
    });
    try {
      if (_isLoginMfa) {
        await widget.appState.completeLoginWithCode(
          token,
          password: widget.password,
        );
        if (!mounted) {
          return;
        }
        Navigator.of(context).pushReplacementNamed(_homeRoute(widget.appState));
        return;
      }
      final String message = await widget.appState.verifyEmail(token);
      if (!mounted) {
        return;
      }
      setState(() {
        _verified = true;
        _message = message;
      });
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _error = error.message);
    } catch (_) {
      if (!mounted) {
        return;
      }
      setState(
        () => _error =
            'Can’t connect right now. Check your internet and try again.',
      );
    } finally {
      if (mounted) {
        setState(() => _submitting = false);
      }
    }
  }

  Future<void> _resend() async {
    final String email = widget.email?.trim() ?? '';
    if (email.isEmpty) {
      setState(
        () => _error = 'Return to sign up and enter your email to resend.',
      );
      return;
    }
    setState(() {
      _submitting = true;
      _error = null;
    });
    try {
      final AuthMailResult result = await widget.appState.resendVerification(
        email,
        password: widget.password,
      );
      if (!mounted) {
        return;
      }
      _tokenController.clear();
      setState(() {
        _message = result.emailSent || result.message.isNotEmpty
            ? 'A new code was sent to $email. Check Gmail (and Spam).'
            : 'A new code was sent to $email.';
      });
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _error = error.message);
    } catch (_) {
      if (!mounted) {
        return;
      }
      setState(
        () => _error =
            'Can’t connect right now. Check your internet and try again.',
      );
    } finally {
      if (mounted) {
        setState(() => _submitting = false);
      }
    }
  }

  Future<void> _confirmGmailLink() async {
    final String email = widget.email?.trim() ?? '';
    final String password = widget.password ?? '';
    if (email.isEmpty || password.isEmpty) {
      setState(() {
        _error =
            'Return to sign up, then open the Gmail verification link and try again.';
      });
      return;
    }
    setState(() {
      _submitting = true;
      _error = null;
      _message = null;
    });
    try {
      await widget.appState.confirmFirebaseEmail(
        email: email,
        password: password,
      );
      if (!mounted) {
        return;
      }
      Navigator.of(context).pushReplacementNamed(_homeRoute(widget.appState));
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      // Gmail link confirmed — still need the 6-digit login MFA code.
      if (error.isMfaRequired || error.code == 'email_delivery_failed') {
        final String note = error.code == 'email_delivery_failed'
            ? 'Gmail confirmed, but the farm could not email your sign-in code. Fix SMTP, then tap Resend.'
            : 'Gmail confirmed. Enter the 6-digit sign-in code sent to $email.';
        if (mounted) {
          ScaffoldMessenger.of(
            context,
          ).showSnackBar(SnackBar(content: Text(note)));
        }
        Navigator.of(context).pushReplacementNamed(
          AppPaths.verifyEmail,
          arguments: <String, String>{
            'email': email,
            'password': password,
            'mode': 'login',
            if (error.verificationCode != null &&
                error.verificationCode!.isNotEmpty)
              'verificationCode': error.verificationCode!,
          },
        );
        return;
      }
      setState(() => _error = error.message);
    } catch (_) {
      if (!mounted) {
        return;
      }
      setState(
        () => _error =
            'Can’t connect right now. Check your internet and try again.',
      );
    } finally {
      if (mounted) {
        setState(() => _submitting = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return _AuthFormScaffold(
      title: _isLoginMfa ? '2-step verification' : 'Verify email',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          Container(
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              color: const Color(0x33271C15),
              borderRadius: BorderRadius.circular(16),
              border: Border.all(color: _AuthPalette.glassBorder),
            ),
            child: Column(
              children: <Widget>[
                Container(
                  width: 56,
                  height: 56,
                  decoration: BoxDecoration(
                    color: const Color(0x33EFB73E),
                    shape: BoxShape.circle,
                    border: Border.all(color: const Color(0x66EFB73E)),
                  ),
                  child: Icon(
                    _verified
                        ? Icons.verified_rounded
                        : Icons.mark_email_unread_outlined,
                    color: _AuthPalette.primary,
                    size: 28,
                  ),
                ),
                const SizedBox(height: 12),
                Text(
                  _verified
                      ? 'Email confirmed'
                      : (_isLoginMfa
                            ? 'Enter your sign-in code'
                            : 'Enter the 6-digit code'),
                  textAlign: TextAlign.center,
                  style: const TextStyle(
                    color: _AuthPalette.foreground,
                    fontSize: 18,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 8),
                Text(
                  _verified
                      ? 'You’re verified. You can sign in and start using SmartSort.'
                      : _isLoginMfa
                      ? (widget.email == null
                            ? 'Password accepted. Open Gmail for the 6-digit sign-in code. After this, this device is trusted for 15 days.'
                            : 'Password accepted. Enter the 6-digit code sent to ${widget.email}. This device will stay trusted for 15 days.')
                      : widget.email == null
                      ? 'Open your Gmail for the SmartSort message. Enter the 6-digit code, or open the verification link then tap Continue below.'
                      : 'We emailed ${widget.email}. Enter the 6-digit code from Gmail, or open the verification link in that message then tap “I opened the Gmail link”.',
                  textAlign: TextAlign.center,
                  style: const TextStyle(
                    color: _AuthPalette.mutedForeground,
                    height: 1.45,
                    fontSize: 13.5,
                  ),
                ),
              ],
            ),
          ),
          if (!_verified) ...<Widget>[
            const SizedBox(height: 22),
            _OtpCodeField(
              controller: _tokenController,
              enabled: !_submitting,
              onSubmitted: _verify,
            ),
          ],
          if (_error != null) ...<Widget>[
            const SizedBox(height: 14),
            Text(
              _error!,
              textAlign: TextAlign.center,
              style: const TextStyle(color: Color(0xFFED6A5A), height: 1.35),
            ),
          ],
          if (_message != null) ...<Widget>[
            const SizedBox(height: 14),
            Text(
              _message!,
              textAlign: TextAlign.center,
              style: const TextStyle(
                color: _AuthPalette.foreground,
                height: 1.4,
              ),
            ),
          ],
          const SizedBox(height: 22),
          if (_verified)
            FilledButton(
              onPressed: () => Navigator.of(context).pushNamedAndRemoveUntil(
                AppPaths.auth,
                (Route<dynamic> route) => false,
              ),
              style: FilledButton.styleFrom(
                backgroundColor: _AuthPalette.primary,
                foregroundColor: _AuthPalette.primaryForeground,
                padding: const EdgeInsets.symmetric(vertical: 16),
              ),
              child: const Text('Continue to sign in'),
            )
          else ...<Widget>[
            FilledButton(
              onPressed: _submitting ? null : _verify,
              style: FilledButton.styleFrom(
                backgroundColor: _AuthPalette.primary,
                foregroundColor: _AuthPalette.primaryForeground,
                padding: const EdgeInsets.symmetric(vertical: 16),
              ),
              child: Text(
                _submitting
                    ? 'Verifying…'
                    : (_isLoginMfa ? 'Finish sign-in' : 'Verify code'),
              ),
            ),
            const SizedBox(height: 4),
            TextButton(
              onPressed: _submitting ? null : _resend,
              child: const Text(
                'Resend code to Gmail',
                style: TextStyle(color: _AuthPalette.mutedForeground),
              ),
            ),
            if (!_isLoginMfa)
              TextButton(
                onPressed: _submitting ? null : _confirmGmailLink,
                child: const Text(
                  'I opened the Gmail link',
                  style: TextStyle(color: _AuthPalette.primary),
                ),
              ),
          ],
          TextButton(
            onPressed: () => Navigator.of(context).pushNamedAndRemoveUntil(
              AppPaths.auth,
              (Route<dynamic> route) => false,
            ),
            child: const Text(
              'Back to sign in',
              style: TextStyle(color: _AuthPalette.primary),
            ),
          ),
        ],
      ),
    );
  }
}

class ResetPasswordScreen extends StatefulWidget {
  const ResetPasswordScreen({super.key, required this.appState});

  final AppState appState;

  @override
  State<ResetPasswordScreen> createState() => _ResetPasswordScreenState();
}

class _ResetPasswordScreenState extends State<ResetPasswordScreen> {
  final GlobalKey<FormState> _formKey = GlobalKey<FormState>();
  final TextEditingController _tokenController = TextEditingController();
  final TextEditingController _passwordController = TextEditingController();
  bool _submitting = false;
  bool _obscure = true;
  String? _message;
  String? _error;

  @override
  void initState() {
    super.initState();
    final String? queryToken = Uri.base.queryParameters['token'];
    if (queryToken != null && queryToken.isNotEmpty) {
      _tokenController.text = _digitsOnly(queryToken);
    }
  }

  @override
  void dispose() {
    _tokenController.dispose();
    _passwordController.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final String code = _digitsOnly(_tokenController.text);
    if (code.length != 6) {
      setState(() => _error = 'Enter all 6 digits from your email.');
      return;
    }
    if (!(_formKey.currentState?.validate() ?? false)) {
      return;
    }
    setState(() {
      _submitting = true;
      _error = null;
      _message = null;
    });
    try {
      final String message = await widget.appState.resetPassword(
        token: code,
        password: _passwordController.text,
      );
      if (!mounted) {
        return;
      }
      setState(() => _message = message);
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _error = error.message);
    } catch (_) {
      if (!mounted) {
        return;
      }
      setState(
        () => _error =
            'Can’t connect right now. Check your internet and try again.',
      );
    } finally {
      if (mounted) {
        setState(() => _submitting = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return _AuthFormScaffold(
      title: 'New password',
      child: Form(
        key: _formKey,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            const Text(
              'Enter the 6-digit reset code from your email, then choose a new password. The code expires in one hour and can be used once.',
              textAlign: TextAlign.center,
              style: TextStyle(
                color: _AuthPalette.mutedForeground,
                height: 1.45,
              ),
            ),
            const SizedBox(height: 18),
            _OtpCodeField(
              controller: _tokenController,
              enabled: !_submitting,
              onSubmitted: _submit,
            ),
            const SizedBox(height: 14),
            _AuthTextField(
              controller: _passwordController,
              hintText: 'New password (8+ chars, letter and number)',
              prefixIcon: Icons.lock_outline_rounded,
              obscureText: _obscure,
              textInputAction: TextInputAction.done,
              onFieldSubmitted: (_) => _submit(),
              suffixIcon: IconButton(
                onPressed: () => setState(() => _obscure = !_obscure),
                icon: Icon(
                  _obscure
                      ? Icons.visibility_outlined
                      : Icons.visibility_off_outlined,
                  color: _AuthPalette.mutedForeground,
                ),
              ),
              validator: (String? value) {
                final String password = value ?? '';
                if (password.length < 8) {
                  return 'Minimum 8 characters';
                }
                if (!RegExp(r'[A-Za-z]').hasMatch(password) ||
                    !RegExp(r'\d').hasMatch(password)) {
                  return 'Include a letter and a number';
                }
                return null;
              },
            ),
            if (_error != null) ...<Widget>[
              const SizedBox(height: 12),
              Text(
                _error!,
                textAlign: TextAlign.center,
                style: const TextStyle(color: Color(0xFFED6A5A)),
              ),
            ],
            if (_message != null) ...<Widget>[
              const SizedBox(height: 12),
              Text(
                _message!,
                textAlign: TextAlign.center,
                style: const TextStyle(
                  color: _AuthPalette.foreground,
                  height: 1.4,
                ),
              ),
            ],
            const SizedBox(height: 18),
            FilledButton(
              onPressed: _submitting ? null : _submit,
              style: FilledButton.styleFrom(
                backgroundColor: _AuthPalette.primary,
                foregroundColor: _AuthPalette.primaryForeground,
                padding: const EdgeInsets.symmetric(vertical: 16),
              ),
              child: Text(_submitting ? 'Updating…' : 'Update password'),
            ),
            TextButton(
              onPressed: () => Navigator.of(context).pushNamedAndRemoveUntil(
                AppPaths.auth,
                (Route<dynamic> route) => false,
              ),
              child: const Text(
                'Back to sign in',
                style: TextStyle(color: _AuthPalette.primary),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _AuthFormScaffold extends StatelessWidget {
  const _AuthFormScaffold({required this.title, required this.child});

  final String title;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final EdgeInsets viewInsets = MediaQuery.viewInsetsOf(context);
    return Scaffold(
      backgroundColor: const Color(0xFF1A120C),
      body: Stack(
        children: <Widget>[
          const Positioned.fill(child: _FactoryBackdrop()),
          SafeArea(
            child: Center(
              child: SingleChildScrollView(
                padding: EdgeInsets.fromLTRB(
                  20,
                  24,
                  20,
                  24 + viewInsets.bottom,
                ),
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 520),
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(24),
                    child: Container(
                      decoration: BoxDecoration(
                        color: _AuthPalette.glassBackground,
                        borderRadius: BorderRadius.circular(24),
                        border: Border.all(color: _AuthPalette.glassBorder),
                      ),
                      padding: const EdgeInsets.all(24),
                      child: Column(
                        children: <Widget>[
                          Text(
                            title.toUpperCase(),
                            style: const TextStyle(
                              color: _AuthPalette.foreground,
                              fontSize: 22,
                              fontWeight: FontWeight.w800,
                              letterSpacing: 1.6,
                            ),
                          ),
                          const SizedBox(height: 18),
                          child,
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _AuthTextField extends StatelessWidget {
  const _AuthTextField({
    required this.controller,
    required this.hintText,
    required this.prefixIcon,
    this.validator,
    this.keyboardType,
    this.textInputAction,
    this.obscureText = false,
    this.suffixIcon,
    this.onFieldSubmitted,
    this.inputFormatters,
  });

  final TextEditingController controller;
  final String hintText;
  final IconData prefixIcon;
  final String? Function(String?)? validator;
  final TextInputType? keyboardType;
  final TextInputAction? textInputAction;
  final bool obscureText;
  final Widget? suffixIcon;
  final ValueChanged<String>? onFieldSubmitted;
  final List<TextInputFormatter>? inputFormatters;

  @override
  Widget build(BuildContext context) {
    return TextFormField(
      controller: controller,
      validator: validator,
      keyboardType: keyboardType,
      textInputAction: textInputAction,
      obscureText: obscureText,
      inputFormatters: inputFormatters,
      cursorColor: _AuthPalette.primary,
      style: const TextStyle(color: _AuthPalette.foreground),
      onFieldSubmitted: onFieldSubmitted,
      decoration: InputDecoration(
        hintText: hintText,
        hintStyle: const TextStyle(color: _AuthPalette.mutedForeground),
        prefixIcon: Icon(prefixIcon, color: _AuthPalette.mutedForeground),
        suffixIcon: suffixIcon,
        filled: true,
        fillColor: _AuthPalette.fieldBackground,
        contentPadding: const EdgeInsets.symmetric(
          horizontal: 18,
          vertical: 18,
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(16),
          borderSide: const BorderSide(color: _AuthPalette.border),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(16),
          borderSide: const BorderSide(color: _AuthPalette.primary, width: 1.5),
        ),
        errorBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(16),
          borderSide: const BorderSide(color: Color(0xFFED6A5A)),
        ),
        focusedErrorBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(16),
          borderSide: const BorderSide(color: Color(0xFFED6A5A), width: 1.5),
        ),
      ),
    );
  }
}

class _AuthPalette {
  static const Color foreground = Color(0xFFF6F1E7);
  static const Color mutedForeground = Color(0xFFB4A79A);
  static const Color primary = Color(0xFFEFB73E);
  static const Color primaryForeground = Color(0xFF271C15);
  static const Color border = Color(0xFF4B3C31);
  static const Color fieldBackground = Color(0xAA3C322C);
  static const Color tabBackground = Color(0x663D342D);
  static const Color glassBackground = Color(0xF22F2721);
  static const Color glassBorder = Color(0x26F6F1E7);
  static const Color overlayTop = Color(0xB81D140F);
  static const Color overlayBottom = Color(0xD1261B14);
}

// ── Shared palette, data classes, and helper function ─────────────────────
// Declared here so they are available to all screens and scaffold widgets
// that follow below.

String _formatDashboardDate() {
  const List<String> months = <String>[
    'Jan',
    'Feb',
    'Mar',
    'Apr',
    'May',
    'Jun',
    'Jul',
    'Aug',
    'Sep',
    'Oct',
    'Nov',
    'Dec',
  ];
  final DateTime now = DateTime.now();
  return '${months[now.month - 1]} ${now.day}, ${now.year}';
}

/// Login-page factory photo. Used behind every screen.
class _FactoryBackdrop extends StatelessWidget {
  const _FactoryBackdrop();

  @override
  Widget build(BuildContext context) {
    final bool light = Theme.of(context).brightness == Brightness.light;
    return Stack(
      fit: StackFit.expand,
      children: <Widget>[
        ColoredBox(
          color: light ? const Color(0xFFF7F1E8) : const Color(0xFF1A120C),
        ),
        const Image(
          image: AssetImage('assets/egg-factory-bg.jpg'),
          fit: BoxFit.cover,
        ),
        DecoratedBox(
          decoration: BoxDecoration(
            gradient: LinearGradient(
              begin: Alignment.topCenter,
              end: Alignment.bottomCenter,
              colors: light
                  ? const <Color>[
                      Color(0xE6F7F1E8),
                      Color(0xCCF3EADF),
                      Color(0xF2EFE4D4),
                    ]
                  : const <Color>[
                      Color(0xCC3A2A12),
                      Color(0xB31A120C),
                      Color(0xE6140E0A),
                    ],
            ),
          ),
        ),
      ],
    );
  }
}

class _DashboardPalette {
  static const Color foreground = _AuthPalette.foreground;
  static const Color mutedForeground = _AuthPalette.mutedForeground;
  static const Color primary = _AuthPalette.primary;
  static const Color primaryForeground = _AuthPalette.primaryForeground;
  static const Color border = _AuthPalette.border;
  static const Color tabBackground = _AuthPalette.tabBackground;
  // Content cards + chrome stay see-through over the dim factory backdrop.
  static const Color glassBackground = Color(0x00000000);
  static const Color glassBorder = Color(0x55F6F1E7);
  static const Color overlayTop = Color(0xCC18110D);
  static const Color overlayBottom = Color(0xE5221813);
  static const Color success = Color(0xFF3DBA6A);
  static const Color warning = Color(0xFFE8AA34);
  static const Color danger = Color(0xFFE1645A);
}

class _NavItem {
  const _NavItem({
    required this.label,
    required this.route,
    required this.icon,
  });
  final String label;
  final String route;
  final IconData icon;
}

class _DashboardStat {
  const _DashboardStat({
    required this.label,
    required this.value,
    required this.unit,
    required this.icon,
    required this.accent,
    required this.route,
    this.onTap,
    this.selected = false,
  });
  final String label;
  final String value;
  final String unit;
  final IconData icon;
  final Color accent;
  final String route;
  final VoidCallback? onTap;
  final bool selected;
}

class _QuickLinkItem {
  const _QuickLinkItem({
    required this.label,
    required this.route,
    required this.icon,
  });
  final String label;
  final String route;
  final IconData icon;
}

class _SeriesPoint {
  const _SeriesPoint(this.label, this.value);
  final String label;
  final double value;
}

class DashboardScreen extends StatefulWidget {
  const DashboardScreen({super.key, required this.appState});

  final AppState appState;

  @override
  State<DashboardScreen> createState() => _DashboardScreenState();
}

class _DashboardScreenState extends State<DashboardScreen> {
  @override
  void initState() {
    super.initState();
    widget.appState.addListener(_onAppState);
  }

  @override
  void didUpdateWidget(DashboardScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.appState != widget.appState) {
      oldWidget.appState.removeListener(_onAppState);
      widget.appState.addListener(_onAppState);
    }
  }

  @override
  void dispose() {
    widget.appState.removeListener(_onAppState);
    super.dispose();
  }

  void _onAppState() {
    if (mounted) {
      setState(() {});
    }
  }

  @override
  Widget build(BuildContext context) {
    final AppState appState = widget.appState;
    final DemoUser? user = appState.currentUser;
    if (user == null || !appState.isAuthenticated) {
      return AuthRequiredScreen(requestedPath: AppPaths.dashboard);
    }
    // Sales is neither admin nor worker — do not treat "!admin" as worker.
    final bool isWorker = appState.isWorker;

    return EggScaffold(
      appState: appState,
      title: 'Home',
      selectedRoute: AppPaths.dashboard,
      body: LayoutBuilder(
        builder: (BuildContext context, BoxConstraints constraints) {
          final Widget inspect = _LiveInspectionLedger(appState: appState);
          if (!isWorker) {
            return _AdminDashboardBody(appState: appState, inspect: inspect);
          }
          // Worker home: Live Inspection only (no Overview / analytics / quick links).
          return Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[inspect],
          );
        },
      ),
    );
  }
}

class _AdminDashboardBody extends StatefulWidget {
  const _AdminDashboardBody({required this.appState, required this.inspect});

  final AppState appState;
  final Widget inspect;

  @override
  State<_AdminDashboardBody> createState() => _AdminDashboardBodyState();
}

class _AdminDashboardBodyState extends State<_AdminDashboardBody> {
  late DateTime _viewDay;

  @override
  void initState() {
    super.initState();
    _viewDay = _dashboardDay(DateTime.now());
    widget.appState.ensureDailyProductionRollover();
    widget.appState.addListener(_onApp);
  }

  @override
  void dispose() {
    widget.appState.removeListener(_onApp);
    super.dispose();
  }

  void _onApp() {
    if (!mounted) {
      return;
    }
    // Keep "today" view glued to the real calendar day after midnight rollover.
    final DateTime today = _dashboardDay(DateTime.now());
    if (_isViewingToday && _viewDay != today) {
      setState(() => _viewDay = today);
      return;
    }
    setState(() {});
  }

  bool get _isViewingToday => _viewDay == _dashboardDay(DateTime.now());

  String get _viewDayLabel {
    final String month = <String>[
      'Jan',
      'Feb',
      'Mar',
      'Apr',
      'May',
      'Jun',
      'Jul',
      'Aug',
      'Sep',
      'Oct',
      'Nov',
      'Dec',
    ][_viewDay.month - 1];
    return '$month ${_viewDay.day}, ${_viewDay.year}';
  }

  Future<void> _pickViewDay() async {
    final DateTime? picked = await _showFloatingEggCalendar(
      context: context,
      appState: widget.appState,
      selected: _viewDay,
    );
    if (picked == null || !mounted) {
      return;
    }
    setState(() => _viewDay = _dashboardDay(picked));
  }

  @override
  Widget build(BuildContext context) {
    final AppState appState = widget.appState;
    appState.ensureDailyProductionRollover(persist: false);
    final int produced = appState.productionTotalForDate(_viewDay);
    final int salesEggs = appState.salesEggCountForDate(_viewDay);
    final double salesRevenue = appState.salesRevenueForDate(_viewDay);
    final int damaged = appState.damagedCountForDate(_viewDay);
    final List<_DashboardStat> stats = <_DashboardStat>[
      _DashboardStat(
        label: _isViewingToday
            ? 'Today\'s Egg Production'
            : 'Production · $_viewDayLabel',
        value: produced.toString(),
        unit: _isViewingToday
            ? 'Eggs logged today (resets each day)'
            : 'Eggs recorded this date',
        icon: Icons.trending_up_rounded,
        accent: _DashboardPalette.success,
        route: AppPaths.production,
      ),
      _DashboardStat(
        label: 'Current Inventory',
        value: appState.totalInventoryUnits.toString(),
        unit: 'Eggs in Stock (live)',
        icon: Icons.inventory_2_outlined,
        accent: _DashboardPalette.foreground,
        route: AppPaths.inventory,
      ),
      _DashboardStat(
        label: _isViewingToday ? 'Today\'s Sales' : 'Sales · $_viewDayLabel',
        value: salesEggs > 0 ? '₱${salesRevenue.toStringAsFixed(0)}' : '₱0',
        unit: salesEggs > 0 ? '$salesEggs eggs sold' : 'Eggs Sold',
        icon: Icons.payments_outlined,
        accent: _DashboardPalette.primary,
        route: AppPaths.inventory,
      ),
      _DashboardStat(
        label: _isViewingToday
            ? 'Damaged / Rejected'
            : 'Damaged · $_viewDayLabel',
        value: '$damaged',
        unit: _isViewingToday ? 'Eggs Today' : 'Eggs that date',
        icon: Icons.warning_amber_rounded,
        accent: _DashboardPalette.warning,
        route: AppPaths.production,
      ),
    ];

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Row(
          children: <Widget>[
            const Expanded(child: _DashboardHeading('Analytics')),
            TextButton.icon(
              onPressed: _pickViewDay,
              icon: const Icon(Icons.calendar_month_outlined, size: 18),
              label: Text(_isViewingToday ? 'Today' : _viewDayLabel),
              style: TextButton.styleFrom(
                foregroundColor: _DashboardPalette.primary,
              ),
            ),
            if (!_isViewingToday)
              TextButton(
                onPressed: () =>
                    setState(() => _viewDay = _dashboardDay(DateTime.now())),
                child: const Text('Back to today'),
              ),
          ],
        ),
        const SizedBox(height: 8),
        _DashboardStatGrid(stats: stats),
        const SizedBox(height: 12),
        _GlassSection(
          title: 'Sorted stock by size',
          titleIcon: Icons.grid_view_rounded,
          trailing: const Text(
            '1 tray = 30 eggs · live from farm',
            style: TextStyle(
              color: _DashboardPalette.mutedForeground,
              fontSize: 11,
              fontWeight: FontWeight.w600,
            ),
          ),
          child: LayoutBuilder(
            builder: (BuildContext context, BoxConstraints constraints) {
              final bool fourUp = constraints.maxWidth >= EggBreakpoints.medium;
              int eggsFor(String size) {
                if (_isViewingToday) {
                  return appState.eggsAvailableForSize(size);
                }
                final String iso = _toIsoDate(_viewDay);
                final String key = AppState.normalizeSellableSize(size);
                return appState.gradingRecords
                    .where(
                      (GradingRecord r) =>
                          r.date == iso &&
                          r.quality.trim().toLowerCase() == 'good' &&
                          AppState.normalizeSellableSize(r.size) == key,
                    )
                    .fold<int>(0, (int s, GradingRecord r) => s + r.quantity);
              }

              final List<Widget> cards = <Widget>[
                for (final String size in AppState.sellableEggSizes)
                  _SizeStockCard(
                    size: size,
                    eggs: eggsFor(size),
                    trays: eggsFor(size) ~/ AppState.eggsPerTray,
                  ),
              ];
              if (fourUp) {
                return IntrinsicHeight(
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: <Widget>[
                      for (int i = 0; i < cards.length; i++) ...<Widget>[
                        if (i > 0) const SizedBox(width: 12),
                        Expanded(child: cards[i]),
                      ],
                    ],
                  ),
                );
              }
              return Wrap(
                spacing: 12,
                runSpacing: 12,
                children: cards
                    .map(
                      (Widget c) => SizedBox(
                        width: (constraints.maxWidth - 12) / 2,
                        child: c,
                      ),
                    )
                    .toList(),
              );
            },
          ),
        ),
        const SizedBox(height: 16),
        widget.inspect,
        // Live camera sits inside Live Inspection panel for advisers/demo.
      ],
    );
  }
}

class ProductionScreen extends StatefulWidget {
  const ProductionScreen({super.key, required this.appState});

  final AppState appState;

  @override
  State<ProductionScreen> createState() => _ProductionScreenState();
}

class _ProductionScreenState extends State<ProductionScreen> {
  late DateTime _viewDay;

  @override
  void initState() {
    super.initState();
    _viewDay = _dashboardDay(DateTime.now());
    widget.appState.ensureDailyProductionRollover();
    widget.appState.addListener(_onApp);
  }

  @override
  void dispose() {
    widget.appState.removeListener(_onApp);
    super.dispose();
  }

  void _onApp() {
    if (mounted) {
      setState(() {});
    }
  }

  String get _activeDateString => _toIsoDate(_viewDay);

  bool get _isViewingToday => _viewDay == _dashboardDay(DateTime.now());

  Future<void> _pickDay() async {
    final DateTime? picked = await _showFloatingEggCalendar(
      context: context,
      appState: widget.appState,
      selected: _viewDay,
    );
    if (picked == null || !mounted) {
      return;
    }
    setState(() => _viewDay = _dashboardDay(picked));
  }

  @override
  Widget build(BuildContext context) {
    final bool isWorker = widget.appState.isWorker;
    return EggScaffold(
      appState: widget.appState,
      title: 'Production',
      selectedRoute: AppPaths.production,
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          _ModulePageHeader(
            icon: Icons.egg_alt_outlined,
            title: 'Production',
            subtitle: isWorker
                ? 'Live sorting and today’s egg counts'
                : 'Track sorting, quality, and daily output',
            actions: isWorker
                ? null
                : <Widget>[
                    OutlinedButton.icon(
                      onPressed: _pickDay,
                      icon: const Icon(Icons.calendar_month_outlined, size: 18),
                      label: Text(
                        _isViewingToday ? 'Today' : _activeDateString,
                      ),
                      style: OutlinedButton.styleFrom(
                        foregroundColor: _DashboardPalette.foreground,
                        side: const BorderSide(
                          color: _DashboardPalette.glassBorder,
                        ),
                        visualDensity: VisualDensity.compact,
                      ),
                    ),
                    if (!_isViewingToday) ...<Widget>[
                      const SizedBox(width: 8),
                      TextButton(
                        onPressed: () => setState(
                          () => _viewDay = _dashboardDay(DateTime.now()),
                        ),
                        child: const Text('Back to today'),
                      ),
                    ],
                  ],
          ),
          const SizedBox(height: 16),
          _WeeklyProductionOverview(
            appState: widget.appState,
            selectedDay: _viewDay,
            onDaySelected: isWorker
                ? null
                : (DateTime day) {
                    setState(() => _viewDay = _dashboardDay(day));
                  },
            showCalendar: !isWorker,
          ),
          if (!isWorker) ...<Widget>[
            const SizedBox(height: 18),
            _QualityControlSection(
              appState: widget.appState,
              selectedDay: _viewDay,
              onDaySelected: (DateTime day) {
                setState(() => _viewDay = _dashboardDay(day));
              },
            ),
          ],
        ],
      ),
    );
  }
}

class _ProductionStatGrid extends StatelessWidget {
  const _ProductionStatGrid({required this.stats});

  final List<_ProductionStat> stats;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        final bool large = constraints.maxWidth >= 1080;
        final bool medium = constraints.maxWidth >= EggBreakpoints.compact;
        final double width = large
            ? (constraints.maxWidth - 36) / 4
            : medium
            ? (constraints.maxWidth - 12) / 2
            : constraints.maxWidth;

        return Wrap(
          spacing: 12,
          runSpacing: 12,
          children: stats
              .map(
                (_ProductionStat stat) => SizedBox(
                  width: width,
                  child: _ProductionStatCard(stat: stat),
                ),
              )
              .toList(),
        );
      },
    );
  }
}

class _ProductionStatCard extends StatelessWidget {
  const _ProductionStatCard({required this.stat});

  final _ProductionStat stat;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: _DashboardPalette.glassBackground,
        borderRadius: BorderRadius.circular(22),
        border: Border.all(color: _DashboardPalette.glassBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Icon(stat.icon, color: stat.iconColor, size: 18),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  stat.label,
                  style: const TextStyle(
                    color: _DashboardPalette.mutedForeground,
                    fontSize: 12,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          RichText(
            text: TextSpan(
              children: <InlineSpan>[
                TextSpan(
                  text: stat.value,
                  style: const TextStyle(
                    color: _DashboardPalette.foreground,
                    fontSize: 28,
                    fontWeight: FontWeight.w800,
                  ),
                ),
                TextSpan(
                  text: ' ${stat.suffix}',
                  style: const TextStyle(
                    color: _DashboardPalette.mutedForeground,
                    fontSize: 12,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _ProductionField extends StatelessWidget {
  const _ProductionField({
    required this.label,
    required this.child,
    this.errorText,
  });

  final String label;
  final Widget child;
  final String? errorText;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(
          label,
          style: const TextStyle(
            color: _DashboardPalette.mutedForeground,
            fontSize: 12,
          ),
        ),
        const SizedBox(height: 8),
        child,
        if (errorText != null) ...<Widget>[
          const SizedBox(height: 6),
          Text(
            errorText!,
            style: const TextStyle(
              color: _DashboardPalette.danger,
              fontSize: 12,
            ),
          ),
        ],
      ],
    );
  }
}

class _PickerButton extends StatelessWidget {
  const _PickerButton({
    required this.text,
    required this.icon,
    required this.onPressed,
  });

  final String text;
  final IconData icon;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) {
    return OutlinedButton.icon(
      onPressed: onPressed,
      style: OutlinedButton.styleFrom(
        foregroundColor: _DashboardPalette.foreground,
        side: const BorderSide(color: _DashboardPalette.border),
        backgroundColor: _DashboardPalette.tabBackground,
        minimumSize: const Size.fromHeight(52),
        alignment: Alignment.centerLeft,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
      ),
      icon: Icon(icon, color: _DashboardPalette.mutedForeground),
      label: Align(alignment: Alignment.centerLeft, child: Text(text)),
    );
  }
}

class _DropdownShell extends StatelessWidget {
  const _DropdownShell({
    required this.value,
    required this.items,
    required this.onChanged,
    this.labels = const <String, String>{},
  });

  final String value;
  final List<String> items;
  final ValueChanged<String?> onChanged;
  final Map<String, String> labels;

  @override
  Widget build(BuildContext context) {
    return DropdownButtonFormField<String>(
      key: ValueKey<String>(value),
      initialValue: value,
      onChanged: onChanged,
      dropdownColor: const Color(0xFF2D241E),
      iconEnabledColor: _DashboardPalette.mutedForeground,
      decoration: InputDecoration(
        filled: true,
        fillColor: _DashboardPalette.tabBackground,
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(16),
          borderSide: const BorderSide(color: _DashboardPalette.border),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(16),
          borderSide: const BorderSide(color: _DashboardPalette.primary),
        ),
      ),
      style: const TextStyle(color: _DashboardPalette.foreground),
      items: items
          .map(
            (String item) => DropdownMenuItem<String>(
              value: item,
              child: Text(labels[item] ?? item),
            ),
          )
          .toList(),
    );
  }
}

class _ProductionTextField extends StatelessWidget {
  const _ProductionTextField({
    required this.controller,
    required this.hintText,
    this.keyboardType,
    this.obscureText = false,
    this.suffixIcon,
  });

  final TextEditingController controller;
  final String hintText;
  final TextInputType? keyboardType;
  final bool obscureText;
  final Widget? suffixIcon;

  @override
  Widget build(BuildContext context) {
    return TextField(
      controller: controller,
      keyboardType: keyboardType,
      obscureText: obscureText,
      style: const TextStyle(color: _DashboardPalette.foreground),
      decoration: InputDecoration(
        hintText: hintText,
        hintStyle: const TextStyle(color: _DashboardPalette.mutedForeground),
        filled: true,
        fillColor: _DashboardPalette.tabBackground,
        suffixIcon: suffixIcon,
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(16),
          borderSide: const BorderSide(color: _DashboardPalette.border),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(16),
          borderSide: const BorderSide(color: _DashboardPalette.primary),
        ),
      ),
    );
  }
}

String _formatLongDate(DateTime date) {
  const List<String> months = <String>[
    'January',
    'February',
    'March',
    'April',
    'May',
    'June',
    'July',
    'August',
    'September',
    'October',
    'November',
    'December',
  ];
  return '${months[date.month - 1]} ${date.day}, ${date.year}';
}

DateTime _parseIsoDate(String value) {
  return DateTime.parse(value);
}

String _toIsoDate(DateTime date) {
  final String month = date.month.toString().padLeft(2, '0');
  final String day = date.day.toString().padLeft(2, '0');
  return '${date.year}-$month-$day';
}

class _ProductionStat {
  const _ProductionStat({
    required this.icon,
    required this.iconColor,
    required this.label,
    required this.value,
    required this.suffix,
  });

  final IconData icon;
  final Color iconColor;
  final String label;
  final String value;
  final String suffix;
}

/// Quality / size / grading tables — embedded under Production overview.
class _QualityControlSection extends StatefulWidget {
  const _QualityControlSection({
    required this.appState,
    required this.selectedDay,
    required this.onDaySelected,
  });

  final AppState appState;
  final DateTime selectedDay;
  final ValueChanged<DateTime> onDaySelected;

  @override
  State<_QualityControlSection> createState() => _QualityControlSectionState();
}

class _QualityControlSectionState extends State<_QualityControlSection> {
  static const List<String> _sizes = <String>[
    'Small',
    'Medium',
    'Large',
    'Jumbo',
  ];
  static const List<String> _qualities = <String>['Good', 'Cracked', 'Dirty'];

  late List<_GradingEntry> _records;

  @override
  void initState() {
    super.initState();
    widget.appState.addListener(_onAppState);
    _reloadRecords();
  }

  @override
  void dispose() {
    widget.appState.removeListener(_onAppState);
    super.dispose();
  }

  void _onAppState() {
    if (!mounted) {
      return;
    }
    setState(_reloadRecords);
  }

  void _reloadRecords() {
    _records = widget.appState.gradingRecords
        .map(
          (GradingRecord record) => _GradingEntry(
            id: record.id,
            date: record.date,
            time: record.time,
            batchId: record.batchId,
            size: record.size,
            quality: record.quality,
            quantity: record.quantity,
            gradedBy: record.gradedBy,
          ),
        )
        .toList();
  }

  DateTime get _viewDay => _dashboardDay(widget.selectedDay);

  List<_GradingEntry> _recordsOn(DateTime day) {
    final String iso = _toIsoDate(day);
    return _records
        .where((_GradingEntry record) => record.date == iso)
        .toList();
  }

  bool _isSameDay(DateTime a, DateTime b) =>
      a.year == b.year && a.month == b.month && a.day == b.day;

  String _normalizeQuality(String raw) {
    final String q = raw.trim().toLowerCase();
    if (q.contains('good') || q.contains('clean')) {
      return 'Good';
    }
    if (q.contains('crack')) {
      return 'Cracked';
    }
    if (q.contains('dirty') ||
        q.contains('soil') ||
        q.contains('stain') ||
        q.contains('reject') ||
        q.contains('empty') ||
        q.contains('waste')) {
      return 'Dirty';
    }
    return raw.trim().isEmpty ? 'Dirty' : raw.trim();
  }

  Map<String, int> _breakdownByQuality(DateTime day) {
    final List<_GradingEntry> rows = _recordsOn(day);
    final Map<String, int> counts = <String, int>{
      for (final String quality in _qualities) quality: 0,
    };
    for (final _GradingEntry record in rows) {
      final String key = _normalizeQuality(record.quality);
      if (!counts.containsKey(key)) {
        continue;
      }
      counts[key] = (counts[key] ?? 0) + record.quantity;
    }
    if (_isSameDay(day, DateTime.now())) {
      final AppState app = widget.appState;
      counts['Good'] = <int>[
        counts['Good'] ?? 0,
        app.liveGoodEggs,
      ].reduce((int a, int b) => a > b ? a : b);
      counts['Cracked'] = <int>[
        counts['Cracked'] ?? 0,
        app.liveCrackedEggs,
      ].reduce((int a, int b) => a > b ? a : b);
      counts['Dirty'] = <int>[
        counts['Dirty'] ?? 0,
        app.liveDirtyEggs,
      ].reduce((int a, int b) => a > b ? a : b);
    }
    return counts;
  }

  Map<String, int> _breakdownBySize(DateTime day) {
    final List<_GradingEntry> rows = _recordsOn(day);
    final Map<String, int> counts = <String, int>{
      for (final String size in _sizes) size: 0,
    };
    for (final _GradingEntry record in rows) {
      final String key = AppState.normalizeSellableSize(record.size);
      if (!counts.containsKey(key)) {
        continue;
      }
      // Only Good rows feed size production (rejects are quality, not size stock).
      if (_normalizeQuality(record.quality) != 'Good') {
        continue;
      }
      counts[key] = (counts[key] ?? 0) + record.quantity;
    }
    if (_isSameDay(day, DateTime.now())) {
      final Map<String, int> live = widget.appState.liveGoodEggsBySize();
      for (final String size in _sizes) {
        final int liveQty = live[size] ?? 0;
        final int cur = counts[size] ?? 0;
        counts[size] = liveQty > cur ? liveQty : cur;
      }
    }
    return counts;
  }

  Future<void> _pickSharedDay() async {
    final DateTime? picked = await _showFloatingEggCalendar(
      context: context,
      appState: widget.appState,
      selected: _viewDay,
    );
    if (picked == null || !mounted) {
      return;
    }
    widget.onDaySelected(_dashboardDay(picked));
  }

  /// One row per batch + size + quality (qty summed — not one egg per line).
  List<_GradingEntry> get _batchRecordsForDay {
    final String iso = _toIsoDate(_viewDay);
    final Map<String, _GradingEntry> grouped = <String, _GradingEntry>{};
    for (final _GradingEntry record in _records) {
      if (record.date != iso) {
        continue;
      }
      final String size = AppState.normalizeSellableSize(record.size);
      final String quality = _normalizeQuality(record.quality);
      final String key =
          '${record.date}|${record.batchId}|$size|$quality|${record.gradedBy}';
      final _GradingEntry? existing = grouped[key];
      if (existing == null) {
        grouped[key] = _GradingEntry(
          id: key,
          date: record.date,
          time: '',
          batchId: record.batchId,
          size: size,
          quality: quality,
          quantity: record.quantity,
          gradedBy: record.gradedBy,
        );
      } else {
        grouped[key] = _GradingEntry(
          id: existing.id,
          date: existing.date,
          time: '',
          batchId: existing.batchId,
          size: existing.size,
          quality: existing.quality,
          quantity: existing.quantity + record.quantity,
          gradedBy: existing.gradedBy,
        );
      }
    }
    final List<_GradingEntry> rows = grouped.values.toList();
    rows.sort(
      (_GradingEntry a, _GradingEntry b) => b.quantity.compareTo(a.quantity),
    );
    return rows;
  }

  Widget _dayChip() {
    final bool isToday = _isSameDay(_viewDay, DateTime.now());
    return TextButton.icon(
      onPressed: _pickSharedDay,
      icon: const Icon(Icons.calendar_month_outlined, size: 18),
      label: Text(
        isToday ? 'Today' : _toIsoDate(_viewDay),
        style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
      ),
      style: TextButton.styleFrom(
        foregroundColor: _DashboardPalette.primary,
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
        minimumSize: Size.zero,
        tapTargetSize: MaterialTapTargetSize.shrinkWrap,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final bool isWorker = widget.appState.isWorker;
    final DateTime day = _viewDay;
    final Map<String, int> qualityBreakdown = _breakdownByQuality(day);
    final Map<String, int> sizeBreakdown = _breakdownBySize(day);
    final int qualityTotal = qualityBreakdown.values.fold<int>(
      0,
      (int a, int b) => a + b,
    );
    final int qualityGood = qualityBreakdown['Good'] ?? 0;
    final int sizeTotal = sizeBreakdown.values.fold<int>(
      0,
      (int a, int b) => a + b,
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Row(
          children: <Widget>[
            const Icon(
              Icons.fact_check_outlined,
              color: _DashboardPalette.primary,
              size: 18,
            ),
            const SizedBox(width: 8),
            const Expanded(
              child: Text(
                'Quality control',
                style: TextStyle(
                  color: _DashboardPalette.foreground,
                  fontWeight: FontWeight.w800,
                  fontSize: 15,
                  letterSpacing: 0.4,
                ),
              ),
            ),
            _dayChip(),
          ],
        ),
        const SizedBox(height: 6),
        const Text(
          'Grades and sizes for the selected production day.',
          style: TextStyle(
            color: _DashboardPalette.mutedForeground,
            fontSize: 12,
          ),
        ),
        const SizedBox(height: 14),
        LayoutBuilder(
          builder: (BuildContext context, BoxConstraints constraints) {
            final bool sideBySide =
                constraints.maxWidth >= EggBreakpoints.medium;
            final Widget qualityCard = _GlassSection(
              title: 'Quality Breakdown',
              child: _GradingBreakdownPanel(
                totalLabel: qualityTotal > 0
                    ? '${((qualityGood / qualityTotal) * 100).round()}%'
                    : '--',
                centerColor: const Color(0xFF2ED573),
                breakdown: qualityBreakdown,
                colorForKey: _gradingQualityColor,
              ),
            );
            final Map<String, int> trayBreakdown = <String, int>{
              for (final MapEntry<String, int> e in sizeBreakdown.entries)
                e.key: e.value ~/ AppState.eggsPerTray,
            };
            final Widget sizeCard = _GlassSection(
              title: 'Size Breakdown (eggs + trays)',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: <Widget>[
                  _GradingBreakdownPanel(
                    totalLabel: sizeTotal.toString(),
                    centerColor: _DashboardPalette.foreground,
                    breakdown: sizeBreakdown,
                    colorForKey: _gradingSizeColor,
                  ),
                  const SizedBox(height: 10),
                  Text(
                    'Trays (30 eggs each): '
                    '${AppState.sellableEggSizes.map((String s) => '$s ${trayBreakdown[s] ?? 0}').join(' · ')}',
                    style: const TextStyle(
                      color: _DashboardPalette.mutedForeground,
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ],
              ),
            );
            if (!sideBySide) {
              return Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: <Widget>[
                  qualityCard,
                  const SizedBox(height: 16),
                  sizeCard,
                ],
              );
            }
            return IntrinsicHeight(
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: <Widget>[
                  Expanded(child: qualityCard),
                  const SizedBox(width: 16),
                  Expanded(child: sizeCard),
                ],
              ),
            );
          },
        ),
        const SizedBox(height: 16),
        _GlassSection(
          title: 'Grading Records',
          titleIcon: Icons.list_alt_rounded,
          trailing: Text(
            _toIsoDate(_viewDay),
            style: const TextStyle(
              color: _DashboardPalette.mutedForeground,
              fontSize: 12,
              fontWeight: FontWeight.w600,
            ),
          ),
          child: _GradingRecordsTable(records: _batchRecordsForDay),
        ),
      ],
    );
  }
}

class _GradingBreakdownPanel extends StatelessWidget {
  const _GradingBreakdownPanel({
    required this.totalLabel,
    required this.centerColor,
    required this.breakdown,
    required this.colorForKey,
  });

  final String totalLabel;
  final Color centerColor;
  final Map<String, int> breakdown;
  final Color Function(String key) colorForKey;

  @override
  Widget build(BuildContext context) {
    final Widget legend = Column(
      mainAxisSize: MainAxisSize.min,
      children: breakdown.entries
          .map(
            (MapEntry<String, int> entry) => Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: _LegendRow(
                label: entry.key,
                value: entry.value.toString(),
                color: colorForKey(entry.key),
              ),
            ),
          )
          .toList(),
    );
    final Widget donut = _BreakdownDonut(
      breakdown: breakdown,
      colorForKey: colorForKey,
      centerLabel: totalLabel,
      centerColor: centerColor,
    );
    // Same layout for both tiles so they stay organized side by side.
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        donut,
        const SizedBox(width: 20),
        Expanded(child: legend),
      ],
    );
  }
}

class _GradingRecordsTable extends StatelessWidget {
  const _GradingRecordsTable({required this.records});

  final List<_GradingEntry> records;

  static const TextStyle _headingStyle = TextStyle(
    color: _DashboardPalette.mutedForeground,
    fontWeight: FontWeight.w600,
    fontSize: 13,
  );

  static const TextStyle _cellStyle = TextStyle(
    color: _DashboardPalette.foreground,
    fontSize: 13,
  );

  @override
  Widget build(BuildContext context) {
    if (records.isEmpty) {
      return const Padding(
        padding: EdgeInsets.symmetric(vertical: 40),
        child: Center(
          child: Text(
            'No grading records for this day yet',
            style: TextStyle(color: _DashboardPalette.mutedForeground),
          ),
        ),
      );
    }

    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        return SizedBox(
          width: constraints.maxWidth,
          child: Table(
            defaultVerticalAlignment: TableCellVerticalAlignment.middle,
            columnWidths: const <int, TableColumnWidth>{
              0: FlexColumnWidth(1.6),
              1: FlexColumnWidth(1.2),
              2: FlexColumnWidth(1.2),
              3: FlexColumnWidth(1.0),
              4: FlexColumnWidth(1.8),
            },
            border: const TableBorder(
              horizontalInside: BorderSide(
                color: _DashboardPalette.glassBorder,
                width: 1,
              ),
            ),
            children: <TableRow>[
              TableRow(
                children: <Widget>[
                  _gradingHeaderCell('Date'),
                  _gradingHeaderCell('Size'),
                  _gradingHeaderCell('Quality'),
                  _gradingHeaderCell(
                    'Qty',
                    alignEnd: true,
                    padding: const EdgeInsets.fromLTRB(14, 10, 36, 16),
                  ),
                  _gradingHeaderCell(
                    'Grader',
                    padding: const EdgeInsets.fromLTRB(36, 10, 14, 16),
                  ),
                ],
              ),
              ...records.map(
                (_GradingEntry record) => TableRow(
                  children: <Widget>[
                    _gradingBodyCell(
                      Text(
                        record.time.trim().isEmpty
                            ? record.date
                            : '${record.date} ${record.time}',
                        style: _cellStyle,
                      ),
                    ),
                    _gradingBodyCell(_GradingSizeChip(size: record.size)),
                    _gradingBodyCell(
                      _GradingQualityChip(quality: record.quality),
                    ),
                    _gradingBodyCell(
                      Text(
                        record.quantity.toString(),
                        style: _cellStyle.copyWith(fontWeight: FontWeight.w700),
                        textAlign: TextAlign.right,
                      ),
                      alignEnd: true,
                      padding: const EdgeInsets.fromLTRB(14, 18, 36, 18),
                    ),
                    _gradingBodyCell(
                      Text(record.gradedBy, style: _cellStyle),
                      padding: const EdgeInsets.fromLTRB(36, 18, 14, 18),
                    ),
                  ],
                ),
              ),
            ],
          ),
        );
      },
    );
  }

  static Widget _gradingHeaderCell(
    String label, {
    bool alignEnd = false,
    EdgeInsetsGeometry padding = const EdgeInsets.fromLTRB(14, 10, 14, 16),
  }) {
    return Padding(
      padding: padding,
      child: Text(
        label,
        textAlign: alignEnd ? TextAlign.right : TextAlign.left,
        style: _headingStyle,
      ),
    );
  }

  static Widget _gradingBodyCell(
    Widget child, {
    bool alignEnd = false,
    EdgeInsetsGeometry padding = const EdgeInsets.symmetric(
      horizontal: 14,
      vertical: 18,
    ),
  }) {
    return Padding(
      padding: padding,
      child: alignEnd
          ? Align(alignment: Alignment.centerRight, child: child)
          : Align(alignment: Alignment.centerLeft, child: child),
    );
  }
}

class _GradingSizeChip extends StatelessWidget {
  const _GradingSizeChip({required this.size});

  final String size;

  @override
  Widget build(BuildContext context) {
    final Color color = _gradingSizeColor(size);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        size,
        style: TextStyle(
          color: color,
          fontSize: 12,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }
}

class _GradingQualityChip extends StatelessWidget {
  const _GradingQualityChip({required this.quality});

  final String quality;

  @override
  Widget build(BuildContext context) {
    final Color color = _gradingQualityColor(quality);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        quality,
        style: TextStyle(
          color: color,
          fontSize: 12,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }
}

Color _gradingQualityColor(String quality) {
  switch (quality) {
    case 'Good':
      return const Color(0xFF2ED573); // vivid green
    case 'Cracked':
      return const Color(0xFFFF6B6B); // bright coral-red
    case 'Dirty':
      return const Color(0xFFFFC043); // bright amber
    default:
      return _DashboardPalette.mutedForeground;
  }
}

Color _gradingSizeColor(String size) {
  switch (AppState.normalizeSellableSize(size)) {
    case 'Small':
      return const Color(0xFFB388FF); // bright violet
    case 'Medium':
      return const Color(0xFF4FC3F7); // bright sky blue
    case 'Large':
      return const Color(0xFFFFD54F); // bright gold
    case 'Jumbo':
      return const Color(0xFFFF8A65); // bright coral
    default:
      return _DashboardPalette.mutedForeground;
  }
}

class _GradingEntry {
  const _GradingEntry({
    required this.id,
    required this.date,
    required this.time,
    required this.batchId,
    required this.size,
    required this.quality,
    required this.quantity,
    required this.gradedBy,
  });

  final String id;
  final String date;
  final String time;
  final String batchId;
  final String size;
  final String quality;
  final int quantity;
  final String gradedBy;
}

class InventoryScreen extends StatefulWidget {
  const InventoryScreen({super.key, required this.appState});

  final AppState appState;

  @override
  State<InventoryScreen> createState() => _InventoryScreenState();
}

class _InventoryScreenState extends State<InventoryScreen> {
  late List<InventoryItem> _items;
  late DateTime _viewDay;

  @override
  void initState() {
    super.initState();
    _viewDay = _dashboardDay(DateTime.now());
    widget.appState.addListener(_onAppState);
    _reloadFromAppState();
  }

  void _onAppState() {
    if (!mounted) {
      return;
    }
    setState(_reloadFromAppState);
  }

  void _reloadFromAppState() {
    _items = List<InventoryItem>.from(widget.appState.inventoryItems);
  }

  @override
  void dispose() {
    widget.appState.removeListener(_onAppState);
    super.dispose();
  }

  bool get _isViewingToday => _viewDay == _dashboardDay(DateTime.now());

  String get _activeDateString => _toIsoDate(_viewDay);

  int _qtyById(String id) {
    for (final InventoryItem item in _items) {
      if (item.id == id) {
        return item.quantity;
      }
    }
    return 0;
  }

  /// Rejected waste for the selected day.
  int get _rejectedEggs {
    if (!_isViewingToday) {
      return widget.appState.damagedCountForDate(_viewDay);
    }
    final int stored = _qtyById('inv-reject');
    // Dirty/waste from live QC counts as rejected when stock row is empty.
    final int liveWaste = widget.appState.liveDirtyEggs;
    return stored > liveWaste ? stored : liveWaste;
  }

  int _eggsForSize(String size) {
    if (_isViewingToday) {
      return widget.appState.eggsAvailableForSize(size);
    }
    final String key = AppState.normalizeSellableSize(size);
    final String iso = _activeDateString;
    return widget.appState.gradingRecords
        .where(
          (GradingRecord record) =>
              record.date == iso &&
              record.quality.trim().toLowerCase() == 'good' &&
              AppState.normalizeSellableSize(record.size) == key,
        )
        .fold<int>(0, (int sum, GradingRecord record) => sum + record.quantity);
  }

  int _traysForSize(String size) => _eggsForSize(size) ~/ AppState.eggsPerTray;

  int get _sellableEggs {
    if (_isViewingToday) {
      return widget.appState.availableSellableEggs;
    }
    return AppState.sellableEggSizes.fold<int>(
      0,
      (int sum, String size) => sum + _eggsForSize(size),
    );
  }

  @override
  Widget build(BuildContext context) {
    final int sellableEggs = _sellableEggs;
    final int rejected = _rejectedEggs;
    final int fullTrays = AppState.sellableEggSizes.fold<int>(
      0,
      (int sum, String size) => sum + _traysForSize(size),
    );
    final List<_ProductionStat> stats = <_ProductionStat>[
      _ProductionStat(
        icon: Icons.egg_alt_outlined,
        iconColor: _DashboardPalette.primary,
        label: _isViewingToday ? 'Ready to sell' : 'Good eggs this day',
        value: sellableEggs.toString(),
        suffix: 'eggs',
      ),
      _ProductionStat(
        icon: Icons.grid_view_rounded,
        iconColor: const Color(0xFF8BB4E8),
        label: _isViewingToday ? 'Full trays' : 'Full trays this day',
        value: fullTrays.toString(),
        suffix: fullTrays == 1 ? 'tray' : 'trays',
      ),
      _ProductionStat(
        icon: Icons.delete_outline_rounded,
        iconColor: const Color(0xFFFF6B6B),
        label: _isViewingToday ? 'Rejected' : 'Rejected this day',
        value: rejected.toString(),
        suffix: 'eggs',
      ),
    ];

    final Widget dayCalendar = _InventoryDayCalendar(
      appState: widget.appState,
      selected: _viewDay,
      onDaySelected: (DateTime day) {
        setState(() => _viewDay = _dashboardDay(day));
      },
    );

    final Widget stockColumn = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        _ModulePageHeader(
          icon: Icons.inventory_2_outlined,
          title: 'Inventory',
          subtitle: _isViewingToday
              ? 'What’s available to sell today · ${_shortMonthDay(_viewDay)}'
              : 'Stock snapshot for ${_shortMonthDay(_viewDay)}',
          actions: <Widget>[
            if (!_isViewingToday)
              TextButton.icon(
                onPressed: () =>
                    setState(() => _viewDay = _dashboardDay(DateTime.now())),
                icon: const Icon(Icons.today_outlined, size: 18),
                label: const Text('Back to today'),
                style: TextButton.styleFrom(
                  foregroundColor: _DashboardPalette.primary,
                ),
              ),
          ],
        ),
        const SizedBox(height: 16),
        _ProductionStatGrid(stats: stats),
        const SizedBox(height: 16),
        _GlassSection(
          title: 'Stock by size',
          titleIcon: Icons.scale_outlined,
          trailing: const Text(
            '1 tray = 30 eggs',
            style: TextStyle(
              color: _DashboardPalette.mutedForeground,
              fontSize: 12,
              fontWeight: FontWeight.w600,
            ),
          ),
          child: sellableEggs == 0
              ? Padding(
                  padding: const EdgeInsets.symmetric(vertical: 28),
                  child: Column(
                    children: <Widget>[
                      Icon(
                        Icons.inventory_2_outlined,
                        size: 36,
                        color: _DashboardPalette.mutedForeground.withValues(
                          alpha: 0.7,
                        ),
                      ),
                      const SizedBox(height: 12),
                      Text(
                        _isViewingToday
                            ? 'No sellable eggs in stock yet — sorting will fill this.'
                            : 'No good eggs recorded for ${_shortMonthDay(_viewDay)} yet.',
                        textAlign: TextAlign.center,
                        style: const TextStyle(
                          color: _DashboardPalette.mutedForeground,
                          height: 1.4,
                        ),
                      ),
                      const SizedBox(height: 6),
                      const Text(
                        'Pick another day on the calendar, or wait for new sorting.',
                        textAlign: TextAlign.center,
                        style: TextStyle(
                          color: _DashboardPalette.mutedForeground,
                          fontSize: 12.5,
                          height: 1.35,
                        ),
                      ),
                    ],
                  ),
                )
              : LayoutBuilder(
                  builder: (BuildContext context, BoxConstraints constraints) {
                    final bool fourUp =
                        constraints.maxWidth >= EggBreakpoints.medium;
                    final bool twoUp =
                        constraints.maxWidth >= EggBreakpoints.compact;
                    if (fourUp) {
                      return IntrinsicHeight(
                        child: Row(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: <Widget>[
                            for (
                              int i = 0;
                              i < AppState.sellableEggSizes.length;
                              i++
                            ) ...<Widget>[
                              if (i > 0) const SizedBox(width: 12),
                              Expanded(
                                child: _SizeStockCard(
                                  size: AppState.sellableEggSizes[i],
                                  eggs: _eggsForSize(
                                    AppState.sellableEggSizes[i],
                                  ),
                                  trays: _traysForSize(
                                    AppState.sellableEggSizes[i],
                                  ),
                                ),
                              ),
                            ],
                          ],
                        ),
                      );
                    }
                    final int columns = twoUp ? 2 : 1;
                    final double width =
                        (constraints.maxWidth - 12 * (columns - 1)) / columns;
                    return Wrap(
                      spacing: 12,
                      runSpacing: 12,
                      children: <Widget>[
                        for (final String size in AppState.sellableEggSizes)
                          SizedBox(
                            width: width,
                            child: _SizeStockCard(
                              size: size,
                              eggs: _eggsForSize(size),
                              trays: _traysForSize(size),
                            ),
                          ),
                      ],
                    );
                  },
                ),
        ),
      ],
    );

    return EggScaffold(
      appState: widget.appState,
      title: 'Inventory',
      selectedRoute: AppPaths.inventory,
      body: LayoutBuilder(
        builder: (BuildContext context, BoxConstraints constraints) {
          final bool wide = constraints.maxWidth >= 980;
          if (!wide) {
            return Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                stockColumn,
                const SizedBox(height: 16),
                dayCalendar,
              ],
            );
          }
          return Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Expanded(child: stockColumn),
              const SizedBox(width: 16),
              SizedBox(width: 300, child: dayCalendar),
            ],
          );
        },
      ),
    );
  }
}

/// Right-side day picker — Inventory stock follows the selected date only.
class _InventoryDayCalendar extends StatefulWidget {
  const _InventoryDayCalendar({
    required this.appState,
    required this.selected,
    required this.onDaySelected,
  });

  final AppState appState;
  final DateTime selected;
  final ValueChanged<DateTime> onDaySelected;

  @override
  State<_InventoryDayCalendar> createState() => _InventoryDayCalendarState();
}

class _InventoryDayCalendarState extends State<_InventoryDayCalendar> {
  late DateTime _visibleMonth;

  @override
  void initState() {
    super.initState();
    final DateTime selected = _dashboardDay(widget.selected);
    _visibleMonth = DateTime(selected.year, selected.month);
  }

  @override
  void didUpdateWidget(covariant _InventoryDayCalendar oldWidget) {
    super.didUpdateWidget(oldWidget);
    final DateTime selected = _dashboardDay(widget.selected);
    if (selected.year != _visibleMonth.year ||
        selected.month != _visibleMonth.month) {
      _visibleMonth = DateTime(selected.year, selected.month);
    }
  }

  void _shiftMonth(int delta) {
    setState(() {
      _visibleMonth = DateTime(_visibleMonth.year, _visibleMonth.month + delta);
    });
  }

  int _goodEggsOnDay(DateTime day) {
    final DateTime date = _dashboardDay(day);
    if (date == _dashboardDay(DateTime.now())) {
      return widget.appState.availableSellableEggs;
    }
    final String iso = _dashboardIsoDate(date);
    return widget.appState.gradingRecords
        .where(
          (GradingRecord record) =>
              record.date == iso &&
              record.quality.trim().toLowerCase() == 'good',
        )
        .fold<int>(0, (int sum, GradingRecord record) => sum + record.quantity);
  }

  @override
  Widget build(BuildContext context) {
    final DateTime today = _dashboardDay(DateTime.now());
    final DateTime selected = _dashboardDay(widget.selected);
    final int daysInMonth = DateTime(
      _visibleMonth.year,
      _visibleMonth.month + 1,
      0,
    ).day;
    final int leading =
        DateTime(_visibleMonth.year, _visibleMonth.month, 1).weekday -
        DateTime.monday;
    final List<DateTime?> cells = <DateTime?>[
      ...List<DateTime?>.filled(leading, null),
      for (int day = 1; day <= daysInMonth; day++)
        DateTime(_visibleMonth.year, _visibleMonth.month, day),
    ];
    while (cells.length % 7 != 0) {
      cells.add(null);
    }
    final String monthTitle =
        '${_shortMonthDay(DateTime(_visibleMonth.year, _visibleMonth.month, 1)).split(' ').first} ${_visibleMonth.year}';
    final bool viewingToday = selected == today;

    return Container(
      padding: const EdgeInsets.fromLTRB(14, 12, 14, 14),
      decoration: BoxDecoration(
        color: _DashboardPalette.glassBackground,
        borderRadius: BorderRadius.circular(22),
        border: Border.all(color: _DashboardPalette.glassBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Row(
            children: <Widget>[
              const Icon(
                Icons.calendar_month_outlined,
                color: _DashboardPalette.primary,
                size: 18,
              ),
              const SizedBox(width: 8),
              const Expanded(
                child: Text(
                  'Pick a day',
                  style: TextStyle(
                    color: _DashboardPalette.foreground,
                    fontWeight: FontWeight.w800,
                    fontSize: 14,
                  ),
                ),
              ),
              if (!viewingToday)
                TextButton(
                  onPressed: () => widget.onDaySelected(today),
                  style: TextButton.styleFrom(
                    foregroundColor: _DashboardPalette.primary,
                    padding: const EdgeInsets.symmetric(horizontal: 8),
                    minimumSize: Size.zero,
                    tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  ),
                  child: const Text('Today'),
                ),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            viewingToday
                ? 'Green dots = days with good eggs · viewing today'
                : 'Green dots = days with good eggs · ${_shortMonthDay(selected)}',
            style: const TextStyle(
              color: _DashboardPalette.mutedForeground,
              fontSize: 12,
            ),
          ),
          const SizedBox(height: 8),
          Row(
            children: <Widget>[
              IconButton(
                onPressed: () => _shiftMonth(-1),
                icon: const Icon(Icons.chevron_left_rounded),
                color: _DashboardPalette.foreground,
                visualDensity: VisualDensity.compact,
              ),
              Expanded(
                child: Text(
                  monthTitle,
                  textAlign: TextAlign.center,
                  style: const TextStyle(
                    color: _DashboardPalette.foreground,
                    fontWeight: FontWeight.w800,
                  ),
                ),
              ),
              IconButton(
                onPressed: () => _shiftMonth(1),
                icon: const Icon(Icons.chevron_right_rounded),
                color: _DashboardPalette.foreground,
                visualDensity: VisualDensity.compact,
              ),
            ],
          ),
          Row(
            children: _weekDayLabels
                .map(
                  (String label) => Expanded(
                    child: Text(
                      label,
                      textAlign: TextAlign.center,
                      style: const TextStyle(
                        color: _DashboardPalette.mutedForeground,
                        fontSize: 11,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                )
                .toList(),
          ),
          const SizedBox(height: 6),
          for (int row = 0; row < cells.length ~/ 7; row++)
            Row(
              children: <Widget>[
                for (int column = 0; column < 7; column++)
                  Expanded(
                    child: _DayCell(
                      day: cells[row * 7 + column],
                      selected: cells[row * 7 + column] == selected,
                      today: cells[row * 7 + column] == today,
                      eggs: cells[row * 7 + column] == null
                          ? 0
                          : _goodEggsOnDay(cells[row * 7 + column]!),
                      onTap: cells[row * 7 + column] == null
                          ? null
                          : () {
                              final DateTime day = cells[row * 7 + column]!;
                              if (day.isAfter(today)) {
                                return;
                              }
                              widget.onDaySelected(_dashboardDay(day));
                            },
                    ),
                  ),
              ],
            ),
        ],
      ),
    );
  }
}

class _SizeStockCard extends StatelessWidget {
  const _SizeStockCard({
    required this.size,
    required this.eggs,
    required this.trays,
  });

  final String size;
  final int eggs;
  final int trays;

  @override
  Widget build(BuildContext context) {
    final Color accent = _gradingSizeColor(size);
    final int remainder = eggs % AppState.eggsPerTray;
    final int needed = remainder == 0 && eggs > 0
        ? 0
        : AppState.eggsPerTray - remainder;
    final double progress = eggs == 0
        ? 0
        : (remainder == 0 ? 1.0 : remainder / AppState.eggsPerTray);
    final String trayLabel = trays == 1 ? '1 full tray' : '$trays full trays';
    final String nextLabel = eggs == 0
        ? 'Waiting for eggs'
        : (needed == 0 ? 'Tray complete' : 'Needs $needed more for next tray');

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.fromLTRB(12, 12, 12, 12),
      decoration: BoxDecoration(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: accent.withValues(alpha: 0.45)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Container(
                width: 8,
                height: 8,
                decoration: BoxDecoration(
                  color: accent,
                  shape: BoxShape.circle,
                ),
              ),
              const SizedBox(width: 6),
              Text(
                size,
                style: TextStyle(
                  color: accent,
                  fontWeight: FontWeight.w800,
                  fontSize: 12,
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          Text(
            '$eggs',
            style: const TextStyle(
              color: _DashboardPalette.foreground,
              fontWeight: FontWeight.w800,
              fontSize: 26,
              height: 1,
            ),
          ),
          const SizedBox(height: 2),
          const Text(
            'eggs',
            style: TextStyle(
              color: _DashboardPalette.mutedForeground,
              fontSize: 11,
              fontWeight: FontWeight.w600,
            ),
          ),
          const SizedBox(height: 10),
          ClipRRect(
            borderRadius: BorderRadius.circular(99),
            child: LinearProgressIndicator(
              value: progress,
              minHeight: 6,
              backgroundColor: accent.withValues(alpha: 0.14),
              color: accent,
            ),
          ),
          const SizedBox(height: 8),
          Text(
            trayLabel,
            style: const TextStyle(
              color: _DashboardPalette.mutedForeground,
              fontSize: 11,
              fontWeight: FontWeight.w600,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            nextLabel,
            style: TextStyle(
              color: accent.withValues(alpha: 0.9),
              fontSize: 11,
              fontWeight: FontWeight.w700,
            ),
          ),
        ],
      ),
    );
  }
}

enum _ReportPeriod { daily, weekly, monthly }

class ReportsScreen extends StatefulWidget {
  const ReportsScreen({super.key, required this.appState});

  final AppState appState;

  @override
  State<ReportsScreen> createState() => _ReportsScreenState();
}

class _ReportsScreenState extends State<ReportsScreen> {
  static const List<String> _salesSizes = AppState.sellableEggSizes;

  _ReportPeriod _selectedPeriod = _ReportPeriod.weekly;
  late DateTime _salesViewDay;
  late DateTime _chartAnchorDay;
  _SalesUnitFilter _salesUnitFilter = _SalesUnitFilter.piece;
  String _salesSizeFilter = 'all';

  @override
  void initState() {
    super.initState();
    final DateTime today = _dashboardDay(DateTime.now());
    _salesViewDay = today;
    _chartAnchorDay = today;
    widget.appState.addListener(_onAppState);
  }

  @override
  void dispose() {
    widget.appState.removeListener(_onAppState);
    super.dispose();
  }

  void _onAppState() {
    if (mounted) {
      setState(() {});
    }
  }

  bool get _isChartAnchorToday =>
      _chartAnchorDay == _dashboardDay(DateTime.now());

  Future<void> _pickChartDay() async {
    final DateTime? picked = await _showFloatingEggCalendar(
      context: context,
      appState: widget.appState,
      selected: _chartAnchorDay,
    );
    if (picked == null || !mounted) {
      return;
    }
    setState(() => _chartAnchorDay = _dashboardDay(picked));
  }

  Widget _chartCalendarTrailing() {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        TextButton.icon(
          onPressed: _pickChartDay,
          icon: const Icon(Icons.calendar_month_outlined, size: 18),
          label: Text(
            _isChartAnchorToday ? 'Calendar' : _toIsoDate(_chartAnchorDay),
            style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
          ),
          style: TextButton.styleFrom(
            foregroundColor: _DashboardPalette.primary,
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
            minimumSize: Size.zero,
            tapTargetSize: MaterialTapTargetSize.shrinkWrap,
          ),
        ),
        if (!_isChartAnchorToday)
          TextButton(
            onPressed: () =>
                setState(() => _chartAnchorDay = _dashboardDay(DateTime.now())),
            style: TextButton.styleFrom(
              foregroundColor: _DashboardPalette.primary,
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
              minimumSize: Size.zero,
              tapTargetSize: MaterialTapTargetSize.shrinkWrap,
            ),
            child: const Text('Today'),
          ),
      ],
    );
  }

  String get _salesViewDayIso => _toIsoDate(_salesViewDay);

  bool get _isSalesViewingToday =>
      _salesViewDay == _dashboardDay(DateTime.now());

  List<EggSale> get _salesOnViewDay {
    return widget.appState.eggSales.where((EggSale sale) {
      final DateTime? parsed = DateTime.tryParse(sale.createdAt);
      return parsed != null && _dashboardDay(parsed) == _salesViewDay;
    }).toList();
  }

  List<EggSale> get _filteredDaySales {
    return _salesOnViewDay.where((EggSale sale) {
      if (_salesUnitFilter == _SalesUnitFilter.piece && sale.perTray) {
        return false;
      }
      if (_salesUnitFilter == _SalesUnitFilter.tray && !sale.perTray) {
        return false;
      }
      if (_salesSizeFilter != 'all' && sale.size != _salesSizeFilter) {
        return false;
      }
      return true;
    }).toList();
  }

  List<EggSale> get _salesForSizeBreakdown {
    return _salesOnViewDay.where((EggSale sale) {
      if (_salesUnitFilter == _SalesUnitFilter.piece && sale.perTray) {
        return false;
      }
      if (_salesUnitFilter == _SalesUnitFilter.tray && !sale.perTray) {
        return false;
      }
      return true;
    }).toList();
  }

  void _selectSalesUnit(_SalesUnitFilter unit) {
    if (_salesUnitFilter == unit) {
      return;
    }
    setState(() => _salesUnitFilter = unit);
  }

  Future<void> _pickSalesViewDay() async {
    final DateTime now = DateTime.now();
    final DateTime? picked = await showDatePicker(
      context: context,
      initialDate: _salesViewDay,
      firstDate: DateTime(now.year - 2),
      lastDate: _dashboardDay(now),
      helpText: 'Choose sales date',
    );
    if (picked == null || !mounted) {
      return;
    }
    setState(() => _salesViewDay = _dashboardDay(picked));
  }

  String get _periodLabel {
    final DateTime anchor = _chartAnchorDay;
    String mon(int m) {
      const List<String> names = <String>[
        'Jan',
        'Feb',
        'Mar',
        'Apr',
        'May',
        'Jun',
        'Jul',
        'Aug',
        'Sep',
        'Oct',
        'Nov',
        'Dec',
      ];
      return names[m - 1];
    }

    switch (_selectedPeriod) {
      case _ReportPeriod.daily:
        return '${mon(anchor.month)} ${anchor.day}, ${anchor.year}';
      case _ReportPeriod.weekly:
        final DateTime start = _periodStart;
        return '${mon(start.month)} ${start.day} - ${mon(anchor.month)} ${anchor.day}, ${anchor.year}';
      case _ReportPeriod.monthly:
        return '${mon(anchor.month)} ${anchor.year}';
    }
  }

  String get _periodName {
    switch (_selectedPeriod) {
      case _ReportPeriod.daily:
        return 'daily';
      case _ReportPeriod.weekly:
        return 'weekly';
      case _ReportPeriod.monthly:
        return 'monthly';
    }
  }

  List<ReportTrendPoint> get _trendPoints {
    final DateTime end = _chartAnchorDay;
    switch (_selectedPeriod) {
      case _ReportPeriod.daily:
        return widget.appState.reportTrendPointsForRange(end, end);
      case _ReportPeriod.weekly:
        return widget.appState.reportTrendPointsForRange(_periodStart, end);
      case _ReportPeriod.monthly:
        return widget.appState.reportTrendPointsForRange(_periodStart, end);
    }
  }

  List<ReportBreakdownRow> get _breakdownRows =>
      widget.appState.reportBreakdownFor(_trendPoints);

  /// Sales-focused report (seller only): day Sales panel + sales CSV.
  /// Admin keeps full farm analytics under the same Sales panel.
  bool get _sellerMode => widget.appState.isSales;

  DateTime get _periodStart {
    final DateTime end = _chartAnchorDay;
    switch (_selectedPeriod) {
      case _ReportPeriod.daily:
        return end;
      case _ReportPeriod.weekly:
        return end.subtract(const Duration(days: 6));
      case _ReportPeriod.monthly:
        return DateTime(end.year, end.month, 1);
    }
  }

  List<EggSale> get _salesInPeriod {
    final DateTime start = _periodStart;
    final DateTime end = _chartAnchorDay;
    return widget.appState.eggSales.where((EggSale sale) {
      final DateTime? parsed = DateTime.tryParse(sale.createdAt);
      if (parsed == null) {
        return false;
      }
      final DateTime local = parsed.toLocal();
      final DateTime day = DateTime(local.year, local.month, local.day);
      return !day.isBefore(start) && !day.isAfter(end);
    }).toList();
  }

  String _csvEscape(String value) {
    final String safe = value.replaceAll('"', '""');
    if (safe.contains(',') || safe.contains('"') || safe.contains('\n')) {
      return '"$safe"';
    }
    return safe;
  }

  String get _exportPreview {
    if (_sellerMode) {
      final List<String> lines = <String>[
        'Date,Time,SoldBy,Size,Quantity,EggCount,UnitPrice,Total,Buyer,Seller',
        ..._salesInPeriod.map((EggSale sale) {
          final DateTime? parsed = DateTime.tryParse(sale.createdAt)?.toLocal();
          final String date = parsed == null
              ? ''
              : '${parsed.year}-${parsed.month.toString().padLeft(2, '0')}-${parsed.day.toString().padLeft(2, '0')}';
          final String time = parsed == null
              ? ''
              : '${parsed.hour.toString().padLeft(2, '0')}:${parsed.minute.toString().padLeft(2, '0')}';
          return <String>[
            date,
            time,
            sale.perTray ? 'tray' : 'piece',
            _csvEscape(sale.size),
            '${sale.quantity}',
            '${sale.eggCount}',
            sale.unitPrice.toStringAsFixed(2),
            sale.total.toStringAsFixed(2),
            _csvEscape(sale.buyer),
            _csvEscape(
              sale.sellerName.isNotEmpty ? sale.sellerName : sale.sellerEmail,
            ),
          ].join(',');
        }),
      ];
      return lines.join('\n');
    }
    final List<ReportTrendPoint> rows = _trendPoints;
    final List<String> csvLines = <String>[
      'Date,Production,Sales,Losses,Graded,Collected',
      ...rows.map(
        (ReportTrendPoint row) =>
            '${row.label},${row.production},${row.sales},'
            '${row.losses},${row.graded},${row.collected}',
      ),
    ];
    return csvLines.join('\n');
  }

  void _exportCsv() {
    final DateTime now = DateTime.now();
    final String stamp =
        '${now.year}-${now.month.toString().padLeft(2, '0')}-${now.day.toString().padLeft(2, '0')}';
    final String fileName = _sellerMode
        ? 'egg-sales-report-$_periodName-$stamp.csv'
        : 'egg-report-$_periodName-$stamp.csv';
    final String csv = _exportPreview;
    final bool empty = _sellerMode
        ? _salesInPeriod.isEmpty
        : _trendPoints.isEmpty;
    if (!empty) {
      downloadTextFile(fileName, '$csv\n');
    }
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          empty
              ? (_sellerMode
                    ? 'No sales in this period yet — record your first sale to get started.'
                    : 'Nothing to export yet — keep sorting, or check back after live eggs come in.')
              : 'Downloaded $fileName'
                    '${_sellerMode ? ' (${_salesInPeriod.length} sale(s))' : ' (${_trendPoints.length} day(s))'}.',
        ),
      ),
    );
  }

  Widget _buildReportsSalesDayPanel() {
    final List<EggSale> filtered = _filteredDaySales;
    final List<EggSale> sizeScope = _salesForSizeBreakdown;
    final int eggsSold = filtered.fold<int>(
      0,
      (int sum, EggSale sale) => sum + sale.eggCount,
    );
    final int traysSold = filtered.fold<int>(
      0,
      (int sum, EggSale sale) => sum + (sale.perTray ? sale.quantity : 0),
    );
    final double revenue = filtered.fold<double>(
      0,
      (double sum, EggSale sale) => sum + sale.total,
    );
    final String dayTag = _isSalesViewingToday ? 'today' : _salesViewDayIso;

    return _GlassSection(
      title: 'Sales',
      titleIcon: Icons.point_of_sale_outlined,
      trailing: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          if (!_isSalesViewingToday)
            TextButton(
              onPressed: () =>
                  setState(() => _salesViewDay = _dashboardDay(DateTime.now())),
              child: const Text('Today'),
            ),
          OutlinedButton.icon(
            onPressed: _pickSalesViewDay,
            icon: const Icon(Icons.calendar_month_outlined, size: 18),
            label: Text(_isSalesViewingToday ? 'Today' : _salesViewDayIso),
            style: OutlinedButton.styleFrom(
              foregroundColor: _DashboardPalette.foreground,
              side: const BorderSide(color: _DashboardPalette.glassBorder),
              visualDensity: VisualDensity.compact,
            ),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          const Text(
            'Unit',
            style: TextStyle(
              color: _DashboardPalette.mutedForeground,
              fontSize: 12,
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 8),
          Row(
            children: <Widget>[
              _SalesFilterChip(
                label: 'Pieces',
                selected: _salesUnitFilter == _SalesUnitFilter.piece,
                onTap: () => _selectSalesUnit(_SalesUnitFilter.piece),
              ),
              const SizedBox(width: 8),
              _SalesFilterChip(
                label: 'Trays',
                selected: _salesUnitFilter == _SalesUnitFilter.tray,
                onTap: () => _selectSalesUnit(_SalesUnitFilter.tray),
              ),
            ],
          ),
          const SizedBox(height: 16),
          AnimatedSwitcher(
            duration: const Duration(milliseconds: 220),
            switchInCurve: Curves.easeOut,
            switchOutCurve: Curves.easeIn,
            transitionBuilder: (Widget child, Animation<double> animation) {
              return FadeTransition(
                opacity: animation,
                child: SlideTransition(
                  position: Tween<Offset>(
                    begin: const Offset(0.04, 0),
                    end: Offset.zero,
                  ).animate(animation),
                  child: child,
                ),
              );
            },
            child: KeyedSubtree(
              key: ValueKey<String>(
                '${_salesUnitFilter.name}|$_salesSizeFilter|$_salesViewDayIso',
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: <Widget>[
                  LayoutBuilder(
                    builder:
                        (BuildContext context, BoxConstraints constraints) {
                          final int columns =
                              constraints.maxWidth >= EggBreakpoints.medium
                              ? 3
                              : constraints.maxWidth >= EggBreakpoints.compact
                              ? 2
                              : 1;
                          final double width =
                              (constraints.maxWidth - 12 * (columns - 1)) /
                              columns;
                          final List<Widget> cards = <Widget>[
                            _SalesMetric(
                              icon: Icons.egg_alt_outlined,
                              label: 'Eggs sold · $dayTag',
                              value: '$eggsSold',
                            ),
                            _SalesMetric(
                              icon: Icons.inventory_2_outlined,
                              label: 'Trays sold · $dayTag',
                              value: '$traysSold',
                            ),
                            _SalesMetric(
                              icon: Icons.payments_outlined,
                              label: 'Revenue · $dayTag',
                              value: _peso(revenue),
                              accent: _DashboardPalette.success,
                            ),
                          ];
                          return Wrap(
                            spacing: 12,
                            runSpacing: 12,
                            children: cards
                                .map(
                                  (Widget card) =>
                                      SizedBox(width: width, child: card),
                                )
                                .toList(),
                          );
                        },
                  ),
                  const SizedBox(height: 16),
                  const Text(
                    'Sold by size',
                    style: TextStyle(
                      color: _DashboardPalette.mutedForeground,
                      fontSize: 12,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 8),
                  LayoutBuilder(
                    builder:
                        (BuildContext context, BoxConstraints constraints) {
                          final int columns =
                              constraints.maxWidth >= EggBreakpoints.medium
                              ? 4
                              : constraints.maxWidth >= EggBreakpoints.compact
                              ? 2
                              : 1;
                          final double width =
                              (constraints.maxWidth - 12 * (columns - 1)) /
                              columns;
                          return Wrap(
                            spacing: 12,
                            runSpacing: 12,
                            children: <Widget>[
                              for (final String size in _salesSizes)
                                SizedBox(
                                  width: width,
                                  child: _SalesSizeSoldTile(
                                    size: size,
                                    eggs: sizeScope
                                        .where((EggSale s) => s.size == size)
                                        .fold<int>(
                                          0,
                                          (int sum, EggSale s) =>
                                              sum + s.eggCount,
                                        ),
                                    trays: sizeScope
                                        .where(
                                          (EggSale s) =>
                                              s.size == size && s.perTray,
                                        )
                                        .fold<int>(
                                          0,
                                          (int sum, EggSale s) =>
                                              sum + s.quantity,
                                        ),
                                    selected: _salesSizeFilter == size,
                                    onTap: () => setState(() {
                                      _salesSizeFilter =
                                          _salesSizeFilter == size
                                          ? 'all'
                                          : size;
                                    }),
                                  ),
                                ),
                            ],
                          );
                        },
                  ),
                  if (filtered.isNotEmpty) ...<Widget>[
                    const SizedBox(height: 16),
                    Column(
                      children: <Widget>[
                        for (final EggSale sale in filtered)
                          _SaleHistoryRow(sale: sale),
                      ],
                    ),
                  ],
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return EggScaffold(
      appState: widget.appState,
      title: 'Reports',
      selectedRoute: AppPaths.reports,
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          LayoutBuilder(
            builder: (BuildContext context, BoxConstraints constraints) {
              final bool stackHeader =
                  constraints.maxWidth < EggBreakpoints.compact;
              final Widget titleBlock = Row(
                children: <Widget>[
                  Container(
                    width: 48,
                    height: 48,
                    decoration: BoxDecoration(
                      color: _DashboardPalette.primary.withValues(alpha: 0.12),
                      borderRadius: BorderRadius.circular(16),
                    ),
                    child: const Icon(
                      Icons.insert_chart_outlined,
                      color: _DashboardPalette.primary,
                    ),
                  ),
                  const SizedBox(width: 14),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          'REPORTS & SUMMARIES',
                          style: Theme.of(context).textTheme.headlineSmall
                              ?.copyWith(
                                color: _DashboardPalette.foreground,
                                fontWeight: FontWeight.w800,
                                letterSpacing: 1.2,
                              ),
                        ),
                      ],
                    ),
                  ),
                ],
              );
              final Widget exportButton = FilledButton.icon(
                onPressed: _exportCsv,
                style: FilledButton.styleFrom(
                  backgroundColor: _DashboardPalette.primary,
                  foregroundColor: _DashboardPalette.primaryForeground,
                  padding: const EdgeInsets.symmetric(
                    horizontal: 18,
                    vertical: 16,
                  ),
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(16),
                  ),
                ),
                icon: const Icon(Icons.download_rounded),
                label: Text(_sellerMode ? 'Generate / Download' : 'Export CSV'),
              );
              if (stackHeader) {
                return Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: <Widget>[
                    titleBlock,
                    const SizedBox(height: 12),
                    Align(alignment: Alignment.centerLeft, child: exportButton),
                  ],
                );
              }
              return Row(
                children: <Widget>[
                  Expanded(child: titleBlock),
                  const SizedBox(width: 12),
                  exportButton,
                ],
              );
            },
          ),
          const SizedBox(height: 18),
          _GlassSection(
            title: 'Reporting Period',
            titleIcon: Icons.calendar_month_outlined,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: <Widget>[
                    _ReportsPeriodChip(
                      label: 'Daily',
                      selected: _selectedPeriod == _ReportPeriod.daily,
                      onTap: () {
                        setState(() => _selectedPeriod = _ReportPeriod.daily);
                      },
                    ),
                    _ReportsPeriodChip(
                      label: 'Weekly',
                      selected: _selectedPeriod == _ReportPeriod.weekly,
                      onTap: () {
                        setState(() => _selectedPeriod = _ReportPeriod.weekly);
                      },
                    ),
                    _ReportsPeriodChip(
                      label: 'Monthly',
                      selected: _selectedPeriod == _ReportPeriod.monthly,
                      onTap: () {
                        setState(() => _selectedPeriod = _ReportPeriod.monthly);
                      },
                    ),
                  ],
                ),
                const SizedBox(height: 14),
                Text(
                  _periodLabel,
                  style: const TextStyle(
                    color: _DashboardPalette.mutedForeground,
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 18),
          // Day Sales panel: seller desk + admin only (workers cannot handle sales).
          if (widget.appState.isAdmin || widget.appState.isSales)
            _buildReportsSalesDayPanel(),
          if (!_sellerMode) ...<Widget>[
            const SizedBox(height: 18),
            _GlassSection(
              title: 'Overview Trend',
              titleIcon: Icons.show_chart_rounded,
              trailing: _chartCalendarTrailing(),
              child: _ReportsTrendChart(
                points: _trendPoints,
                periodLabel: _periodLabel,
              ),
            ),
          ],
          if (!_sellerMode) ...<Widget>[
            const SizedBox(height: 18),
            _GlassSection(
              title: _selectedPeriod == _ReportPeriod.monthly
                  ? 'Monthly Breakdown by Day'
                  : _selectedPeriod == _ReportPeriod.daily
                  ? 'Daily Breakdown'
                  : 'Weekly Breakdown by Day',
              titleIcon: Icons.bar_chart_rounded,
              trailing: _chartCalendarTrailing(),
              child: _ReportsBreakdownChart(rows: _breakdownRows),
            ),
          ],
        ],
      ),
    );
  }
}

class _ReportsPeriodChip extends StatelessWidget {
  const _ReportsPeriodChip({
    required this.label,
    required this.selected,
    required this.onTap,
  });

  final String label;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(14),
      child: Ink(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        decoration: BoxDecoration(
          color: selected
              ? _DashboardPalette.primary.withValues(alpha: 0.14)
              : Colors.transparent,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(
            color: selected
                ? _DashboardPalette.primary
                : _DashboardPalette.glassBorder,
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            color: selected
                ? _DashboardPalette.primary
                : _DashboardPalette.mutedForeground,
            fontWeight: FontWeight.w700,
          ),
        ),
      ),
    );
  }
}

class _ReportsTrendChart extends StatelessWidget {
  const _ReportsTrendChart({required this.points, required this.periodLabel});

  final List<ReportTrendPoint> points;
  final String periodLabel;

  static const Color _totalColor = Color(0xFFEFB73E);
  static const Color _cleanColor = Color(0xFF3DBA6A);
  static const Color _crackedColor = Color(0xFFE1645A);
  static const Color _dirtyColor = Color(0xFFE8AA34);

  @override
  Widget build(BuildContext context) {
    if (points.isEmpty) {
      return const Padding(
        padding: EdgeInsets.symmetric(vertical: 24),
        child: Text(
          'No trend data for this period yet. Check back after a few busy sorting days.',
          style: TextStyle(color: _DashboardPalette.mutedForeground),
        ),
      );
    }

    final int totalSum = points.fold<int>(
      0,
      (int s, ReportTrendPoint p) =>
          s + (p.totalClassified > 0 ? p.totalClassified : p.production),
    );
    final int cleanSum = points.fold<int>(
      0,
      (int s, ReportTrendPoint p) => s + p.clean,
    );
    final int crackedSum = points.fold<int>(
      0,
      (int s, ReportTrendPoint p) => s + p.cracked,
    );
    final int dirtySum = points.fold<int>(
      0,
      (int s, ReportTrendPoint p) => s + p.dirty,
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Text(
          'Daily Egg Classification ($periodLabel)',
          style: const TextStyle(
            color: _DashboardPalette.mutedForeground,
            fontSize: 13,
            fontWeight: FontWeight.w500,
          ),
        ),
        const SizedBox(height: 14),
        SizedBox(height: 300, child: _ClassificationLineChart(points: points)),
        const SizedBox(height: 14),
        Wrap(
          alignment: WrapAlignment.center,
          spacing: 10,
          runSpacing: 8,
          children: <Widget>[
            _TrendLegendChip(color: _totalColor, label: 'Total ($totalSum)'),
            _TrendLegendChip(color: _cleanColor, label: 'Clean ($cleanSum)'),
            _TrendLegendChip(
              color: _crackedColor,
              label: 'Cracked ($crackedSum)',
            ),
            _TrendLegendChip(color: _dirtyColor, label: 'Dirty ($dirtySum)'),
          ],
        ),
      ],
    );
  }
}

class _TrendLegendChip extends StatelessWidget {
  const _TrendLegendChip({required this.color, required this.label});

  final Color color;
  final String label;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
      decoration: BoxDecoration(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(999),
        border: Border.all(color: _DashboardPalette.glassBorder),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Container(
            width: 10,
            height: 10,
            decoration: BoxDecoration(color: color, shape: BoxShape.circle),
          ),
          const SizedBox(width: 8),
          Text(
            label,
            style: const TextStyle(
              color: _DashboardPalette.foreground,
              fontSize: 12,
              fontWeight: FontWeight.w600,
            ),
          ),
        ],
      ),
    );
  }
}

class _ClassificationLineChart extends StatelessWidget {
  const _ClassificationLineChart({required this.points});

  final List<ReportTrendPoint> points;

  @override
  Widget build(BuildContext context) {
    return CustomPaint(
      painter: _ClassificationLineChartPainter(points: points),
      child: const SizedBox.expand(),
    );
  }
}

class _ClassificationLineChartPainter extends CustomPainter {
  _ClassificationLineChartPainter({required this.points});

  final List<ReportTrendPoint> points;

  static const Color _totalColor = Color(0xFFEFB73E);
  static const Color _cleanColor = Color(0xFF3DBA6A);
  static const Color _crackedColor = Color(0xFFE1645A);
  static const Color _dirtyColor = Color(0xFFE8AA34);
  static const Color _gridColor = Color(0x33F6F1E7);
  static const Color _axisLabel = Color(0xFFB4A79A);

  int _dayTotal(ReportTrendPoint p) =>
      p.totalClassified > 0 ? p.totalClassified : p.production;

  @override
  void paint(Canvas canvas, Size size) {
    if (points.isEmpty) {
      return;
    }

    const double leftPad = 42;
    const double rightPad = 12;
    const double topPad = 28;
    const double bottomPad = 28;
    final Rect plot = Rect.fromLTRB(
      leftPad,
      topPad,
      size.width - rightPad,
      size.height - bottomPad,
    );

    final int rawMax = points
        .map(
          (ReportTrendPoint p) => <int>[
            _dayTotal(p),
            p.clean,
            p.cracked,
            p.dirty,
          ].reduce((int a, int b) => a > b ? a : b),
        )
        .reduce((int a, int b) => a > b ? a : b);
    final int niceMax = _niceMax(rawMax <= 0 ? 10 : rawMax);
    final int tickCount = 8;
    final double tickStep = niceMax / tickCount;

    final TextPainter axisTitle = TextPainter(
      text: const TextSpan(
        text: 'Egg Count',
        style: TextStyle(
          color: _axisLabel,
          fontSize: 11,
          fontWeight: FontWeight.w600,
        ),
      ),
      textDirection: TextDirection.ltr,
    )..layout();
    canvas.save();
    canvas.translate(14, plot.center.dy + axisTitle.width / 2);
    canvas.rotate(-1.57079632679);
    axisTitle.paint(canvas, Offset.zero);
    canvas.restore();

    final Paint gridPaint = Paint()
      ..color = _gridColor
      ..strokeWidth = 1;

    for (int i = 0; i <= tickCount; i++) {
      final double value = i * tickStep;
      final double y = plot.bottom - (value / niceMax) * plot.height;
      canvas.drawLine(Offset(plot.left, y), Offset(plot.right, y), gridPaint);
      final TextPainter label = TextPainter(
        text: TextSpan(
          text: value.round().toString(),
          style: const TextStyle(color: _axisLabel, fontSize: 10),
        ),
        textDirection: TextDirection.ltr,
      )..layout();
      label.paint(
        canvas,
        Offset(plot.left - label.width - 6, y - label.height / 2),
      );
    }

    final int n = points.length;
    final double dx = n <= 1 ? 0 : plot.width / (n - 1);

    Offset pointAt(int index, num value) {
      final double x = n <= 1 ? plot.center.dx : plot.left + index * dx;
      final double y = plot.bottom - (value / niceMax) * plot.height;
      return Offset(x, y);
    }

    List<Offset> seriesOf(int Function(ReportTrendPoint) pick) {
      return List<Offset>.generate(n, (int i) => pointAt(i, pick(points[i])));
    }

    final List<Offset> totalPts = seriesOf(_dayTotal);
    final List<Offset> cleanPts = seriesOf((ReportTrendPoint p) => p.clean);
    final List<Offset> crackedPts = seriesOf((ReportTrendPoint p) => p.cracked);
    final List<Offset> dirtyPts = seriesOf((ReportTrendPoint p) => p.dirty);

    void drawArea(List<Offset> pts, Color color) {
      if (pts.isEmpty) {
        return;
      }
      final Path fill = Path()..moveTo(pts.first.dx, plot.bottom);
      for (final Offset p in pts) {
        fill.lineTo(p.dx, p.dy);
      }
      fill
        ..lineTo(pts.last.dx, plot.bottom)
        ..close();
      canvas.drawPath(
        fill,
        Paint()
          ..shader = LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: <Color>[
              color.withValues(alpha: 0.28),
              color.withValues(alpha: 0.02),
            ],
          ).createShader(plot),
      );
    }

    void drawLine(List<Offset> pts, Color color, {double width = 2.4}) {
      if (pts.length < 2) {
        return;
      }
      final Path path = Path()..moveTo(pts.first.dx, pts.first.dy);
      for (int i = 1; i < pts.length; i++) {
        path.lineTo(pts[i].dx, pts[i].dy);
      }
      canvas.drawPath(
        path,
        Paint()
          ..color = color
          ..style = PaintingStyle.stroke
          ..strokeWidth = width
          ..strokeCap = StrokeCap.round
          ..strokeJoin = StrokeJoin.round,
      );
    }

    void drawMarkers(List<Offset> pts, Color color) {
      for (final Offset p in pts) {
        canvas.drawCircle(p, 5.5, Paint()..color = Colors.white);
        canvas.drawCircle(p, 3.6, Paint()..color = color);
      }
    }

    // Draw softer series first, total on top.
    drawArea(dirtyPts, _dirtyColor);
    drawLine(dirtyPts, _dirtyColor, width: 1.8);
    drawArea(crackedPts, _crackedColor);
    drawLine(crackedPts, _crackedColor, width: 1.8);
    drawArea(cleanPts, _cleanColor);
    drawLine(cleanPts, _cleanColor, width: 2.0);
    drawArea(totalPts, _totalColor);
    drawLine(totalPts, _totalColor, width: 2.6);

    drawMarkers(dirtyPts, _dirtyColor);
    drawMarkers(crackedPts, _crackedColor);
    drawMarkers(cleanPts, _cleanColor);
    drawMarkers(totalPts, _totalColor);

    for (int i = 0; i < n; i++) {
      final Offset tip = totalPts[i];
      final String text = _dayTotal(points[i]).toString();
      final TextPainter bubble = TextPainter(
        text: TextSpan(
          text: text,
          style: const TextStyle(
            color: Color(0xFF271C15),
            fontSize: 10,
            fontWeight: FontWeight.w800,
          ),
        ),
        textDirection: TextDirection.ltr,
      )..layout();
      final double bw = bubble.width + 10;
      final double bh = bubble.height + 6;
      final RRect rr = RRect.fromRectAndRadius(
        Rect.fromCenter(
          center: Offset(tip.dx, tip.dy - 16),
          width: bw,
          height: bh,
        ),
        const Radius.circular(6),
      );
      canvas.drawRRect(rr, Paint()..color = _totalColor);
      final Path tail = Path()
        ..moveTo(tip.dx - 4, tip.dy - 16 + bh / 2 - 1)
        ..lineTo(tip.dx, tip.dy - 7)
        ..lineTo(tip.dx + 4, tip.dy - 16 + bh / 2 - 1)
        ..close();
      canvas.drawPath(tail, Paint()..color = _totalColor);
      bubble.paint(
        canvas,
        Offset(tip.dx - bubble.width / 2, tip.dy - 16 - bubble.height / 2),
      );
    }

    for (int i = 0; i < n; i++) {
      final Offset xPoint = pointAt(i, 0);
      final TextPainter label = TextPainter(
        text: TextSpan(
          text: points[i].label,
          style: const TextStyle(
            color: Color(0xFFF6F1E7),
            fontSize: 11,
            fontWeight: FontWeight.w600,
          ),
        ),
        textDirection: TextDirection.ltr,
      )..layout();
      label.paint(canvas, Offset(xPoint.dx - label.width / 2, plot.bottom + 8));
    }
  }

  int _niceMax(int raw) {
    if (raw <= 10) {
      return 10;
    }
    final double step = raw / 8;
    final double mag = step <= 1
        ? 1
        : step <= 2
        ? 2
        : step <= 5
        ? 5
        : step <= 10
        ? 10
        : (step / 10).ceil() * 10.0;
    return (mag * 8).ceil();
  }

  @override
  bool shouldRepaint(covariant _ClassificationLineChartPainter oldDelegate) {
    return oldDelegate.points != points;
  }
}

class _ReportsBreakdownChart extends StatefulWidget {
  const _ReportsBreakdownChart({required this.rows});

  final List<ReportBreakdownRow> rows;

  static const Color _goodColor = Color(0xFF3DBA6A);
  static const Color _dirtyColor = Color(0xFFE8AA34);
  static const Color _crackedColor = Color(0xFFE1645A);

  @override
  State<_ReportsBreakdownChart> createState() => _ReportsBreakdownChartState();
}

class _ReportsBreakdownChartState extends State<_ReportsBreakdownChart> {
  int? _selectedIndex;

  @override
  void didUpdateWidget(covariant _ReportsBreakdownChart oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.rows.length != widget.rows.length ||
        (_selectedIndex != null && _selectedIndex! >= widget.rows.length)) {
      _selectedIndex = null;
    }
  }

  @override
  Widget build(BuildContext context) {
    final List<ReportBreakdownRow> rows = widget.rows;
    if (rows.isEmpty) {
      return const Padding(
        padding: EdgeInsets.symmetric(vertical: 24),
        child: Text(
          'No breakdown for this period yet. Data will appear as eggs are sorted.',
          style: TextStyle(color: _DashboardPalette.mutedForeground),
        ),
      );
    }

    final int rawMax = rows
        .map(
          (ReportBreakdownRow row) => <int>[
            row.good,
            row.dirty,
            row.cracked,
          ].reduce((int a, int b) => a > b ? a : b),
        )
        .reduce((int a, int b) => a > b ? a : b);
    final int maxValue = rawMax <= 0 ? 1 : rawMax;
    final bool scroll = rows.length > 8;
    final double fixedGroupWidth = scroll ? 56.0 : 0;
    final int? selectedIndex = _selectedIndex;
    final ReportBreakdownRow? selected = selectedIndex == null
        ? null
        : rows[selectedIndex];
    final double tipWidth =
        MediaQuery.sizeOf(context).width < EggBreakpoints.compact
        ? 200.0
        : 250.0;
    const double tipHeight = 196;
    const double axisWidth = 44;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Wrap(
          alignment: WrapAlignment.center,
          spacing: 10,
          runSpacing: 8,
          children: const <Widget>[
            _TrendLegendChip(
              color: _ReportsBreakdownChart._goodColor,
              label: 'Good Eggs',
            ),
            _TrendLegendChip(
              color: _ReportsBreakdownChart._dirtyColor,
              label: 'Dirty Eggs',
            ),
            _TrendLegendChip(
              color: _ReportsBreakdownChart._crackedColor,
              label: 'Cracked Eggs',
            ),
          ],
        ),
        const SizedBox(height: 16),
        SizedBox(
          height: 300,
          child: LayoutBuilder(
            builder: (BuildContext context, BoxConstraints constraints) {
              final Widget dayGroups = Row(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: List<Widget>.generate(rows.length, (int index) {
                  final Widget group = _BreakdownDayGroup(
                    row: rows[index],
                    maxValue: maxValue,
                    selected: selectedIndex == index,
                    onTap: () {
                      setState(() {
                        _selectedIndex = _selectedIndex == index ? null : index;
                      });
                    },
                  );
                  if (scroll) {
                    return SizedBox(width: fixedGroupWidth, child: group);
                  }
                  return Expanded(child: group);
                }),
              );

              Widget? floatingTip;
              if (selected != null && selectedIndex != null) {
                final double plotWidth = (constraints.maxWidth - axisWidth)
                    .clamp(1.0, double.infinity);
                final double groupWidth = scroll
                    ? fixedGroupWidth
                    : plotWidth / rows.length;
                double tipLeft =
                    axisWidth + selectedIndex * groupWidth + groupWidth + 8;
                if (tipLeft + tipWidth > constraints.maxWidth - 2) {
                  tipLeft =
                      axisWidth + selectedIndex * groupWidth - tipWidth - 8;
                }
                if (tipLeft < axisWidth) {
                  tipLeft = axisWidth;
                }
                double tipTop = 12;
                if (tipTop + tipHeight > constraints.maxHeight - 30) {
                  tipTop = (constraints.maxHeight - tipHeight - 30)
                      .clamp(2.0, constraints.maxHeight)
                      .toDouble();
                }
                floatingTip = Positioned(
                  left: tipLeft,
                  top: tipTop,
                  child: IgnorePointer(
                    child: Container(
                      width: tipWidth,
                      padding: const EdgeInsets.fromLTRB(12, 8, 12, 8),
                      decoration: BoxDecoration(
                        color: const Color(0xF21A1410),
                        borderRadius: BorderRadius.circular(12),
                        border: Border.all(color: const Color(0x66EFB73E)),
                      ),
                      child: _DayHarvestCallout(
                        day: selected.title,
                        total: selected.total,
                        good: selected.good,
                        dirty: selected.dirty,
                        cracked: selected.cracked,
                      ),
                    ),
                  ),
                );
              }

              return Stack(
                clipBehavior: Clip.none,
                children: <Widget>[
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: <Widget>[
                      _BreakdownYAxis(maxValue: maxValue),
                      const SizedBox(width: 8),
                      Expanded(
                        child: scroll
                            ? SingleChildScrollView(
                                scrollDirection: Axis.horizontal,
                                child: SizedBox(
                                  width: fixedGroupWidth * rows.length,
                                  child: dayGroups,
                                ),
                              )
                            : dayGroups,
                      ),
                    ],
                  ),
                  if (floatingTip != null) floatingTip,
                ],
              );
            },
          ),
        ),
      ],
    );
  }
}

class _BreakdownYAxis extends StatelessWidget {
  const _BreakdownYAxis({required this.maxValue});

  final int maxValue;

  @override
  Widget build(BuildContext context) {
    final List<int> ticks = <int>[maxValue, (maxValue * 0.5).round(), 0];
    return SizedBox(
      width: 36,
      child: Column(
        children: <Widget>[
          Expanded(
            child: Column(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              crossAxisAlignment: CrossAxisAlignment.end,
              children: ticks
                  .map(
                    (int tick) => Text(
                      '$tick',
                      style: const TextStyle(
                        color: _DashboardPalette.mutedForeground,
                        fontSize: 10,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  )
                  .toList(),
            ),
          ),
          const SizedBox(height: 28),
        ],
      ),
    );
  }
}

class _BreakdownDayGroup extends StatelessWidget {
  const _BreakdownDayGroup({
    required this.row,
    required this.maxValue,
    required this.selected,
    required this.onTap,
  });

  final ReportBreakdownRow row;
  final int maxValue;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 3),
      child: Material(
        color: Colors.transparent,
        child: InkWell(
          onTap: onTap,
          borderRadius: BorderRadius.circular(10),
          child: Column(
            children: <Widget>[
              Expanded(
                child: DecoratedBox(
                  decoration: BoxDecoration(
                    color: selected
                        ? _DashboardPalette.primary.withValues(alpha: 0.08)
                        : null,
                    border: const Border(
                      bottom: BorderSide(color: _DashboardPalette.border),
                    ),
                  ),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.end,
                    children: <Widget>[
                      _VerticalBreakdownBar(
                        value: row.good,
                        maxValue: maxValue,
                        color: _ReportsBreakdownChart._goodColor,
                        tooltip: 'Good Eggs: ${row.good}',
                      ),
                      _VerticalBreakdownBar(
                        value: row.dirty,
                        maxValue: maxValue,
                        color: _ReportsBreakdownChart._dirtyColor,
                        tooltip: 'Dirty Eggs: ${row.dirty}',
                      ),
                      _VerticalBreakdownBar(
                        value: row.cracked,
                        maxValue: maxValue,
                        color: _ReportsBreakdownChart._crackedColor,
                        tooltip: 'Cracked Eggs: ${row.cracked}',
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 8),
              SizedBox(
                height: 20,
                child: Text(
                  row.label,
                  textAlign: TextAlign.center,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    color: selected
                        ? _DashboardPalette.primary
                        : _DashboardPalette.mutedForeground,
                    fontSize: 11,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _VerticalBreakdownBar extends StatelessWidget {
  const _VerticalBreakdownBar({
    required this.value,
    required this.maxValue,
    required this.color,
    required this.tooltip,
  });

  final int value;
  final int maxValue;
  final Color color;
  final String tooltip;

  @override
  Widget build(BuildContext context) {
    final double factor = maxValue <= 0
        ? 0
        : (value / maxValue).clamp(0.0, 1.0).toDouble();
    return Expanded(
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 1.5),
        child: Tooltip(
          message: tooltip,
          child: Align(
            alignment: Alignment.bottomCenter,
            child: FractionallySizedBox(
              heightFactor: value <= 0 ? 0.012 : factor.clamp(0.04, 1.0),
              widthFactor: 1,
              child: DecoratedBox(
                decoration: BoxDecoration(
                  color: value <= 0
                      ? _DashboardPalette.border.withValues(alpha: 0.55)
                      : color,
                  borderRadius: const BorderRadius.vertical(
                    top: Radius.circular(5),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class EggSalesScreen extends StatefulWidget {
  const EggSalesScreen({super.key, required this.appState});

  final AppState appState;

  @override
  State<EggSalesScreen> createState() => _EggSalesScreenState();
}

enum _SalesUnitFilter { piece, tray }

class _EggSalesScreenState extends State<EggSalesScreen> {
  static const List<String> _sizes = AppState.sellableEggSizes;

  bool _perTray = false; // piece-first so partial stock is sellable
  String _size = 'Medium';
  int _quantity = 1;
  String? _error;
  final TextEditingController _quantityController = TextEditingController(
    text: '1',
  );
  final TextEditingController _priceController = TextEditingController();
  final TextEditingController _buyerController = TextEditingController();
  final FocusNode _quantityFocus = FocusNode();

  @override
  void initState() {
    super.initState();
    widget.appState.addListener(_onAppState);
    widget.appState.reconcileLinkedEggStock();
    _pickBestSizeAndMode();
  }

  void _setQuantity(int value) {
    final int next = value < 1 ? 1 : value;
    _quantity = next;
    final String text = '$next';
    if (_quantityController.text != text) {
      _quantityController.value = TextEditingValue(
        text: text,
        selection: TextSelection.collapsed(offset: text.length),
      );
    }
  }

  void _onQuantityTextChanged(String raw) {
    final String digits = raw.replaceAll(RegExp(r'[^0-9]'), '');
    if (digits != raw) {
      _quantityController.value = TextEditingValue(
        text: digits,
        selection: TextSelection.collapsed(offset: digits.length),
      );
    }
    if (digits.isEmpty) {
      setState(() {
        _quantity = 0;
        _error = null;
      });
      return;
    }
    final int? parsed = int.tryParse(digits);
    if (parsed == null) {
      return;
    }
    setState(() {
      _quantity = parsed;
      _error = null;
    });
  }

  void _pickBestSizeAndMode() {
    String best = _sizes.first;
    int bestEggs = -1;
    for (final String size in _sizes) {
      final int eggs = widget.appState.eggsAvailableForSize(size);
      if (eggs > bestEggs) {
        bestEggs = eggs;
        best = size;
      }
    }
    _size = best;
    // Only force tray mode when at least one full tray exists for that size.
    _perTray = widget.appState.traysAvailableForSize(_size) > 0;
    if (_quantity < 1) {
      _setQuantity(1);
    }
  }

  void _selectSize(String size) {
    setState(() {
      _size = size;
      final int trays = widget.appState.traysAvailableForSize(size);
      final int eggs = widget.appState.eggsAvailableForSize(size);
      // Auto piece mode when eggs exist but tray is not full yet.
      if (trays <= 0 && eggs > 0) {
        _perTray = false;
      }
      _error = null;
    });
  }

  @override
  void dispose() {
    widget.appState.removeListener(_onAppState);
    _quantityController.dispose();
    _quantityFocus.dispose();
    _priceController.dispose();
    _buyerController.dispose();
    super.dispose();
  }

  void _onAppState() {
    if (mounted) {
      setState(() {});
    }
  }

  double? get _unitPrice {
    final String raw = _priceController.text.trim().replaceAll(',', '');
    if (raw.isEmpty) {
      return null;
    }
    return double.tryParse(raw);
  }

  double get _lineTotal {
    final double? price = _unitPrice;
    if (price == null || price < 0) {
      return 0;
    }
    return price * _quantity;
  }

  int get _eggCount => _perTray ? _quantity * AppState.eggsPerTray : _quantity;

  int get _sizeEggsLeft => widget.appState.eggsAvailableForSize(_size);

  int get _sizeTraysLeft => widget.appState.traysAvailableForSize(_size);

  Future<void> _recordSale() async {
    widget.appState.reconcileLinkedEggStock();
    final double? price = _unitPrice;
    if (_quantity < 1) {
      setState(
        () => _error = 'Enter how many ${_perTray ? 'trays' : 'pieces'}.',
      );
      return;
    }
    if (price == null || price <= 0) {
      setState(() => _error = 'Enter the price.');
      return;
    }
    if (_sizeEggsLeft <= 0) {
      setState(() {
        _error =
            'No $_size stock yet. Wait for SmartSort to weigh Good eggs into $_size, '
            'or ask Admin to confirm grading.';
      });
      return;
    }
    if (_perTray && _quantity > _sizeTraysLeft) {
      setState(() {
        _error =
            'Only $_sizeTraysLeft full $_size tray(s) ready (need 30 eggs each). '
            'Or sell by piece — $_sizeEggsLeft egg(s) left.';
      });
      return;
    }
    if (_eggCount > _sizeEggsLeft) {
      setState(() {
        _error = 'Only $_sizeEggsLeft $_size egg(s) left to sell.';
      });
      return;
    }
    final DemoUser? user = widget.appState.currentUser;
    final bool saved = await widget.appState.addEggSale(
      EggSale(
        id: 'sale-${DateTime.now().microsecondsSinceEpoch}',
        createdAt: DateTime.now().toUtc().toIso8601String(),
        soldBy: _perTray ? 'tray' : 'piece',
        size: _size,
        quantity: _quantity,
        unitPrice: price,
        buyer: _buyerController.text.trim(),
        payment: '',
        sellerName: user?.name ?? '',
        sellerEmail: user?.email ?? '',
      ),
    );
    if (!mounted) {
      return;
    }
    if (!saved) {
      setState(
        () => _error = 'Could not record sale — stock may have changed.',
      );
      return;
    }
    _priceController.clear();
    _buyerController.clear();
    setState(() {
      _setQuantity(1);
      _error = null;
    });
  }

  @override
  Widget build(BuildContext context) {
    final DateTime today = _dashboardDay(DateTime.now());
    final List<EggSale> todaySales = widget.appState.eggSales.where((
      EggSale sale,
    ) {
      final DateTime? parsed = DateTime.tryParse(sale.createdAt);
      return parsed != null && _dashboardDay(parsed) == today;
    }).toList();
    final int eggsSold = todaySales.fold<int>(
      0,
      (int sum, EggSale sale) => sum + sale.eggCount,
    );
    final int traysSold = todaySales.fold<int>(
      0,
      (int sum, EggSale sale) => sum + (sale.perTray ? sale.quantity : 0),
    );
    final double revenue = todaySales.fold<double>(
      0,
      (double sum, EggSale sale) => sum + sale.total,
    );

    return EggScaffold(
      appState: widget.appState,
      title: 'Sales desk',
      selectedRoute: AppPaths.sales,
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          const Text(
            'EGG SALES',
            style: TextStyle(
              color: _DashboardPalette.foreground,
              fontWeight: FontWeight.w800,
              fontSize: 22,
              letterSpacing: 0.8,
            ),
          ),
          const SizedBox(height: 18),
          _GlassSection(
            title: 'Stocks available',
            titleIcon: Icons.inventory_2_outlined,
            child: LayoutBuilder(
              builder: (BuildContext context, BoxConstraints constraints) {
                final int columns =
                    constraints.maxWidth >= EggBreakpoints.medium
                    ? 4
                    : constraints.maxWidth >= EggBreakpoints.compact
                    ? 2
                    : 1;
                final double width =
                    (constraints.maxWidth - 12 * (columns - 1)) / columns;
                return Wrap(
                  spacing: 12,
                  runSpacing: 12,
                  children: <Widget>[
                    for (final String size in _sizes)
                      SizedBox(
                        width: width,
                        child: _SellerSizeStockTile(
                          size: size,
                          eggs: widget.appState.eggsAvailableForSize(size),
                          trays: widget.appState.traysAvailableForSize(size),
                          selected: _size == size,
                          onTap: () => _selectSize(size),
                        ),
                      ),
                  ],
                );
              },
            ),
          ),
          const SizedBox(height: 16),
          LayoutBuilder(
            builder: (BuildContext context, BoxConstraints constraints) {
              final int columns = constraints.maxWidth >= EggBreakpoints.medium
                  ? 3
                  : constraints.maxWidth >= EggBreakpoints.compact
                  ? 2
                  : 1;
              final double width =
                  (constraints.maxWidth - 12 * (columns - 1)) / columns;
              final List<Widget> cards = <Widget>[
                _SalesMetric(
                  icon: Icons.egg_alt_outlined,
                  label: 'Eggs sold today',
                  value: '$eggsSold',
                ),
                _SalesMetric(
                  icon: Icons.inventory_2_outlined,
                  label: 'Trays sold today',
                  value: '$traysSold',
                ),
                _SalesMetric(
                  icon: Icons.payments_outlined,
                  label: 'Revenue today',
                  value: _peso(revenue),
                  accent: _DashboardPalette.success,
                ),
              ];
              return Wrap(
                spacing: 12,
                runSpacing: 12,
                children: cards
                    .map((Widget card) => SizedBox(width: width, child: card))
                    .toList(),
              );
            },
          ),
          const SizedBox(height: 16),
          _GlassSection(
            title: 'Record sale',
            titleIcon: Icons.point_of_sale_outlined,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                Text(
                  _sizeEggsLeft <= 0
                      ? 'No $_size eggs in stock yet — wait for SmartSort to weigh good eggs, or ask admin to grade.'
                      : _perTray
                      ? 'Selling $_size by tray · $_sizeTraysLeft tray(s) ready '
                            '(${_sizeEggsLeft} eggs total).'
                      : 'Selling $_size by piece · $_sizeEggsLeft egg(s) left'
                            '${_sizeTraysLeft > 0 ? ' · $_sizeTraysLeft tray(s) also ready' : ' · tray unlocks at 30 eggs'}.',
                  style: TextStyle(
                    color: _sizeEggsLeft <= 0
                        ? _DashboardPalette.warning
                        : _DashboardPalette.mutedForeground,
                    height: 1.35,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const SizedBox(height: 14),
                LayoutBuilder(
                  builder: (BuildContext context, BoxConstraints constraints) {
                    final bool stacked =
                        constraints.maxWidth < EggBreakpoints.compact;
                    final Widget tray = _SaleModeCard(
                      icon: Icons.inventory_2_outlined,
                      title: 'Per Tray',
                      subtitle: _sizeTraysLeft > 0
                          ? '$_sizeTraysLeft ready (30 eggs)'
                          : 'Need 30 eggs',
                      selected: _perTray,
                      onTap: () => setState(() {
                        _perTray = true;
                        _error = null;
                      }),
                    );
                    final Widget piece = _SaleModeCard(
                      icon: Icons.egg_alt_outlined,
                      title: 'Per Piece',
                      subtitle: _sizeEggsLeft > 0
                          ? '$_sizeEggsLeft eggs ready'
                          : 'No eggs',
                      selected: !_perTray,
                      onTap: () => setState(() {
                        _perTray = false;
                        _error = null;
                      }),
                    );
                    if (stacked) {
                      return Column(
                        children: <Widget>[
                          tray,
                          const SizedBox(height: 10),
                          piece,
                        ],
                      );
                    }
                    return Row(
                      children: <Widget>[
                        Expanded(child: tray),
                        const SizedBox(width: 12),
                        Expanded(child: piece),
                      ],
                    );
                  },
                ),
                const SizedBox(height: 16),
                LayoutBuilder(
                  builder: (BuildContext context, BoxConstraints constraints) {
                    final bool stacked =
                        constraints.maxWidth < EggBreakpoints.compact;
                    final Widget amount = _SalesField(
                      label: _perTray ? 'Trays' : 'Pieces',
                      child: Row(
                        children: <Widget>[
                          _QtyButton(
                            icon: Icons.remove,
                            onTap: _quantity > 1
                                ? () => setState(
                                    () => _setQuantity(_quantity - 1),
                                  )
                                : null,
                          ),
                          Expanded(
                            child: TextField(
                              controller: _quantityController,
                              focusNode: _quantityFocus,
                              textAlign: TextAlign.center,
                              keyboardType: TextInputType.number,
                              style: const TextStyle(
                                color: _DashboardPalette.foreground,
                                fontSize: 22,
                                fontWeight: FontWeight.w800,
                              ),
                              cursorColor: _DashboardPalette.primary,
                              onChanged: _onQuantityTextChanged,
                              onTap: () {
                                _quantityController.selection = TextSelection(
                                  baseOffset: 0,
                                  extentOffset: _quantityController.text.length,
                                );
                              },
                              onEditingComplete: () {
                                if (_quantity < 1) {
                                  setState(() => _setQuantity(1));
                                }
                                _quantityFocus.unfocus();
                              },
                              decoration: const InputDecoration(
                                isDense: true,
                                border: InputBorder.none,
                                hintText: '0',
                                hintStyle: TextStyle(
                                  color: _DashboardPalette.mutedForeground,
                                  fontSize: 22,
                                  fontWeight: FontWeight.w800,
                                ),
                              ),
                            ),
                          ),
                          _QtyButton(
                            icon: Icons.add,
                            onTap: () =>
                                setState(() => _setQuantity(_quantity + 1)),
                          ),
                        ],
                      ),
                    );
                    final Widget price = _SalesField(
                      label: _perTray
                          ? 'Price per tray (₱)'
                          : 'Price per piece (₱)',
                      child: TextField(
                        controller: _priceController,
                        keyboardType: const TextInputType.numberWithOptions(
                          decimal: true,
                        ),
                        style: const TextStyle(
                          color: _DashboardPalette.foreground,
                        ),
                        cursorColor: _DashboardPalette.primary,
                        onChanged: (_) => setState(() {}),
                        decoration: _salesInput(
                          _perTray ? 'e.g. 240' : 'e.g. 8',
                        ),
                      ),
                    );
                    if (stacked) {
                      return Column(
                        children: <Widget>[
                          amount,
                          const SizedBox(height: 12),
                          price,
                        ],
                      );
                    }
                    return Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Expanded(child: amount),
                        const SizedBox(width: 16),
                        Expanded(child: price),
                      ],
                    );
                  },
                ),
                const SizedBox(height: 16),
                _SalesField(
                  label: 'Buyer (optional)',
                  child: TextField(
                    controller: _buyerController,
                    style: const TextStyle(color: _DashboardPalette.foreground),
                    cursorColor: _DashboardPalette.primary,
                    decoration: _salesInput("e.g. Aling Nena's Store"),
                  ),
                ),
                if (_error != null) ...<Widget>[
                  const SizedBox(height: 12),
                  Text(
                    _error!,
                    style: const TextStyle(color: Color(0xFFDC2626)),
                  ),
                ],
                const SizedBox(height: 16),
                Container(
                  padding: const EdgeInsets.all(14),
                  decoration: BoxDecoration(
                    color: Colors.transparent,
                    borderRadius: BorderRadius.circular(14),
                    border: Border.all(color: _DashboardPalette.glassBorder),
                  ),
                  child: LayoutBuilder(
                    builder: (BuildContext context, BoxConstraints constraints) {
                      final Widget summary = Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: <Widget>[
                          Text(
                            _perTray
                                ? '$_quantity ${_quantity == 1 ? 'tray' : 'trays'} = $_eggCount eggs · $_size'
                                : '$_quantity ${_quantity == 1 ? 'piece' : 'pieces'} · $_size',
                            style: const TextStyle(
                              color: _DashboardPalette.foreground,
                            ),
                          ),
                          const SizedBox(height: 4),
                          Text(
                            _peso(_lineTotal),
                            style: const TextStyle(
                              color: _DashboardPalette.primary,
                              fontWeight: FontWeight.w800,
                              fontSize: 20,
                            ),
                          ),
                        ],
                      );
                      final Widget button = FilledButton.icon(
                        onPressed: _recordSale,
                        icon: const Icon(Icons.receipt_long_outlined),
                        label: const Text('Record sale'),
                        style: FilledButton.styleFrom(
                          backgroundColor: _DashboardPalette.primary,
                          foregroundColor: const Color(0xFF2A2118),
                          padding: const EdgeInsets.symmetric(
                            horizontal: 18,
                            vertical: 16,
                          ),
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(12),
                          ),
                        ),
                      );
                      if (constraints.maxWidth < 560) {
                        return Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: <Widget>[
                            summary,
                            const SizedBox(height: 12),
                            button,
                          ],
                        );
                      }
                      return Row(
                        children: <Widget>[
                          Expanded(child: summary),
                          const SizedBox(width: 12),
                          button,
                        ],
                      );
                    },
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 16),
          _GlassSection(
            title: 'Sales history',
            titleIcon: Icons.history_rounded,
            child: widget.appState.eggSales.isEmpty
                ? const Text(
                    'No sales recorded yet. Your first sale will show up here.',
                    style: TextStyle(color: _DashboardPalette.mutedForeground),
                  )
                : Column(
                    children: <Widget>[
                      for (final EggSale sale in widget.appState.eggSales)
                        _SaleHistoryRow(sale: sale),
                    ],
                  ),
          ),
        ],
      ),
    );
  }
}

String _peso(double value) => '₱${value.toStringAsFixed(2)}';

InputDecoration _salesInput(String hint) {
  return InputDecoration(
    hintText: hint,
    hintStyle: const TextStyle(color: Color(0xFFB7AA9A)),
    filled: true,
    fillColor: const Color(0xFF3A322B),
    contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
    border: OutlineInputBorder(
      borderRadius: BorderRadius.circular(12),
      borderSide: const BorderSide(color: Color(0xFF4A4038)),
    ),
    enabledBorder: OutlineInputBorder(
      borderRadius: BorderRadius.circular(12),
      borderSide: const BorderSide(color: Color(0xFF4A4038)),
    ),
    focusedBorder: OutlineInputBorder(
      borderRadius: BorderRadius.circular(12),
      borderSide: const BorderSide(color: Color(0xFFEFB73E)),
    ),
  );
}

class _SalesMetric extends StatelessWidget {
  const _SalesMetric({
    required this.icon,
    required this.label,
    required this.value,
    this.accent = _DashboardPalette.primary,
  });

  final IconData icon;
  final String label;
  final String value;
  final Color accent;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: _DashboardPalette.glassBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Icon(icon, color: accent, size: 20),
          const SizedBox(height: 8),
          Text(
            label,
            style: const TextStyle(
              color: _DashboardPalette.mutedForeground,
              fontSize: 12,
            ),
          ),
          const SizedBox(height: 4),
          Text(
            value,
            style: const TextStyle(
              color: _DashboardPalette.foreground,
              fontWeight: FontWeight.w800,
              fontSize: 22,
            ),
          ),
        ],
      ),
    );
  }
}

class _SalesFilterChip extends StatelessWidget {
  const _SalesFilterChip({
    required this.label,
    required this.selected,
    required this.onTap,
  });

  final String label;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(999),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 180),
        curve: Curves.easeOut,
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
        decoration: BoxDecoration(
          color: selected
              ? _DashboardPalette.primary.withValues(alpha: 0.14)
              : Colors.transparent,
          borderRadius: BorderRadius.circular(999),
          border: Border.all(
            color: selected
                ? _DashboardPalette.primary
                : _DashboardPalette.glassBorder,
          ),
        ),
        child: AnimatedDefaultTextStyle(
          duration: const Duration(milliseconds: 180),
          curve: Curves.easeOut,
          style: TextStyle(
            color: selected
                ? _DashboardPalette.primary
                : _DashboardPalette.foreground,
            fontWeight: FontWeight.w700,
            fontSize: 13,
          ),
          child: Text(label),
        ),
      ),
    );
  }
}

class _SalesSizeSoldTile extends StatelessWidget {
  const _SalesSizeSoldTile({
    required this.size,
    required this.eggs,
    required this.trays,
    required this.selected,
    required this.onTap,
  });

  final String size;
  final int eggs;
  final int trays;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final Color accent = _gradingSizeColor(size);
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(14),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 160),
        padding: const EdgeInsets.fromLTRB(14, 14, 14, 12),
        decoration: BoxDecoration(
          color: selected ? accent.withValues(alpha: 0.12) : Colors.transparent,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(
            color: selected ? accent : accent.withValues(alpha: 0.35),
            width: selected ? 1.4 : 1,
          ),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Text(
              size,
              style: TextStyle(
                color: accent,
                fontWeight: FontWeight.w800,
                fontSize: 13,
              ),
            ),
            const SizedBox(height: 10),
            Text(
              '$eggs',
              style: const TextStyle(
                color: _DashboardPalette.foreground,
                fontWeight: FontWeight.w800,
                fontSize: 26,
                height: 1,
              ),
            ),
            const SizedBox(height: 4),
            const Text(
              'eggs sold',
              style: TextStyle(
                color: _DashboardPalette.mutedForeground,
                fontSize: 12,
                fontWeight: FontWeight.w600,
              ),
            ),
            if (trays > 0) ...<Widget>[
              const SizedBox(height: 6),
              Text(
                trays == 1 ? '1 tray sale' : '$trays tray sales',
                style: TextStyle(
                  color: accent.withValues(alpha: 0.9),
                  fontSize: 11,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _SellerSizeStockTile extends StatelessWidget {
  const _SellerSizeStockTile({
    required this.size,
    required this.eggs,
    required this.trays,
    required this.selected,
    required this.onTap,
  });

  final String size;
  final int eggs;
  final int trays;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final Color accent = _gradingSizeColor(size);
    final bool hasStock = eggs > 0;
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(14),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 160),
        padding: const EdgeInsets.all(14),
        decoration: BoxDecoration(
          color: selected
              ? accent.withValues(alpha: 0.12)
              : const Color(0xFF1C1612),
          borderRadius: BorderRadius.circular(14),
          border: Border.all(
            color: selected
                ? accent
                : hasStock
                ? accent.withValues(alpha: 0.35)
                : const Color(0xFF3A322B),
            width: selected ? 1.4 : 1,
          ),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Text(
              size,
              style: TextStyle(
                color: selected ? accent : _DashboardPalette.foreground,
                fontWeight: FontWeight.w800,
              ),
            ),
            const SizedBox(height: 10),
            Text(
              '$eggs',
              style: TextStyle(
                color: hasStock
                    ? _DashboardPalette.foreground
                    : _DashboardPalette.mutedForeground,
                fontWeight: FontWeight.w800,
                fontSize: 26,
              ),
            ),
            Text(
              hasStock ? 'eggs in stock' : 'no eggs yet',
              style: TextStyle(
                color: hasStock ? accent : _DashboardPalette.mutedForeground,
                fontSize: 12,
                fontWeight: FontWeight.w600,
              ),
            ),
            const SizedBox(height: 6),
            Text(
              trays > 0
                  ? '$trays full tray${trays == 1 ? '' : 's'} ready'
                  : eggs > 0
                  ? '${30 - (eggs % 30 == 0 ? 30 : eggs % 30)} more to next tray'
                  : 'tray needs 30 eggs',
              style: const TextStyle(
                color: _DashboardPalette.mutedForeground,
                fontSize: 12,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _SaleModeCard extends StatelessWidget {
  const _SaleModeCard({
    required this.icon,
    required this.title,
    required this.subtitle,
    required this.selected,
    required this.onTap,
  });

  final IconData icon;
  final String title;
  final String subtitle;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(14),
      child: Container(
        padding: const EdgeInsets.all(14),
        decoration: BoxDecoration(
          color: Colors.transparent,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(
            color: selected
                ? _DashboardPalette.primary
                : _DashboardPalette.glassBorder,
            width: selected ? 1.4 : 1,
          ),
        ),
        child: Row(
          children: <Widget>[
            Icon(
              icon,
              color: selected
                  ? _DashboardPalette.primary
                  : _DashboardPalette.mutedForeground,
            ),
            const SizedBox(width: 10),
            Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  title,
                  style: TextStyle(
                    color: selected
                        ? _DashboardPalette.primary
                        : _DashboardPalette.foreground,
                    fontWeight: FontWeight.w800,
                  ),
                ),
                Text(
                  subtitle,
                  style: const TextStyle(
                    color: _DashboardPalette.mutedForeground,
                    fontSize: 12,
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

class _QtyButton extends StatelessWidget {
  const _QtyButton({required this.icon, required this.onTap});

  final IconData icon;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return IconButton(
      onPressed: onTap,
      icon: Icon(icon),
      color: _DashboardPalette.primary,
      style: IconButton.styleFrom(
        backgroundColor: const Color(0xFF3A322B),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      ),
    );
  }
}

class _SalesField extends StatelessWidget {
  const _SalesField({required this.label, required this.child});

  final String label;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(
          label,
          style: const TextStyle(
            color: _DashboardPalette.mutedForeground,
            fontWeight: FontWeight.w700,
          ),
        ),
        const SizedBox(height: 8),
        child,
      ],
    );
  }
}

class _SaleHistoryRow extends StatelessWidget {
  const _SaleHistoryRow({required this.sale});

  final EggSale sale;

  @override
  Widget build(BuildContext context) {
    final DateTime? parsed = DateTime.tryParse(sale.createdAt)?.toLocal();
    final String when = parsed == null
        ? ''
        : '${_shortMonthDay(parsed)}  ${parsed.hour.toString().padLeft(2, '0')}:${parsed.minute.toString().padLeft(2, '0')}';
    final String amount = sale.perTray
        ? '${sale.quantity} tray · ${sale.eggCount} eggs'
        : '${sale.quantity} piece · ${sale.eggCount} eggs';
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: _DashboardPalette.glassBorder),
      ),
      child: Row(
        children: <Widget>[
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  '${sale.size} · ${sale.perTray ? 'Per tray' : 'Per piece'}',
                  style: const TextStyle(
                    color: _DashboardPalette.foreground,
                    fontWeight: FontWeight.w800,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  [
                    amount,
                    if (sale.payment.trim().isNotEmpty) sale.payment.trim(),
                    if (sale.buyer.isNotEmpty) sale.buyer,
                  ].join(' · '),
                  style: const TextStyle(
                    color: _DashboardPalette.mutedForeground,
                    fontSize: 12,
                  ),
                ),
                if (when.isNotEmpty)
                  Text(
                    when,
                    style: const TextStyle(
                      color: _DashboardPalette.mutedForeground,
                      fontSize: 12,
                    ),
                  ),
              ],
            ),
          ),
          Text(
            _peso(sale.total),
            style: const TextStyle(
              color: _DashboardPalette.primary,
              fontWeight: FontWeight.w800,
            ),
          ),
        ],
      ),
    );
  }
}

class AccountScreen extends StatefulWidget {
  const AccountScreen({super.key, required this.appState});

  final AppState appState;

  @override
  State<AccountScreen> createState() => _AccountScreenState();
}

class _AccountScreenState extends State<AccountScreen> {
  final GlobalKey<FormState> _formKey = GlobalKey<FormState>();
  final TextEditingController _nameController = TextEditingController();
  final TextEditingController _emailController = TextEditingController();
  final TextEditingController _phoneController = TextEditingController();
  final TextEditingController _passwordController = TextEditingController();
  final TextEditingController _confirmController = TextEditingController();
  final TextEditingController _searchController = TextEditingController();

  bool _obscurePassword = true;
  bool _saving = false;
  bool _loading = true;
  bool _salesAccount = false;
  bool _smsRegistration = false;
  String _roleFilter = 'all';
  String? _error;
  String? _success;
  String? _listError;
  String? _busyEmail;
  List<DemoUser> _accounts = <DemoUser>[];
  StateSetter? _inviteDialogSetState;

  @override
  void initState() {
    super.initState();
    unawaited(_loadAccounts());
  }

  @override
  void dispose() {
    _nameController.dispose();
    _emailController.dispose();
    _phoneController.dispose();
    _passwordController.dispose();
    _confirmController.dispose();
    _searchController.dispose();
    super.dispose();
  }

  Future<void> _loadAccounts() async {
    setState(() {
      _loading = true;
      _listError = null;
    });
    try {
      final List<DemoUser> users = await widget.appState.listFarmAccounts();
      if (!mounted) {
        return;
      }
      setState(() {
        _accounts = users;
        _loading = false;
      });
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      setState(() {
        _listError = error.message;
        _loading = false;
      });
    } catch (_) {
      if (!mounted) {
        return;
      }
      setState(() {
        _listError =
            'Couldn’t load staff accounts. Check your connection and try again.';
        _loading = false;
      });
    }
  }

  String? _validatePassword(String? value) {
    final String password = value ?? '';
    if (password.length < 8) {
      return 'Minimum 8 characters';
    }
    if (!RegExp(r'[A-Za-z]').hasMatch(password)) {
      return 'Include a letter';
    }
    if (!RegExp(r'\d').hasMatch(password)) {
      return 'Include a number';
    }
    return null;
  }

  void _inviteSetState(VoidCallback fn) {
    setState(fn);
    _inviteDialogSetState?.call(() {});
  }

  Future<void> _createAccount({bool closeDialogOnSuccess = false}) async {
    final FormState? form = _formKey.currentState;
    if (form == null || !form.validate()) {
      return;
    }
    _inviteSetState(() {
      _saving = true;
      _error = null;
      _success = null;
    });
    try {
      final String otpChannel = _smsRegistration ? 'sms' : 'gmail';
      final ({
        String message,
        String? verificationCode,
        bool emailSent,
        bool smsSent,
      })
      created = _salesAccount
          ? await widget.appState.createSalesAccount(
              name: _nameController.text.trim(),
              email: _emailController.text.trim(),
              password: _passwordController.text,
              phone: _phoneController.text.trim(),
              otpChannel: otpChannel,
            )
          : await widget.appState.createWorkerAccount(
              name: _nameController.text.trim(),
              email: _emailController.text.trim(),
              password: _passwordController.text,
              phone: _phoneController.text.trim(),
              otpChannel: otpChannel,
            );
      if (!mounted) {
        return;
      }
      _nameController.clear();
      _emailController.clear();
      _phoneController.clear();
      _passwordController.clear();
      _confirmController.clear();
      final String delivered = created.smsSent
          ? ' Verification code sent by SMS.'
          : (created.emailSent
                ? ' Verification code sent to their Gmail.'
                : '');
      final String message = '${created.message}$delivered';
      _inviteSetState(() => _success = message);
      await _loadAccounts();
      if (closeDialogOnSuccess && mounted) {
        Navigator.of(context).pop();
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text(message)));
      }
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      _inviteSetState(() => _error = error.message);
    } catch (_) {
      if (!mounted) {
        return;
      }
      _inviteSetState(
        () => _error = 'Couldn’t create that account. Please try again.',
      );
    } finally {
      if (mounted) {
        _inviteSetState(() => _saving = false);
      }
    }
  }

  Future<void> _openInviteStaffDialog() async {
    _error = null;
    _success = null;
    await showDialog<void>(
      context: context,
      barrierDismissible: !_saving,
      builder: (BuildContext dialogContext) {
        return StatefulBuilder(
          builder: (BuildContext context, StateSetter setDialogState) {
            _inviteDialogSetState = setDialogState;
            return Dialog(
              backgroundColor: Colors.transparent,
              insetPadding: const EdgeInsets.symmetric(
                horizontal: 20,
                vertical: 24,
              ),
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 640),
                child: Material(
                  color: const Color(0xFF1E1814),
                  borderRadius: BorderRadius.circular(18),
                  child: SingleChildScrollView(
                    padding: const EdgeInsets.fromLTRB(20, 18, 20, 20),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      mainAxisSize: MainAxisSize.min,
                      children: <Widget>[
                        Row(
                          children: <Widget>[
                            const Icon(
                              Icons.person_add_alt_1_outlined,
                              color: _DashboardPalette.primary,
                              size: 22,
                            ),
                            const SizedBox(width: 10),
                            const Expanded(
                              child: Text(
                                'Invite staff',
                                style: TextStyle(
                                  color: _DashboardPalette.foreground,
                                  fontWeight: FontWeight.w800,
                                  fontSize: 18,
                                ),
                              ),
                            ),
                            IconButton(
                              tooltip: 'Close',
                              onPressed: _saving
                                  ? null
                                  : () => Navigator.of(dialogContext).pop(),
                              icon: const Icon(
                                Icons.close_rounded,
                                color: _DashboardPalette.mutedForeground,
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 8),
                        Form(
                          key: _formKey,
                          child: _buildInviteStaffForm(
                            onSubmit: () => unawaited(
                              _createAccount(closeDialogOnSuccess: true),
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            );
          },
        );
      },
    );
    _inviteDialogSetState = null;
  }

  Widget _buildInviteStaffForm({required VoidCallback onSubmit}) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Text(
          _smsRegistration
              ? 'Creates a Gmail login with SMS verification. Codes are sent to the mobile number. Workers use production; sellers use sales only. SMS only works after PhilSMS Sender ID is Approved (Settings → SMS OTP setup).'
              : 'Creates a Gmail login with Gmail verification. Codes are emailed to that Gmail. Workers use production; sellers use sales only.',
          style: const TextStyle(
            color: _DashboardPalette.mutedForeground,
            height: 1.45,
            fontSize: 13.5,
          ),
        ),
        const SizedBox(height: 18),
        _AccountRoleToggle(
          salesSelected: _salesAccount,
          onChanged: (bool sales) =>
              _inviteSetState(() => _salesAccount = sales),
        ),
        const SizedBox(height: 12),
        _AccountOtpChannelToggle(
          smsSelected: _smsRegistration,
          onChanged: (bool sms) =>
              _inviteSetState(() => _smsRegistration = sms),
        ),
        const SizedBox(height: 18),
        LayoutBuilder(
          builder: (BuildContext context, BoxConstraints constraints) {
            final bool wide = constraints.maxWidth >= EggBreakpoints.compact;
            final List<Widget> fields = <Widget>[
              TextFormField(
                controller: _nameController,
                style: const TextStyle(color: _DashboardPalette.foreground),
                decoration: _decoration('Full name'),
                validator: (String? value) =>
                    (value ?? '').trim().isEmpty ? 'Name is required' : null,
              ),
              TextFormField(
                controller: _emailController,
                keyboardType: TextInputType.emailAddress,
                style: const TextStyle(color: _DashboardPalette.foreground),
                decoration: _decoration('Gmail address'),
                validator: (String? value) {
                  final String email = (value ?? '').trim().toLowerCase();
                  if (!AppState.isRealGmail(email)) {
                    return 'Only @gmail.com (no Yahoo, Outlook, etc.)';
                  }
                  return null;
                },
              ),
              TextFormField(
                controller: _phoneController,
                keyboardType: TextInputType.phone,
                style: const TextStyle(color: _DashboardPalette.foreground),
                decoration: _decoration(
                  _smsRegistration
                      ? 'Mobile (required for SMS)'
                      : 'Mobile (optional)',
                ),
                validator: (String? value) {
                  final String raw = (value ?? '').trim();
                  if (raw.isEmpty) {
                    return _smsRegistration
                        ? 'SMS registration needs 09XXXXXXXXX'
                        : null;
                  }
                  final String digits = raw.replaceAll(RegExp(r'\D'), '');
                  final bool ok =
                      (digits.length == 11 && digits.startsWith('09')) ||
                      (digits.length == 12 && digits.startsWith('639')) ||
                      (digits.length == 10 && digits.startsWith('9'));
                  if (!ok) {
                    return 'Use a PH mobile like 09XXXXXXXXX';
                  }
                  return null;
                },
              ),
              TextFormField(
                controller: _passwordController,
                obscureText: _obscurePassword,
                style: const TextStyle(color: _DashboardPalette.foreground),
                decoration: _decoration(
                  'Temporary password',
                  suffixIcon: IconButton(
                    onPressed: () => _inviteSetState(
                      () => _obscurePassword = !_obscurePassword,
                    ),
                    icon: Icon(
                      _obscurePassword
                          ? Icons.visibility_outlined
                          : Icons.visibility_off_outlined,
                      color: const Color(0xFFB7AA9A),
                    ),
                  ),
                ),
                validator: _validatePassword,
              ),
              TextFormField(
                controller: _confirmController,
                obscureText: _obscurePassword,
                style: const TextStyle(color: _DashboardPalette.foreground),
                decoration: _decoration('Confirm password'),
                validator: (String? value) {
                  if ((value ?? '') != _passwordController.text) {
                    return 'Passwords do not match';
                  }
                  return null;
                },
              ),
            ];

            if (!wide) {
              return Column(
                children: <Widget>[
                  for (int i = 0; i < fields.length; i++) ...<Widget>[
                    if (i > 0) const SizedBox(height: 12),
                    fields[i],
                  ],
                ],
              );
            }

            return Column(
              children: <Widget>[
                Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Expanded(child: fields[0]),
                    const SizedBox(width: 12),
                    Expanded(child: fields[1]),
                  ],
                ),
                const SizedBox(height: 12),
                Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Expanded(child: fields[2]),
                    const SizedBox(width: 12),
                    Expanded(child: fields[3]),
                  ],
                ),
                const SizedBox(height: 12),
                fields[4],
              ],
            );
          },
        ),
        if (_error != null) ...<Widget>[
          const SizedBox(height: 14),
          Text(
            _error!,
            style: const TextStyle(
              color: _DashboardPalette.danger,
              height: 1.35,
            ),
          ),
        ],
        if (_success != null) ...<Widget>[
          const SizedBox(height: 14),
          Text(
            _success!,
            style: const TextStyle(
              color: _DashboardPalette.success,
              height: 1.35,
            ),
          ),
        ],
        const SizedBox(height: 18),
        Align(
          alignment: Alignment.centerLeft,
          child: FilledButton(
            onPressed: _saving ? null : onSubmit,
            style: FilledButton.styleFrom(
              backgroundColor: _DashboardPalette.primary,
              foregroundColor: const Color(0xFF2A2118),
              padding: const EdgeInsets.symmetric(horizontal: 22, vertical: 14),
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(10),
              ),
            ),
            child: _saving
                ? const SizedBox(
                    width: 20,
                    height: 20,
                    child: CircularProgressIndicator(strokeWidth: 2.4),
                  )
                : Text(
                    _salesAccount
                        ? 'Create seller account'
                        : 'Create worker account',
                    style: const TextStyle(fontWeight: FontWeight.w700),
                  ),
          ),
        ),
      ],
    );
  }

  Future<void> _setRole(DemoUser user, String role) async {
    if (user.email.trim().toLowerCase() == kSoleAdminEmail) {
      return;
    }
    setState(() => _busyEmail = user.email);
    try {
      final DemoUser updated = await widget.appState.updateFarmAccount(
        email: user.email,
        role: role,
      );
      if (!mounted) {
        return;
      }
      setState(() {
        _accounts = _accounts
            .map((DemoUser row) => row.email == updated.email ? updated : row)
            .toList();
      });
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(error.message)));
    } finally {
      if (mounted) {
        setState(() => _busyEmail = null);
      }
    }
  }

  Future<void> _setDisabled(DemoUser user, bool disabled) async {
    if (user.email.trim().toLowerCase() == kSoleAdminEmail) {
      return;
    }
    setState(() => _busyEmail = user.email);
    try {
      final DemoUser updated = await widget.appState.updateFarmAccount(
        email: user.email,
        disabled: disabled,
      );
      if (!mounted) {
        return;
      }
      setState(() {
        _accounts = _accounts
            .map((DemoUser row) => row.email == updated.email ? updated : row)
            .toList();
      });
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(error.message)));
    } finally {
      if (mounted) {
        setState(() => _busyEmail = null);
      }
    }
  }

  InputDecoration _decoration(String hint, {Widget? suffixIcon}) {
    final OutlineInputBorder border = OutlineInputBorder(
      borderRadius: BorderRadius.circular(10),
      borderSide: const BorderSide(color: Color(0xFF4A4038)),
    );
    return InputDecoration(
      hintText: hint,
      hintStyle: const TextStyle(color: Color(0xFFB7AA9A), fontSize: 14),
      filled: true,
      fillColor: const Color(0xFF3A322B),
      suffixIcon: suffixIcon,
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
      border: border,
      enabledBorder: border,
      focusedBorder: border.copyWith(
        borderSide: const BorderSide(
          color: _DashboardPalette.primary,
          width: 1.4,
        ),
      ),
    );
  }

  List<DemoUser> get _filteredAccounts {
    final String query = _searchController.text.trim().toLowerCase();
    return _accounts.where((DemoUser user) {
      if (_roleFilter == 'admin' && user.role != AppRole.admin) {
        return false;
      }
      if (_roleFilter == 'worker' && user.role != AppRole.worker) {
        return false;
      }
      if (_roleFilter == 'sales' && user.role != AppRole.sales) {
        return false;
      }
      if (_roleFilter == 'disabled' && !user.disabled) {
        return false;
      }
      if (query.isEmpty) {
        return true;
      }
      return user.name.toLowerCase().contains(query) ||
          user.email.toLowerCase().contains(query) ||
          (user.phone ?? '').contains(query) ||
          (user.phoneMasked ?? '').toLowerCase().contains(query);
    }).toList();
  }

  String _roleLabel(AppRole role) {
    switch (role) {
      case AppRole.admin:
        return 'Admin';
      case AppRole.sales:
        return 'Seller';
      case AppRole.worker:
        return 'Worker';
    }
  }

  Color _roleColor(AppRole role) {
    switch (role) {
      case AppRole.admin:
        return _DashboardPalette.primary;
      case AppRole.sales:
        return _DashboardPalette.warning;
      case AppRole.worker:
        return const Color(0xFF8BB4E8);
    }
  }

  @override
  Widget build(BuildContext context) {
    final int workerCount = _accounts
        .where((DemoUser u) => u.role == AppRole.worker)
        .length;
    final int sellerCount = _accounts
        .where((DemoUser u) => u.role == AppRole.sales)
        .length;
    final List<DemoUser> visible = _filteredAccounts;

    return EggScaffold(
      appState: widget.appState,
      title: 'Account Management',
      selectedRoute: AppPaths.accounts,
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      'ACCOUNT MANAGEMENT',
                      style: Theme.of(context).textTheme.headlineSmall
                          ?.copyWith(
                            color: _DashboardPalette.foreground,
                            fontWeight: FontWeight.w800,
                            letterSpacing: 1.1,
                          ),
                    ),
                    const SizedBox(height: 6),
                    Text(
                      '${_accounts.length} staff  ·  $workerCount workers  ·  $sellerCount sellers',
                      style: const TextStyle(
                        color: _DashboardPalette.mutedForeground,
                        height: 1.35,
                      ),
                    ),
                  ],
                ),
              ),
              FilledButton.icon(
                onPressed: _openInviteStaffDialog,
                style: FilledButton.styleFrom(
                  backgroundColor: _DashboardPalette.primary,
                  foregroundColor: const Color(0xFF2A2118),
                  padding: const EdgeInsets.symmetric(
                    horizontal: 16,
                    vertical: 12,
                  ),
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(10),
                  ),
                ),
                icon: const Icon(Icons.person_add_alt_1_outlined, size: 18),
                label: const Text(
                  'Invite staff',
                  style: TextStyle(fontWeight: FontWeight.w700),
                ),
              ),
              const SizedBox(width: 8),
              IconButton(
                tooltip: 'Refresh',
                onPressed: _loading ? null : _loadAccounts,
                icon: _loading
                    ? const SizedBox(
                        width: 18,
                        height: 18,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(
                        Icons.refresh_rounded,
                        color: _DashboardPalette.mutedForeground,
                      ),
              ),
            ],
          ),
          const SizedBox(height: 20),
          _GlassSection(
            title: 'Your team',
            titleIcon: Icons.groups_outlined,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                TextField(
                  controller: _searchController,
                  onChanged: (_) => setState(() {}),
                  style: const TextStyle(color: _DashboardPalette.foreground),
                  decoration: _decoration(
                    'Search by name or Gmail',
                    suffixIcon: const Icon(
                      Icons.search_rounded,
                      color: Color(0xFFB7AA9A),
                      size: 20,
                    ),
                  ),
                ),
                const SizedBox(height: 16),
                _AccountFilterBar(
                  selected: _roleFilter,
                  onChanged: (String value) =>
                      setState(() => _roleFilter = value),
                ),
                const SizedBox(height: 8),
                if (_listError != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 16),
                    child: Text(
                      _listError!,
                      style: const TextStyle(
                        color: _DashboardPalette.danger,
                        height: 1.35,
                      ),
                    ),
                  )
                else if (_loading)
                  const Padding(
                    padding: EdgeInsets.symmetric(vertical: 40),
                    child: Center(
                      child: CircularProgressIndicator(strokeWidth: 2.4),
                    ),
                  )
                else if (visible.isEmpty)
                  const Padding(
                    padding: EdgeInsets.symmetric(vertical: 40),
                    child: Text(
                      'No accounts match this filter.',
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        color: _DashboardPalette.mutedForeground,
                      ),
                    ),
                  )
                else
                  Column(
                    children: <Widget>[
                      for (int i = 0; i < visible.length; i++)
                        _AccountManageRow(
                          user: visible[i],
                          roleLabel: _roleLabel(visible[i].role),
                          roleColor: _roleColor(visible[i].role),
                          busy: _busyEmail == visible[i].email,
                          isLast: i == visible.length - 1,
                          onRoleChanged: (String role) =>
                              unawaited(_setRole(visible[i], role)),
                          onDisabledChanged: (bool value) =>
                              unawaited(_setDisabled(visible[i], value)),
                        ),
                    ],
                  ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _AccountFilterBar extends StatelessWidget {
  const _AccountFilterBar({required this.selected, required this.onChanged});

  final String selected;
  final ValueChanged<String> onChanged;

  static const List<MapEntry<String, String>> _filters =
      <MapEntry<String, String>>[
        MapEntry<String, String>('all', 'All'),
        MapEntry<String, String>('worker', 'Workers'),
        MapEntry<String, String>('sales', 'Sellers'),
        MapEntry<String, String>('admin', 'Admin'),
        MapEntry<String, String>('disabled', 'Disabled'),
      ];

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: const BoxDecoration(
        border: Border(bottom: BorderSide(color: Color(0xFF332A24))),
      ),
      child: SingleChildScrollView(
        scrollDirection: Axis.horizontal,
        child: Row(
          children: <Widget>[
            for (final MapEntry<String, String> entry in _filters)
              InkWell(
                onTap: () => onChanged(entry.key),
                child: Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 16,
                    vertical: 12,
                  ),
                  decoration: BoxDecoration(
                    border: Border(
                      bottom: BorderSide(
                        color: selected == entry.key
                            ? _DashboardPalette.primary
                            : Colors.transparent,
                        width: 2,
                      ),
                    ),
                  ),
                  child: Text(
                    entry.value,
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      color: selected == entry.key
                          ? _DashboardPalette.primary
                          : _DashboardPalette.mutedForeground,
                      fontWeight: selected == entry.key
                          ? FontWeight.w700
                          : FontWeight.w500,
                      fontSize: 13,
                    ),
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }
}

class _AccountRoleToggle extends StatelessWidget {
  const _AccountRoleToggle({
    required this.salesSelected,
    required this.onChanged,
  });

  final bool salesSelected;
  final ValueChanged<bool> onChanged;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(4),
      decoration: BoxDecoration(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: _DashboardPalette.glassBorder),
      ),
      child: Row(
        children: <Widget>[
          Expanded(
            child: _AccountRoleToggleItem(
              label: 'Worker',
              subtitle: 'Production',
              selected: !salesSelected,
              onTap: () => onChanged(false),
            ),
          ),
          Expanded(
            child: _AccountRoleToggleItem(
              label: 'Seller',
              subtitle: 'Sales desk',
              selected: salesSelected,
              onTap: () => onChanged(true),
            ),
          ),
        ],
      ),
    );
  }
}

class _AccountOtpChannelToggle extends StatelessWidget {
  const _AccountOtpChannelToggle({
    required this.smsSelected,
    required this.onChanged,
  });

  final bool smsSelected;
  final ValueChanged<bool> onChanged;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(4),
      decoration: BoxDecoration(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: _DashboardPalette.glassBorder),
      ),
      child: Row(
        children: <Widget>[
          Expanded(
            child: _AccountRoleToggleItem(
              label: 'Gmail',
              subtitle: 'Email code',
              selected: !smsSelected,
              onTap: () => onChanged(false),
            ),
          ),
          Expanded(
            child: _AccountRoleToggleItem(
              label: 'SMS',
              subtitle: 'Mobile code',
              selected: smsSelected,
              onTap: () => onChanged(true),
            ),
          ),
        ],
      ),
    );
  }
}

class _AccountRoleToggleItem extends StatelessWidget {
  const _AccountRoleToggleItem({
    required this.label,
    required this.subtitle,
    required this.selected,
    required this.onTap,
  });

  final String label;
  final String subtitle;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(9),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 160),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
        decoration: BoxDecoration(
          color: selected
              ? _DashboardPalette.primary.withValues(alpha: 0.14)
              : Colors.transparent,
          borderRadius: BorderRadius.circular(9),
        ),
        child: Column(
          children: <Widget>[
            Text(
              label,
              style: TextStyle(
                color: selected
                    ? _DashboardPalette.primary
                    : _DashboardPalette.foreground,
                fontWeight: FontWeight.w700,
                fontSize: 14,
              ),
            ),
            const SizedBox(height: 2),
            Text(
              subtitle,
              style: TextStyle(
                color: selected
                    ? _DashboardPalette.primary.withValues(alpha: 0.85)
                    : _DashboardPalette.mutedForeground,
                fontSize: 12,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _AccountManageRow extends StatelessWidget {
  const _AccountManageRow({
    required this.user,
    required this.roleLabel,
    required this.roleColor,
    required this.busy,
    required this.isLast,
    required this.onRoleChanged,
    required this.onDisabledChanged,
  });

  final DemoUser user;
  final String roleLabel;
  final Color roleColor;
  final bool busy;
  final bool isLast;
  final ValueChanged<String> onRoleChanged;
  final ValueChanged<bool> onDisabledChanged;

  @override
  Widget build(BuildContext context) {
    final bool isSoleAdmin = user.email.trim().toLowerCase() == kSoleAdminEmail;
    final String initial = user.name.trim().isNotEmpty
        ? user.name.trim()[0].toUpperCase()
        : (user.email.isNotEmpty ? user.email[0].toUpperCase() : '?');
    final String displayName = user.name.isEmpty
        ? user.email.split('@').first
        : user.name;
    final String statusLabel = user.disabled
        ? 'Disabled'
        : (user.emailVerified ? 'Verified' : 'Pending verify');
    final Color statusColor = user.disabled
        ? _DashboardPalette.danger
        : (user.emailVerified
              ? _DashboardPalette.success
              : _DashboardPalette.warning);

    final Widget avatar = Container(
      width: 42,
      height: 42,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        color: roleColor.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Text(
        initial,
        style: TextStyle(
          color: roleColor,
          fontWeight: FontWeight.w800,
          fontSize: 15,
        ),
      ),
    );
    final Widget identity = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(
          displayName,
          style: TextStyle(
            color: user.disabled
                ? _DashboardPalette.mutedForeground
                : _DashboardPalette.foreground,
            fontWeight: FontWeight.w700,
            fontSize: 15,
          ),
        ),
        const SizedBox(height: 3),
        Text(
          user.email,
          style: const TextStyle(
            color: _DashboardPalette.mutedForeground,
            fontSize: 12.5,
          ),
        ),
        if ((user.phoneMasked ?? '').trim().isNotEmpty) ...<Widget>[
          const SizedBox(height: 3),
          Text(
            'Mobile ${user.phoneMasked}',
            style: const TextStyle(
              color: _DashboardPalette.mutedForeground,
              fontSize: 12,
            ),
          ),
        ],
        const SizedBox(height: 6),
        Text(
          '${user.usesSmsOtp ? 'SMS' : 'Gmail'} · $statusLabel',
          style: TextStyle(
            color: statusColor,
            fontSize: 12,
            fontWeight: FontWeight.w600,
          ),
        ),
      ],
    );
    final Widget actions;
    if (busy) {
      actions = const SizedBox(
        width: 22,
        height: 22,
        child: CircularProgressIndicator(strokeWidth: 2),
      );
    } else if (isSoleAdmin) {
      actions = Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
        decoration: BoxDecoration(
          color: roleColor.withValues(alpha: 0.12),
          borderRadius: BorderRadius.circular(8),
        ),
        child: Text(
          roleLabel,
          style: TextStyle(
            color: roleColor,
            fontWeight: FontWeight.w700,
            fontSize: 12.5,
          ),
        ),
      );
    } else {
      actions = Wrap(
        spacing: 8,
        runSpacing: 8,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: <Widget>[
          PopupMenuButton<String>(
            tooltip: 'Change role',
            initialValue: user.role == AppRole.sales ? 'sales' : 'worker',
            color: const Color(0xFF221C18),
            onSelected: onRoleChanged,
            itemBuilder: (BuildContext context) =>
                const <PopupMenuEntry<String>>[
                  PopupMenuItem<String>(value: 'worker', child: Text('Worker')),
                  PopupMenuItem<String>(value: 'sales', child: Text('Seller')),
                ],
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
              decoration: BoxDecoration(
                color: Colors.transparent,
                borderRadius: BorderRadius.circular(8),
                border: Border.all(color: _DashboardPalette.glassBorder),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  Text(
                    roleLabel,
                    style: TextStyle(
                      color: roleColor,
                      fontWeight: FontWeight.w700,
                      fontSize: 12.5,
                    ),
                  ),
                  const SizedBox(width: 4),
                  Icon(Icons.expand_more_rounded, size: 16, color: roleColor),
                ],
              ),
            ),
          ),
          TextButton(
            onPressed: () => onDisabledChanged(!user.disabled),
            style: TextButton.styleFrom(
              foregroundColor: user.disabled
                  ? _DashboardPalette.success
                  : _DashboardPalette.danger,
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
            ),
            child: Text(
              user.disabled ? 'Enable' : 'Disable',
              style: const TextStyle(fontWeight: FontWeight.w700),
            ),
          ),
        ],
      );
    }

    return Container(
      padding: const EdgeInsets.symmetric(vertical: 16),
      decoration: BoxDecoration(
        border: isLast
            ? null
            : const Border(bottom: BorderSide(color: Color(0xFF2A221C))),
      ),
      child: LayoutBuilder(
        builder: (BuildContext context, BoxConstraints constraints) {
          final bool stack = constraints.maxWidth < EggBreakpoints.compact;
          if (stack) {
            return Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                Row(
                  children: <Widget>[
                    avatar,
                    const SizedBox(width: 14),
                    Expanded(child: identity),
                  ],
                ),
                const SizedBox(height: 12),
                Align(alignment: Alignment.centerLeft, child: actions),
              ],
            );
          }
          return Row(
            crossAxisAlignment: CrossAxisAlignment.center,
            children: <Widget>[
              avatar,
              const SizedBox(width: 14),
              Expanded(child: identity),
              const SizedBox(width: 12),
              actions,
            ],
          );
        },
      ),
    );
  }
}

class ProfileScreen extends StatefulWidget {
  const ProfileScreen({super.key, required this.appState});

  final AppState appState;

  @override
  State<ProfileScreen> createState() => _ProfileScreenState();
}

class _ProfileScreenState extends State<ProfileScreen> {
  static const int _minPasswordLength = 8;

  final TextEditingController _currentPasswordController =
      TextEditingController();
  final TextEditingController _passwordController = TextEditingController();
  final TextEditingController _confirmPasswordController =
      TextEditingController();
  final TextEditingController _phoneController = TextEditingController();

  Map<String, String> _errors = <String, String>{};
  bool _saving = false;
  bool _savingOtp = false;
  bool _showCurrentPassword = false;
  bool _showPassword = false;
  bool _showConfirmPassword = false;
  bool _preferSmsOtp = false;

  @override
  void initState() {
    super.initState();
    final DemoUser? user = widget.appState.currentUser;
    _preferSmsOtp = user?.usesSmsOtp ?? false;
    _phoneController.text = (user?.phone ?? '').trim();
  }

  @override
  void dispose() {
    _currentPasswordController.dispose();
    _passwordController.dispose();
    _confirmPasswordController.dispose();
    _phoneController.dispose();
    super.dispose();
  }

  Future<void> _saveOtpSetup() async {
    setState(() => _savingOtp = true);
    try {
      await widget.appState.updateMyPhoneAndOtp(
        phone: _phoneController.text.trim(),
        otpChannel: _preferSmsOtp ? 'sms' : 'gmail',
      );
      if (!mounted) {
        return;
      }
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            _preferSmsOtp
                ? 'Sign-in codes will use SMS when PhilSMS is ready.'
                : 'Sign-in codes will use Gmail.',
          ),
        ),
      );
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(error.message)));
    } catch (_) {
      if (!mounted) {
        return;
      }
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Couldn’t save mobile / sign-in channel.'),
        ),
      );
    } finally {
      if (mounted) {
        setState(() => _savingOtp = false);
      }
    }
  }

  Future<void> _submitPasswordChange() async {
    final Map<String, String> errors = <String, String>{};
    final String current = _currentPasswordController.text;
    final String password = _passwordController.text;
    final String confirm = _confirmPasswordController.text;

    if (current.isEmpty) {
      errors['current'] = 'Current password is required';
    }
    if (password.length < _minPasswordLength) {
      errors['password'] =
          'Password must be at least $_minPasswordLength characters';
    } else if (!RegExp(r'[A-Za-z]').hasMatch(password) ||
        !RegExp(r'\d').hasMatch(password)) {
      errors['password'] = 'Include a letter and a number';
    }
    if (confirm != password) {
      errors['confirm'] = 'Passwords do not match';
    }

    if (errors.isNotEmpty) {
      setState(() => _errors = errors);
      return;
    }

    setState(() {
      _saving = true;
      _errors = <String, String>{};
    });

    try {
      await widget.appState.changePassword(
        currentPassword: current,
        newPassword: password,
      );
      if (!mounted) {
        return;
      }
      _currentPasswordController.clear();
      _passwordController.clear();
      _confirmPasswordController.clear();
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(const SnackBar(content: Text('Password updated')));
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _errors = <String, String>{'current': error.message});
    } catch (_) {
      if (!mounted) {
        return;
      }
      setState(
        () => _errors = <String, String>{
          'current':
              'Can’t connect right now. Check your internet and try again.',
        },
      );
    } finally {
      if (mounted) {
        setState(() => _saving = false);
      }
    }
  }

  void _signOut() {
    widget.appState.signOut();
    Navigator.of(
      context,
    ).pushNamedAndRemoveUntil(AppPaths.auth, (Route<dynamic> route) => false);
  }

  String _roleTitle() {
    if (widget.appState.isAdmin) {
      return 'Admin';
    }
    if (widget.appState.isSales) {
      return 'Seller';
    }
    return 'Worker';
  }

  @override
  Widget build(BuildContext context) {
    final DemoUser user = widget.appState.currentUser!;
    final String initial = user.name.trim().isNotEmpty
        ? user.name.trim()[0].toUpperCase()
        : (user.email.isNotEmpty ? user.email[0].toUpperCase() : '?');

    return EggScaffold(
      appState: widget.appState,
      title: 'Profile',
      selectedRoute: AppPaths.profile,
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            user.name.trim().isNotEmpty
                ? user.name.trim()
                : user.email.split('@').first,
            style: Theme.of(context).textTheme.headlineSmall?.copyWith(
              color: _DashboardPalette.foreground,
              fontWeight: FontWeight.w800,
              letterSpacing: 0.2,
            ),
          ),
          const SizedBox(height: 4),
          const Text(
            'Your account details for this farm',
            style: TextStyle(
              color: _DashboardPalette.mutedForeground,
              height: 1.35,
            ),
          ),
          const SizedBox(height: 18),
          _GlassSection(
            title: 'About you',
            titleIcon: Icons.person_outline_rounded,
            child: Column(
              children: <Widget>[
                Row(
                  children: <Widget>[
                    Container(
                      width: 64,
                      height: 64,
                      alignment: Alignment.center,
                      decoration: BoxDecoration(
                        color: _DashboardPalette.primary.withValues(
                          alpha: 0.16,
                        ),
                        borderRadius: BorderRadius.circular(18),
                        border: Border.all(
                          color: _DashboardPalette.primary.withValues(
                            alpha: 0.35,
                          ),
                        ),
                      ),
                      child: Text(
                        initial,
                        style: const TextStyle(
                          color: _DashboardPalette.primary,
                          fontSize: 26,
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                    ),
                    const SizedBox(width: 16),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: <Widget>[
                          Text(
                            user.name.isEmpty
                                ? user.email.split('@').first
                                : user.name,
                            style: const TextStyle(
                              color: _DashboardPalette.foreground,
                              fontSize: 20,
                              fontWeight: FontWeight.w800,
                            ),
                          ),
                          const SizedBox(height: 4),
                          Text(
                            user.email,
                            style: const TextStyle(
                              color: _DashboardPalette.mutedForeground,
                              fontSize: 13.5,
                            ),
                          ),
                          const SizedBox(height: 10),
                          Wrap(
                            spacing: 8,
                            runSpacing: 8,
                            children: <Widget>[
                              _ProfileBadge(
                                label: _roleTitle(),
                                color: _DashboardPalette.primary,
                              ),
                              _ProfileBadge(
                                label: user.emailVerified
                                    ? 'Verified'
                                    : 'Unverified',
                                color: user.emailVerified
                                    ? _DashboardPalette.success
                                    : _DashboardPalette.warning,
                              ),
                            ],
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                const Divider(color: Color(0x334A4038), height: 28),
                _ProfileInfoRow(
                  icon: Icons.badge_outlined,
                  label: 'Full name',
                  value: user.name.isEmpty ? '—' : user.name,
                ),
                _ProfileInfoRow(
                  icon: Icons.mail_outline_rounded,
                  label: 'Gmail',
                  value: user.email,
                ),
                _ProfileInfoRow(
                  icon: Icons.shield_outlined,
                  label: 'Assigned role',
                  value: _roleTitle(),
                  isLast: true,
                ),
              ],
            ),
          ),
          const SizedBox(height: 18),
          _GlassSection(
            title: 'Sign-in code channel',
            titleIcon: Icons.sms_outlined,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                const Text(
                  'Choose where your 6-digit sign-in codes go. SMS needs a Philippine mobile and an approved PhilSMS Sender ID.',
                  style: TextStyle(
                    color: _DashboardPalette.mutedForeground,
                    height: 1.45,
                    fontSize: 13.5,
                  ),
                ),
                const SizedBox(height: 14),
                _ProductionField(
                  label: 'Mobile (09XXXXXXXXX)',
                  child: _ProductionTextField(
                    controller: _phoneController,
                    hintText: '09XXXXXXXXX',
                    keyboardType: TextInputType.phone,
                  ),
                ),
                const SizedBox(height: 8),
                SwitchListTile.adaptive(
                  contentPadding: EdgeInsets.zero,
                  title: const Text(
                    'Send codes by SMS',
                    style: TextStyle(
                      color: _DashboardPalette.foreground,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  subtitle: Text(
                    _preferSmsOtp
                        ? 'Codes go to your mobile when PhilSMS is ready'
                        : 'Codes go to your Gmail (recommended until SMS is approved)',
                    style: const TextStyle(
                      color: _DashboardPalette.mutedForeground,
                    ),
                  ),
                  value: _preferSmsOtp,
                  activeThumbColor: _DashboardPalette.primary,
                  onChanged: (bool value) {
                    setState(() => _preferSmsOtp = value);
                  },
                ),
                const SizedBox(height: 8),
                Align(
                  alignment: Alignment.centerLeft,
                  child: FilledButton(
                    onPressed: _savingOtp ? null : _saveOtpSetup,
                    child: Text(
                      _savingOtp ? 'Saving…' : 'Save sign-in channel',
                    ),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 18),
          _GlassSection(
            title: 'Password & security',
            titleIcon: Icons.lock_outline_rounded,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                const Text(
                  'Update the password for your own Gmail login. Other sessions will be signed out.',
                  style: TextStyle(
                    color: _DashboardPalette.mutedForeground,
                    height: 1.45,
                    fontSize: 13.5,
                  ),
                ),
                const SizedBox(height: 16),
                _ProductionField(
                  label: 'Current password',
                  errorText: _errors['current'],
                  child: _ProductionTextField(
                    controller: _currentPasswordController,
                    hintText: 'Enter current password',
                    obscureText: !_showCurrentPassword,
                    suffixIcon: IconButton(
                      onPressed: () {
                        setState(
                          () => _showCurrentPassword = !_showCurrentPassword,
                        );
                      },
                      icon: Icon(
                        _showCurrentPassword
                            ? Icons.visibility_off_outlined
                            : Icons.visibility_outlined,
                        color: _DashboardPalette.mutedForeground,
                      ),
                    ),
                  ),
                ),
                const SizedBox(height: 12),
                LayoutBuilder(
                  builder: (BuildContext context, BoxConstraints constraints) {
                    final bool medium =
                        constraints.maxWidth >= EggBreakpoints.compact;
                    final double width = medium
                        ? (constraints.maxWidth - 12) / 2
                        : constraints.maxWidth;
                    return Wrap(
                      spacing: 12,
                      runSpacing: 12,
                      children: <Widget>[
                        SizedBox(
                          width: width,
                          child: _ProductionField(
                            label: 'New password',
                            errorText: _errors['password'],
                            child: _ProductionTextField(
                              controller: _passwordController,
                              hintText:
                                  'At least $_minPasswordLength characters',
                              obscureText: !_showPassword,
                              suffixIcon: IconButton(
                                onPressed: () {
                                  setState(
                                    () => _showPassword = !_showPassword,
                                  );
                                },
                                icon: Icon(
                                  _showPassword
                                      ? Icons.visibility_off_outlined
                                      : Icons.visibility_outlined,
                                  color: _DashboardPalette.mutedForeground,
                                ),
                              ),
                            ),
                          ),
                        ),
                        SizedBox(
                          width: width,
                          child: _ProductionField(
                            label: 'Confirm password',
                            errorText: _errors['confirm'],
                            child: _ProductionTextField(
                              controller: _confirmPasswordController,
                              hintText: 'Repeat new password',
                              obscureText: !_showConfirmPassword,
                              suffixIcon: IconButton(
                                onPressed: () {
                                  setState(
                                    () => _showConfirmPassword =
                                        !_showConfirmPassword,
                                  );
                                },
                                icon: Icon(
                                  _showConfirmPassword
                                      ? Icons.visibility_off_outlined
                                      : Icons.visibility_outlined,
                                  color: _DashboardPalette.mutedForeground,
                                ),
                              ),
                            ),
                          ),
                        ),
                      ],
                    );
                  },
                ),
                const SizedBox(height: 16),
                FilledButton.icon(
                  onPressed: _saving ? null : _submitPasswordChange,
                  style: FilledButton.styleFrom(
                    backgroundColor: _DashboardPalette.primary,
                    foregroundColor: _DashboardPalette.primaryForeground,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 18,
                      vertical: 14,
                    ),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(12),
                    ),
                  ),
                  icon: _saving
                      ? const SizedBox(
                          width: 18,
                          height: 18,
                          child: CircularProgressIndicator(
                            strokeWidth: 2,
                            color: _DashboardPalette.primaryForeground,
                          ),
                        )
                      : const Icon(Icons.save_outlined),
                  label: const Text('Save new password'),
                ),
              ],
            ),
          ),
          const SizedBox(height: 18),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(18),
            decoration: BoxDecoration(
              color: _DashboardPalette.danger.withValues(alpha: 0.08),
              borderRadius: BorderRadius.circular(16),
              border: Border.all(
                color: _DashboardPalette.danger.withValues(alpha: 0.28),
              ),
            ),
            child: Row(
              children: <Widget>[
                Container(
                  width: 44,
                  height: 44,
                  alignment: Alignment.center,
                  decoration: BoxDecoration(
                    color: _DashboardPalette.danger.withValues(alpha: 0.14),
                    borderRadius: BorderRadius.circular(12),
                  ),
                  child: const Icon(
                    Icons.logout_rounded,
                    color: _DashboardPalette.danger,
                  ),
                ),
                const SizedBox(width: 14),
                const Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text(
                        'Sign out',
                        style: TextStyle(
                          color: _DashboardPalette.foreground,
                          fontWeight: FontWeight.w800,
                          fontSize: 15,
                        ),
                      ),
                      SizedBox(height: 4),
                      Text(
                        'End this session on this device.',
                        style: TextStyle(
                          color: _DashboardPalette.mutedForeground,
                          height: 1.35,
                          fontSize: 13,
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(width: 12),
                FilledButton(
                  onPressed: _signOut,
                  style: FilledButton.styleFrom(
                    backgroundColor: _DashboardPalette.danger,
                    foregroundColor: Colors.white,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 18,
                      vertical: 14,
                    ),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(12),
                    ),
                  ),
                  child: const Text('Sign out'),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _ProfileBadge extends StatelessWidget {
  const _ProfileBadge({required this.label, required this.color});

  final String label;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(999),
        border: Border.all(color: color.withValues(alpha: 0.35)),
      ),
      child: Text(
        label,
        style: TextStyle(
          color: color,
          fontWeight: FontWeight.w700,
          fontSize: 11.5,
        ),
      ),
    );
  }
}

class _ProfileInfoRow extends StatelessWidget {
  const _ProfileInfoRow({
    required this.icon,
    required this.label,
    required this.value,
    this.isLast = false,
  });

  final IconData icon;
  final String label;
  final String value;
  final bool isLast;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(vertical: 12),
      decoration: BoxDecoration(
        border: isLast
            ? null
            : const Border(
                bottom: BorderSide(color: _DashboardPalette.glassBorder),
              ),
      ),
      child: Row(
        children: <Widget>[
          Icon(icon, size: 18, color: _DashboardPalette.primary),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              label,
              style: const TextStyle(color: _DashboardPalette.mutedForeground),
            ),
          ),
          const SizedBox(width: 12),
          Flexible(
            child: Text(
              value,
              textAlign: TextAlign.right,
              style: const TextStyle(
                color: _DashboardPalette.foreground,
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

bool _isAccountNavRoute(String route) {
  return route == AppPaths.profile ||
      route == AppPaths.accounts ||
      route == AppPaths.settings;
}

List<_NavItem> _accountNavItems(AppState appState) {
  // ACCOUNT block order: Account Management (admin) → Settings → Profile.
  return <_NavItem>[
    if (appState.isAdmin)
      const _NavItem(
        label: 'Account Management',
        route: AppPaths.accounts,
        icon: Icons.manage_accounts_outlined,
      ),
    const _NavItem(
      label: 'Settings',
      route: AppPaths.settings,
      icon: Icons.settings_outlined,
    ),
    const _NavItem(
      label: 'Profile',
      route: AppPaths.profile,
      icon: Icons.person_outline,
    ),
  ];
}

List<_NavItem> _slideMenuItems(AppState appState) {
  if (appState.isSales) {
    return <_NavItem>[
      const _NavItem(
        label: 'Egg Sales',
        route: AppPaths.sales,
        icon: Icons.shopping_cart_outlined,
      ),
      const _NavItem(
        label: 'Reports',
        route: AppPaths.reports,
        icon: Icons.assessment_outlined,
      ),
      ..._accountNavItems(appState),
    ];
  }
  return <_NavItem>[
    const _NavItem(
      label: 'Home',
      route: AppPaths.dashboard,
      icon: Icons.dashboard_outlined,
    ),
    const _NavItem(
      label: 'Production',
      route: AppPaths.production,
      icon: Icons.egg_alt_outlined,
    ),
    if (appState.isAdmin)
      const _NavItem(
        label: 'Inventory',
        route: AppPaths.inventory,
        icon: Icons.inventory_2_outlined,
      ),
    if (appState.isAdmin)
      const _NavItem(
        label: 'Reports',
        route: AppPaths.reports,
        icon: Icons.assessment_outlined,
      ),
    ..._accountNavItems(appState),
  ];
}

void _performSignOut(BuildContext context, AppState appState) {
  appState.signOut();
  Navigator.of(
    context,
  ).pushNamedAndRemoveUntil(AppPaths.auth, (Route<dynamic> route) => false);
}

class _Sidebar extends StatelessWidget {
  const _Sidebar({
    required this.selectedRoute,
    required this.appState,
    this.inDrawer = false,
    this.onNavigate,
    this.onClose,
  });

  final String selectedRoute;
  final AppState appState;
  final bool inDrawer;
  final VoidCallback? onNavigate;
  final VoidCallback? onClose;

  void _go(BuildContext context, String route) {
    onNavigate?.call();
    if (inDrawer && onNavigate == null && Navigator.of(context).canPop()) {
      Navigator.of(context).pop();
    }
    if (route != selectedRoute) {
      Navigator.of(context).pushReplacementNamed(route);
    }
  }

  @override
  Widget build(BuildContext context) {
    final List<_NavItem> navItems = _slideMenuItems(appState);

    return Container(
      width: inDrawer ? null : 268,
      decoration: BoxDecoration(
        color: Colors.transparent,
        border: inDrawer
            ? null
            : Border(right: BorderSide(color: _DashboardPalette.glassBorder)),
      ),
      child: SafeArea(
        right: false,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            Container(
              width: double.infinity,
              padding: const EdgeInsets.fromLTRB(16, 16, 6, 14),
              decoration: BoxDecoration(
                color: Colors.transparent,
                border: Border(
                  bottom: BorderSide(color: _DashboardPalette.glassBorder),
                ),
              ),
              child: Row(
                children: <Widget>[
                  ClipRRect(
                    borderRadius: BorderRadius.circular(10),
                    child: Image.asset(
                      'assets/egg-logo.png',
                      width: 40,
                      height: 40,
                      fit: BoxFit.cover,
                      errorBuilder:
                          (
                            BuildContext context,
                            Object error,
                            StackTrace? stackTrace,
                          ) {
                            return const SizedBox(width: 40, height: 40);
                          },
                    ),
                  ),
                  const SizedBox(width: 12),
                  const Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          'SmartSort',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            color: _DashboardPalette.primary,
                            fontWeight: FontWeight.w800,
                            fontSize: 13,
                            letterSpacing: 0.6,
                          ),
                        ),
                        SizedBox(height: 2),
                        Text(
                          'Farm egg sorting',
                          style: TextStyle(
                            color: _DashboardPalette.mutedForeground,
                            fontWeight: FontWeight.w600,
                            fontSize: 11,
                            letterSpacing: 0.2,
                          ),
                        ),
                      ],
                    ),
                  ),
                  if (onClose != null)
                    IconButton(
                      tooltip: 'Hide menu',
                      onPressed: onClose,
                      icon: const Icon(
                        Icons.chevron_left_rounded,
                        color: _DashboardPalette.mutedForeground,
                      ),
                    ),
                ],
              ),
            ),
            Expanded(
              child: ListView(
                padding: const EdgeInsets.fromLTRB(12, 16, 12, 8),
                children: <Widget>[
                  ...() {
                    final List<Widget> tiles = <Widget>[];
                    bool accountHeaderShown = false;
                    for (final _NavItem item in navItems) {
                      if (_isAccountNavRoute(item.route) &&
                          !accountHeaderShown) {
                        accountHeaderShown = true;
                        tiles.add(
                          const Padding(
                            padding: EdgeInsets.fromLTRB(14, 12, 14, 8),
                            child: Text(
                              'ACCOUNT',
                              style: TextStyle(
                                color: Color(0xFF8A7968),
                                fontSize: 11,
                                fontWeight: FontWeight.w700,
                                letterSpacing: 1.2,
                              ),
                            ),
                          ),
                        );
                      }
                      tiles.add(
                        Padding(
                          padding: const EdgeInsets.only(bottom: 6),
                          child: _SidebarTile(
                            item: item,
                            selected: item.route == selectedRoute,
                            onTap: () => _go(context, item.route),
                          ),
                        ),
                      );
                    }
                    return tiles;
                  }(),
                ],
              ),
            ),
            const Padding(
              padding: EdgeInsets.symmetric(horizontal: 18),
              child: Divider(color: Color(0xFF332A24), height: 1),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 10, 12, 8),
              child: InkWell(
                onTap: () {
                  onNavigate?.call();
                  if (inDrawer &&
                      onNavigate == null &&
                      Navigator.of(context).canPop()) {
                    Navigator.of(context).pop();
                  }
                  _performSignOut(context, appState);
                },
                borderRadius: BorderRadius.circular(12),
                child: Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 14,
                    vertical: 12,
                  ),
                  child: const Row(
                    children: <Widget>[
                      SizedBox(width: 13),
                      Icon(
                        Icons.logout_rounded,
                        color: _DashboardPalette.danger,
                        size: 20,
                      ),
                      SizedBox(width: 12),
                      Text(
                        'Logout',
                        style: TextStyle(
                          color: _DashboardPalette.danger,
                          fontWeight: FontWeight.w700,
                          fontSize: 14,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
            const Padding(
              padding: EdgeInsets.fromLTRB(18, 0, 18, 14),
              child: Text(
                'SmartSort · made for the farm',
                style: TextStyle(color: Color(0xFF63564B), fontSize: 11),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

String _formatNotificationAge(DateTime at) {
  final Duration d = DateTime.now().difference(at);
  if (d.inMinutes < 1) {
    return 'now';
  }
  if (d.inHours < 1) {
    return '${d.inMinutes}m ago';
  }
  if (d.inHours < 24) {
    return '${d.inHours}h ago';
  }
  if (d.inDays < 7) {
    return '${d.inDays}d ago';
  }
  return '${(d.inDays / 7).floor()}w ago';
}

void _showNotificationPanel(BuildContext context, AppState appState) {
  appState.refreshOperationalNotifications();

  final RenderBox? button = context.findRenderObject() as RenderBox?;
  final OverlayState? overlayState = Overlay.maybeOf(context);
  final RenderBox? overlay =
      overlayState?.context.findRenderObject() as RenderBox?;

  double top = 72;
  double right = 16;
  if (button != null && overlay != null) {
    final Offset origin = button.localToGlobal(Offset.zero, ancestor: overlay);
    top = origin.dy + button.size.height + 8;
    right = overlay.size.width - origin.dx - button.size.width;
    right = right.clamp(12.0, overlay.size.width - 360);
  }

  final bool narrow = MediaQuery.sizeOf(context).width < 520;
  final BuildContext hostContext = context;

  showGeneralDialog<void>(
    context: context,
    barrierDismissible: true,
    barrierLabel: 'Dismiss notifications',
    barrierColor: Colors.black.withValues(alpha: 0.35),
    transitionDuration: const Duration(milliseconds: 160),
    pageBuilder:
        (
          BuildContext dialogContext,
          Animation<double> animation,
          Animation<double> secondaryAnimation,
        ) {
          return SafeArea(
            child: Stack(
              children: <Widget>[
                Positioned(
                  top: narrow ? 12 : top,
                  right: narrow ? 12 : right,
                  left: narrow ? 12 : null,
                  child: FadeTransition(
                    opacity: CurvedAnimation(
                      parent: animation,
                      curve: Curves.easeOutCubic,
                    ),
                    child: Material(
                      color: Colors.transparent,
                      child: AnimatedBuilder(
                        animation: appState,
                        builder: (BuildContext context, Widget? child) {
                          return _NotificationDropdownPanel(
                            appState: appState,
                            hostContext: hostContext,
                          );
                        },
                      ),
                    ),
                  ),
                ),
              ],
            ),
          );
        },
  );
}

class _NotificationDropdownPanel extends StatelessWidget {
  const _NotificationDropdownPanel({
    required this.appState,
    required this.hostContext,
  });

  final AppState appState;

  /// Context from the page under the dialog — used for real navigation.
  final BuildContext hostContext;

  void _openNotification(BuildContext panelContext, WorkerNotification note) {
    appState.markNotificationRead(note.id);
    final String route = note.route.trim();
    Navigator.of(panelContext).pop();
    if (route.isEmpty) {
      return;
    }
    final String? current = ModalRoute.of(hostContext)?.settings.name;
    if (current == route) {
      return;
    }
    Navigator.of(hostContext).pushReplacementNamed(route);
  }

  @override
  Widget build(BuildContext context) {
    final List<WorkerNotification> notes = appState.workerNotifications;
    final int unread = appState.workerUnreadCount;
    final double maxH = MediaQuery.sizeOf(context).height * 0.62;

    // Header stays pinned; only the notification list scrolls underneath.
    const double headerBlock = 56;
    final double listMaxH = (maxH - headerBlock).clamp(160.0, maxH);

    return Container(
      width: 380,
      constraints: const BoxConstraints(maxWidth: 420),
      decoration: BoxDecoration(
        color: const Color(0xFF1A1512),
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: const Color(0xFF3A302A)),
        boxShadow: const <BoxShadow>[
          BoxShadow(
            color: Color(0x66000000),
            blurRadius: 28,
            offset: Offset(0, 12),
          ),
        ],
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 14, 12, 12),
            child: Row(
              children: <Widget>[
                const Text(
                  'Notifications',
                  style: TextStyle(
                    color: _DashboardPalette.foreground,
                    fontSize: 16,
                    fontWeight: FontWeight.w800,
                  ),
                ),
                const SizedBox(width: 8),
                if (unread > 0)
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 3,
                    ),
                    decoration: BoxDecoration(
                      color: _DashboardPalette.primary.withValues(alpha: 0.16),
                      borderRadius: BorderRadius.circular(999),
                    ),
                    child: Text(
                      '$unread new',
                      style: const TextStyle(
                        color: _DashboardPalette.primary,
                        fontSize: 11,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                const Spacer(),
                TextButton(
                  onPressed: unread == 0
                      ? null
                      : appState.markAllNotificationsRead,
                  style: TextButton.styleFrom(
                    foregroundColor: _DashboardPalette.primary,
                    disabledForegroundColor: _DashboardPalette.mutedForeground,
                    padding: const EdgeInsets.symmetric(horizontal: 8),
                    minimumSize: Size.zero,
                    tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  ),
                  child: const Text(
                    'Mark all read',
                    style: TextStyle(fontWeight: FontWeight.w700, fontSize: 13),
                  ),
                ),
              ],
            ),
          ),
          const Divider(height: 1, color: Color(0xFF332A24)),
          ConstrainedBox(
            constraints: BoxConstraints(maxHeight: listMaxH),
            child: notes.isEmpty
                ? const Padding(
                    padding: EdgeInsets.symmetric(vertical: 36, horizontal: 16),
                    child: Text(
                      'No alerts right now.',
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        color: _DashboardPalette.mutedForeground,
                      ),
                    ),
                  )
                : ListView.separated(
                    shrinkWrap: true,
                    physics: const ClampingScrollPhysics(),
                    padding: const EdgeInsets.fromLTRB(12, 12, 12, 14),
                    itemCount: notes.length,
                    separatorBuilder: (BuildContext context, int index) =>
                        const SizedBox(height: 8),
                    itemBuilder: (BuildContext context, int index) {
                      final WorkerNotification note = notes[index];
                      return _WorkerNotificationTile(
                        notification: note,
                        onTap: () => _openNotification(context, note),
                        onDismiss: () => appState.markNotificationRead(note.id),
                      );
                    },
                  ),
          ),
        ],
      ),
    );
  }
}

Widget _notificationBellButton(BuildContext context, AppState appState) {
  final int unread = appState.workerUnreadCount;
  return Builder(
    builder: (BuildContext bellContext) {
      return IconButton(
        tooltip: 'Notifications',
        onPressed: () => _showNotificationPanel(bellContext, appState),
        style: IconButton.styleFrom(
          backgroundColor: Colors.transparent,
          foregroundColor: _DashboardPalette.foreground,
          hoverColor: Colors.transparent,
          highlightColor: Colors.transparent,
          shadowColor: Colors.transparent,
          overlayColor: Colors.transparent,
          padding: const EdgeInsets.all(8),
          minimumSize: const Size(40, 40),
          tapTargetSize: MaterialTapTargetSize.shrinkWrap,
        ),
        icon: Badge(
          isLabelVisible: unread > 0,
          label: Text(
            unread > 9 ? '9+' : '$unread',
            style: const TextStyle(fontSize: 9, color: Colors.white),
          ),
          backgroundColor: const Color(0xFFE53935),
          child: Icon(
            unread > 0
                ? Icons.notifications_active_outlined
                : Icons.notifications_none_outlined,
            color: _DashboardPalette.foreground,
          ),
        ),
      );
    },
  );
}

class _SidebarTile extends StatelessWidget {
  const _SidebarTile({
    required this.item,
    required this.selected,
    required this.onTap,
  });

  final _NavItem item;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(12),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 150),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
        decoration: BoxDecoration(
          color: selected
              ? _DashboardPalette.primary.withValues(alpha: 0.12)
              : Colors.transparent,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(
            color: selected
                ? const Color(0xFFEFB73E).withValues(alpha: 0.45)
                : Colors.transparent,
          ),
        ),
        child: Row(
          children: <Widget>[
            Container(
              width: 3,
              height: 22,
              decoration: BoxDecoration(
                color: selected
                    ? _DashboardPalette.primary
                    : Colors.transparent,
                borderRadius: BorderRadius.circular(4),
              ),
            ),
            const SizedBox(width: 10),
            Icon(
              item.icon,
              color: selected
                  ? _DashboardPalette.primary
                  : _DashboardPalette.mutedForeground,
              size: 20,
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Text(
                item.label,
                style: TextStyle(
                  color: selected
                      ? _DashboardPalette.foreground
                      : _DashboardPalette.mutedForeground,
                  fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
                  fontSize: 14,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _ConnectionBanner extends StatelessWidget {
  const _ConnectionBanner({required this.appState});

  final AppState appState;

  @override
  Widget build(BuildContext context) {
    final bool online = appState.backendReachable;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(
        color: online ? const Color(0x332E7D4F) : const Color(0x33E4A11B),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: online ? const Color(0x663DBA6A) : const Color(0x66E4A11B),
        ),
      ),
      child: Row(
        children: <Widget>[
          Icon(
            online ? Icons.cloud_done_outlined : Icons.cloud_off_outlined,
            size: 18,
            color: online ? const Color(0xFF3DBA6A) : _DashboardPalette.primary,
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              online
                  ? (appState.farmSyncPending
                        ? 'Online — saving to the farm database…'
                        : 'Online — farm data is saved on this device and in the database')
                  : 'Offline mode — all entries stay saved on this device and upload when signal returns',
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                color: _DashboardPalette.foreground,
                fontSize: 12,
                fontWeight: FontWeight.w600,
                height: 1.35,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// Null until the user toggles it. Wide screens start open.
bool? _eggSlideMenuOpen;

class EggScaffold extends StatefulWidget {
  const EggScaffold({
    super.key,
    required this.appState,
    required this.title,
    required this.selectedRoute,
    required this.body,
  });

  final AppState appState;
  final String title;
  final String selectedRoute;
  final Widget body;

  @override
  State<EggScaffold> createState() => _EggScaffoldState();
}

class _EggScaffoldState extends State<EggScaffold> {
  /// Wide screens start with the sidebar open beside the page.
  bool _slideMenuOpen = true;
  bool _menuSynced = false;

  @override
  void initState() {
    super.initState();
    widget.appState.addListener(_onAppState);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_menuSynced) {
      return;
    }
    _slideMenuOpen = _eggSlideMenuOpen ?? EggBreakpoints.isExpanded(context);
    _menuSynced = true;
  }

  @override
  void didUpdateWidget(EggScaffold oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.appState != widget.appState) {
      oldWidget.appState.removeListener(_onAppState);
      widget.appState.addListener(_onAppState);
    }
    if (oldWidget.selectedRoute != widget.selectedRoute &&
        _slideMenuOpen &&
        !EggBreakpoints.isExpanded(context)) {
      _slideMenuOpen = false;
      _eggSlideMenuOpen = false;
    }
  }

  @override
  void dispose() {
    widget.appState.removeListener(_onAppState);
    super.dispose();
  }

  void _onAppState() {
    if (mounted) {
      setState(() {});
    }
  }

  void _setSlideMenuOpen(bool open) {
    if (_slideMenuOpen == open) {
      return;
    }
    _eggSlideMenuOpen = open;
    setState(() => _slideMenuOpen = open);
  }

  // Mobile bottom-nav — workers and admins (drawer still has full list).
  static const List<_NavItem> _workerBottomItems = <_NavItem>[
    _NavItem(
      label: 'Home',
      route: AppPaths.dashboard,
      icon: Icons.dashboard_outlined,
    ),
    _NavItem(
      label: 'Production',
      route: AppPaths.production,
      icon: Icons.egg_alt_outlined,
    ),
    _NavItem(
      label: 'Profile',
      route: AppPaths.profile,
      icon: Icons.person_outline,
    ),
  ];

  static const List<_NavItem> _adminBottomItems = <_NavItem>[
    _NavItem(
      label: 'Home',
      route: AppPaths.dashboard,
      icon: Icons.dashboard_outlined,
    ),
    _NavItem(
      label: 'Production',
      route: AppPaths.production,
      icon: Icons.egg_alt_outlined,
    ),
    _NavItem(
      label: 'Inventory',
      route: AppPaths.inventory,
      icon: Icons.inventory_2_outlined,
    ),
    _NavItem(
      label: 'Reports',
      route: AppPaths.reports,
      icon: Icons.assessment_outlined,
    ),
  ];

  static const List<_NavItem> _salesBottomItems = <_NavItem>[
    _NavItem(
      label: 'Sales',
      route: AppPaths.sales,
      icon: Icons.shopping_cart_outlined,
    ),
    _NavItem(
      label: 'Reports',
      route: AppPaths.reports,
      icon: Icons.assessment_outlined,
    ),
    _NavItem(
      label: 'Profile',
      route: AppPaths.profile,
      icon: Icons.person_outline,
    ),
  ];

  @override
  Widget build(BuildContext context) {
    final AppState appState = widget.appState;
    final String selectedRoute = widget.selectedRoute;
    final String title = widget.title;
    final Widget body = widget.body;
    final String dateLabel = _formatDashboardDate();
    final bool wide = EggBreakpoints.isExpanded(context);

    final DemoUser? headerUser = appState.currentUser;
    final String headerName = () {
      final String n = (headerUser?.name ?? '').trim();
      if (n.isNotEmpty) {
        return n;
      }
      final String email = (headerUser?.email ?? '').trim();
      if (email.contains('@')) {
        return email.split('@').first;
      }
      return email.isNotEmpty ? email : 'Profile';
    }();
    final String headerInitial = headerName.isEmpty
        ? 'A'
        : headerName.substring(0, 1).toUpperCase();

    Widget header = Row(
      children: <Widget>[
        IconButton(
          tooltip: _slideMenuOpen ? 'Hide menu' : 'Show menu',
          onPressed: () => _setSlideMenuOpen(!_slideMenuOpen),
          icon: Icon(
            _slideMenuOpen ? Icons.menu_open_rounded : Icons.menu_rounded,
            color: _DashboardPalette.primary,
          ),
          style: IconButton.styleFrom(
            backgroundColor: const Color(0xFF2A211B),
            fixedSize: const Size(44, 44),
            side: BorderSide(
              color: _DashboardPalette.primary.withValues(alpha: 0.45),
            ),
          ),
        ),
        const SizedBox(width: 10),
        Tooltip(
          message: headerName,
          child: InkWell(
            onTap: () {
              if (selectedRoute != AppPaths.profile) {
                Navigator.of(context).pushReplacementNamed(AppPaths.profile);
              }
            },
            customBorder: const CircleBorder(),
            child: Container(
              width: 40,
              height: 40,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: const Color(0xFF2A211B),
                border: Border.all(
                  color: _DashboardPalette.primary.withValues(alpha: 0.55),
                  width: 1.5,
                ),
              ),
              alignment: Alignment.center,
              child: Text(
                headerInitial,
                style: const TextStyle(
                  color: _DashboardPalette.primary,
                  fontWeight: FontWeight.w800,
                  fontSize: 16,
                ),
              ),
            ),
          ),
        ),
        const SizedBox(width: 12),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                (appState.isSales
                    ? 'Sales desk'
                    : selectedRoute == AppPaths.profile
                    ? headerName
                    : selectedRoute == AppPaths.dashboard
                    ? 'Home'
                    : title),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  color: _DashboardPalette.foreground,
                  fontSize: wide ? 18 : 15,
                  fontWeight: FontWeight.w800,
                  letterSpacing: selectedRoute == AppPaths.profile
                      ? 0.2
                      : (wide ? 1.4 : 0.6),
                ),
              ),
              const SizedBox(height: 2),
              Text(
                dateLabel,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  color: _DashboardPalette.mutedForeground,
                  fontSize: 12,
                ),
              ),
            ],
          ),
        ),
        const SizedBox(width: 8),
        _notificationBellButton(context, appState),
      ],
    );

    Widget content = Column(
      children: <Widget>[
        Padding(
          padding: EdgeInsets.fromLTRB(wide ? 24 : 16, 12, wide ? 24 : 16, 0),
          child: ClipRRect(
            borderRadius: BorderRadius.circular(24),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
              decoration: BoxDecoration(
                color: _DashboardPalette.glassBackground,
                borderRadius: BorderRadius.circular(24),
                border: Border.all(color: _DashboardPalette.glassBorder),
              ),
              child: header,
            ),
          ),
        ),
        Expanded(
          child: Align(
            alignment: Alignment.topCenter,
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 1360),
              child: SingleChildScrollView(
                padding: EdgeInsets.fromLTRB(
                  wide ? 24 : 16,
                  14,
                  wide ? 24 : 16,
                  24,
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: <Widget>[
                    if (!wide && !appState.backendReachable) ...<Widget>[
                      _ConnectionBanner(appState: appState),
                      const SizedBox(height: 12),
                    ],
                    body,
                  ],
                ),
              ),
            ),
          ),
        ),
      ],
    );

    final List<_NavItem> bottomItems = appState.isSales
        ? _salesBottomItems
        : (appState.isAdmin ? _adminBottomItems : _workerBottomItems);
    // Phone / narrow tablet: always show bottom nav so modules stay one tap away.
    final bool showBottomNav = !wide;
    final int bottomIndex = showBottomNav
        ? bottomItems
              .indexWhere((item) => item.route == selectedRoute)
              .clamp(0, bottomItems.length - 1)
        : 0;

    const double slideMenuWidth = 268;
    // Wide screens dock the menu so the page stays visible beside it.
    // Narrow screens keep a slide-over menu so the page can go full width.
    final bool dockSidebar = wide;

    final Widget sidebar = _Sidebar(
      selectedRoute: selectedRoute,
      appState: appState,
      inDrawer: !dockSidebar,
      onNavigate: dockSidebar ? null : () => _setSlideMenuOpen(false),
      onClose: () => _setSlideMenuOpen(false),
    );

    final Widget page = SafeArea(child: content);

    final Widget dockedSidebar = ClipRect(
      key: const ValueKey<String>('docked-sidebar'),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 260),
        curve: Curves.easeOutCubic,
        width: _slideMenuOpen ? slideMenuWidth : 0,
        child: IgnorePointer(
          ignoring: !_slideMenuOpen,
          child: OverflowBox(
            alignment: Alignment.centerLeft,
            minWidth: slideMenuWidth,
            maxWidth: slideMenuWidth,
            child: sidebar,
          ),
        ),
      ),
    );

    final EggColors eggColors = EggColors.of(context);
    return Scaffold(
      backgroundColor: eggColors.scaffold,
      bottomNavigationBar: showBottomNav
          ? Theme(
              data: Theme.of(context).copyWith(
                splashColor: Colors.transparent,
                highlightColor: Colors.transparent,
              ),
              child: Container(
                decoration: BoxDecoration(
                  color: Colors.transparent,
                  border: Border(top: BorderSide(color: eggColors.glassBorder)),
                ),
                child: BottomNavigationBar(
                  currentIndex: bottomIndex,
                  onTap: (int i) {
                    final String route = bottomItems[i].route;
                    if (route != selectedRoute) {
                      Navigator.of(context).pushReplacementNamed(route);
                    }
                  },
                  type: BottomNavigationBarType.fixed,
                  backgroundColor: Colors.transparent,
                  elevation: 0,
                  selectedItemColor: _DashboardPalette.primary,
                  unselectedItemColor: _DashboardPalette.mutedForeground,
                  selectedLabelStyle: const TextStyle(
                    fontSize: 10,
                    fontWeight: FontWeight.w700,
                  ),
                  unselectedLabelStyle: const TextStyle(fontSize: 10),
                  showSelectedLabels: true,
                  showUnselectedLabels: MediaQuery.sizeOf(context).width >= 390,
                  items: bottomItems
                      .map(
                        (_NavItem item) => BottomNavigationBarItem(
                          icon: _buildNavIcon(
                            item,
                            item.route == selectedRoute,
                            appState,
                          ),
                          label: item.label == 'Account Management'
                              ? 'Accounts'
                              : item.label,
                        ),
                      )
                      .toList(),
                ),
              ),
            )
          : null,
      body: Stack(
        children: <Widget>[
          const Positioned.fill(child: _FactoryBackdrop()),
          Positioned.fill(
            child: dockSidebar
                ? Row(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: <Widget>[
                      dockedSidebar,
                      Expanded(child: page),
                    ],
                  )
                : Stack(
                    children: <Widget>[
                      page,
                      Positioned.fill(
                        child: IgnorePointer(
                          ignoring: !_slideMenuOpen,
                          child: AnimatedOpacity(
                            opacity: _slideMenuOpen ? 1 : 0,
                            duration: const Duration(milliseconds: 220),
                            curve: Curves.easeOutCubic,
                            child: GestureDetector(
                              onTap: () => _setSlideMenuOpen(false),
                              behavior: HitTestBehavior.opaque,
                              child: const ColoredBox(color: Color(0x66000000)),
                            ),
                          ),
                        ),
                      ),
                      AnimatedPositioned(
                        duration: const Duration(milliseconds: 260),
                        curve: Curves.easeOutCubic,
                        left: _slideMenuOpen ? 0 : -slideMenuWidth - 8,
                        top: 0,
                        bottom: 0,
                        width: slideMenuWidth,
                        child: Material(
                          elevation: _slideMenuOpen ? 12 : 0,
                          color: Colors.transparent,
                          child: sidebar,
                        ),
                      ),
                    ],
                  ),
          ),
        ],
      ),
    );
  }

  /// Build a badge-aware icon for the bottom nav bar.
  Widget _buildNavIcon(_NavItem item, bool selected, AppState appState) {
    Widget icon = Icon(item.icon);
    // Badge unread farm alerts on Home.
    if (item.route == AppPaths.dashboard && appState.workerUnreadCount > 0) {
      icon = Badge(
        label: Text(
          appState.workerUnreadCount.toString(),
          style: const TextStyle(fontSize: 9),
        ),
        backgroundColor: _DashboardPalette.warning,
        child: icon,
      );
    }
    return icon;
  }
}

class _StatusScaffold extends StatelessWidget {
  const _StatusScaffold({
    required this.title,
    required this.message,
    required this.actionLabel,
    required this.onPressed,
  });

  final String title;
  final String message;
  final String actionLabel;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF1A120C),
      body: Stack(
        fit: StackFit.expand,
        children: <Widget>[
          const _FactoryBackdrop(),
          SafeArea(
            child: Center(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: <Widget>[
                    const CircularProgressIndicator(),
                    const SizedBox(height: 20),
                    Text(
                      title,
                      style: Theme.of(context).textTheme.headlineSmall,
                    ),
                    const SizedBox(height: 8),
                    Text(message, textAlign: TextAlign.center),
                    const SizedBox(height: 20),
                    FilledButton(
                      onPressed: onPressed,
                      child: Text(actionLabel),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class SectionTitle extends StatelessWidget {
  const SectionTitle(this.title, {super.key});

  final String title;

  @override
  Widget build(BuildContext context) {
    return Text(
      title,
      style: Theme.of(context).textTheme.titleLarge?.copyWith(
        color: _DashboardPalette.foreground,
        fontWeight: FontWeight.w800,
        letterSpacing: 1,
      ),
    );
  }
}

class _DashboardStatGrid extends StatelessWidget {
  const _DashboardStatGrid({required this.stats});

  final List<_DashboardStat> stats;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        final bool large = constraints.maxWidth >= 1080;
        final bool medium = constraints.maxWidth >= EggBreakpoints.compact;
        final int columns = !medium
            ? 1
            : (stats.length == 4 && constraints.maxWidth >= 780)
            ? 4
            : large
            ? 4
            : 2;
        final double width = columns == 1
            ? constraints.maxWidth
            : (constraints.maxWidth - 8 * (columns - 1)) / columns;

        return Wrap(
          spacing: 8,
          runSpacing: 8,
          children: stats
              .map(
                (_DashboardStat stat) => SizedBox(
                  width: width,
                  child: _DashboardStatCard(stat: stat),
                ),
              )
              .toList(),
        );
      },
    );
  }
}

class _DashboardStatCard extends StatelessWidget {
  const _DashboardStatCard({required this.stat});

  final _DashboardStat stat;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: Colors.transparent,
      borderRadius: BorderRadius.circular(14),
      child: InkWell(
        onTap:
            stat.onTap ??
            () => Navigator.of(context).pushReplacementNamed(stat.route),
        borderRadius: BorderRadius.circular(14),
        child: Ink(
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(14),
            border: Border.all(
              color: stat.selected
                  ? stat.accent
                  : _DashboardPalette.glassBorder,
              width: stat.selected ? 1.4 : 1,
            ),
          ),
          child: IntrinsicHeight(
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                Container(
                  width: 3,
                  decoration: BoxDecoration(
                    color: stat.accent,
                    borderRadius: const BorderRadius.only(
                      topLeft: Radius.circular(14),
                      bottomLeft: Radius.circular(14),
                    ),
                  ),
                ),
                Expanded(
                  child: Padding(
                    padding: const EdgeInsets.fromLTRB(10, 10, 10, 10),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Row(
                          children: <Widget>[
                            Container(
                              width: 26,
                              height: 26,
                              decoration: BoxDecoration(
                                color: stat.accent.withValues(alpha: 0.14),
                                borderRadius: BorderRadius.circular(7),
                              ),
                              child: Icon(
                                stat.icon,
                                color: stat.accent,
                                size: 14,
                              ),
                            ),
                            const SizedBox(width: 8),
                            Expanded(
                              child: Text(
                                stat.label,
                                style: const TextStyle(
                                  color: Color(0xFFD4B48A),
                                  fontSize: 11,
                                  fontWeight: FontWeight.w700,
                                  letterSpacing: 0.15,
                                ),
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 8),
                        Text(
                          stat.value,
                          style: TextStyle(
                            color: stat.accent,
                            fontSize: 22,
                            fontWeight: FontWeight.w800,
                            height: 1.05,
                          ),
                        ),
                        const SizedBox(height: 1),
                        Text(
                          stat.unit,
                          style: const TextStyle(
                            color: _DashboardPalette.mutedForeground,
                            fontSize: 10,
                            fontWeight: FontWeight.w500,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _QuickLinkGrid extends StatelessWidget {
  const _QuickLinkGrid({required this.items});

  final List<_QuickLinkItem> items;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        final bool large = constraints.maxWidth >= 960;
        final bool medium = constraints.maxWidth >= 620;
        final double width = large
            ? (constraints.maxWidth - (10 * (items.length - 1))) / items.length
            : medium
            ? (constraints.maxWidth - 10) / 2
            : constraints.maxWidth;

        return Wrap(
          spacing: 10,
          runSpacing: 10,
          children: items
              .map(
                (_QuickLinkItem item) => SizedBox(
                  width: width,
                  child: Material(
                    color: Colors.transparent,
                    borderRadius: BorderRadius.circular(14),
                    child: InkWell(
                      onTap: () => Navigator.of(
                        context,
                      ).pushReplacementNamed(item.route),
                      borderRadius: BorderRadius.circular(14),
                      child: Ink(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 12,
                          vertical: 14,
                        ),
                        decoration: BoxDecoration(
                          borderRadius: BorderRadius.circular(14),
                          border: Border.all(
                            color: _DashboardPalette.glassBorder,
                          ),
                        ),
                        child: Column(
                          children: <Widget>[
                            Container(
                              width: 40,
                              height: 40,
                              decoration: BoxDecoration(
                                color: _DashboardPalette.primary.withValues(
                                  alpha: 0.12,
                                ),
                                borderRadius: BorderRadius.circular(12),
                              ),
                              child: Icon(
                                item.icon,
                                color: _DashboardPalette.primary,
                                size: 20,
                              ),
                            ),
                            const SizedBox(height: 8),
                            Text(
                              item.label,
                              textAlign: TextAlign.center,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                color: _DashboardPalette.foreground,
                                fontWeight: FontWeight.w700,
                                fontSize: 12,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                ),
              )
              .toList(),
        );
      },
    );
  }
}

class _DashboardHeading extends StatelessWidget {
  const _DashboardHeading(this.label);

  final String label;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Text(
        label,
        style: const TextStyle(
          color: _DashboardPalette.mutedForeground,
          fontSize: 11,
          fontWeight: FontWeight.w800,
          letterSpacing: 1.0,
        ),
      ),
    );
  }
}

class _EggAnalyticsBoard extends StatelessWidget {
  const _EggAnalyticsBoard({required this.appState});

  final AppState appState;

  @override
  Widget build(BuildContext context) {
    final int good = appState.liveGoodEggs;
    final int cracked = appState.liveCrackedEggs;
    final int dirty = appState.liveDirtyEggs;
    final int inspected = good + cracked + dirty;
    final int producedToday = appState.todayProductionTotal;
    final bool hasRecords =
        inspected > 0 ||
        producedToday > 0 ||
        appState.productionRecords.isNotEmpty ||
        appState.iotReadings.isNotEmpty ||
        appState.detectionRecords.isNotEmpty;
    if (!hasRecords) {
      return const _GlassSection(
        title: 'Egg analytics',
        child: Text(
          'No egg records yet. Counts, grade mix, and production will appear here after the first egg is inspected or logged.',
          style: TextStyle(
            color: _DashboardPalette.mutedForeground,
            height: 1.4,
          ),
        ),
      );
    }

    final int base = inspected == 0 ? 1 : inspected;
    final int goodPercent = ((good / base) * 100).round();
    final List<IotEggReading> latest = appState.iotReadings.take(4).toList();
    final Map<String, int> byDate = <String, int>{};
    for (final ProductionRecord record in appState.productionRecords) {
      byDate[record.date] = (byDate[record.date] ?? 0) + record.count;
    }
    final List<String> dates = byDate.keys.toList()..sort();
    final List<String> recentDates = dates.length <= 6
        ? dates
        : dates.sublist(dates.length - 6);

    return _GlassSection(
      title: 'Egg analytics',
      titleIcon: Icons.insights_outlined,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          Wrap(
            spacing: 10,
            runSpacing: 10,
            children: <Widget>[
              _AnalyticsPill(label: 'Inspected', value: '$inspected'),
              _AnalyticsPill(label: 'Good', value: '$goodPercent%'),
              _AnalyticsPill(
                label: 'Today production',
                value: '$producedToday',
              ),
            ],
          ),
          const SizedBox(height: 14),
          _GradeBar(
            label: 'Good',
            count: good,
            total: base,
            color: _DashboardPalette.success,
          ),
          const SizedBox(height: 8),
          _GradeBar(
            label: 'Dirty',
            count: dirty,
            total: base,
            color: _DashboardPalette.danger,
          ),
          const SizedBox(height: 8),
          _GradeBar(
            label: 'Cracked',
            count: cracked,
            total: base,
            color: _DashboardPalette.primary,
          ),
          if (recentDates.isNotEmpty) ...<Widget>[
            const SizedBox(height: 16),
            const Text(
              'Production by day',
              style: TextStyle(
                color: _DashboardPalette.foreground,
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 8),
            _SimpleLineChart(
              data: recentDates
                  .map(
                    (String date) => _SeriesPoint(
                      date.length > 5 ? date.substring(5) : date,
                      (byDate[date] ?? 0).toDouble(),
                    ),
                  )
                  .toList(),
            ),
          ],
          if (latest.isNotEmpty) ...<Widget>[
            const SizedBox(height: 8),
            const Text(
              'Latest egg records',
              style: TextStyle(
                color: _DashboardPalette.foreground,
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 8),
            ...latest.map(
              (IotEggReading reading) => Padding(
                padding: const EdgeInsets.only(bottom: 6),
                child: Text(
                  () {
                    final String q = reading.displayGrade;
                    final bool rej = q == 'Cracked' || q == 'Dirty';
                    final String w = rej
                        ? 'Reject'
                        : (reading.weightGrams >= 5.0
                              ? '${reading.weightGrams.toStringAsFixed(1)} g'
                              : (reading.sizeClass.toLowerCase() == 'pending'
                                    ? 'weight pending'
                                    : 'no weight'));
                    final String sz =
                        (!rej &&
                            reading.weightGrams >= 5.0 &&
                            reading.sizeClass.isNotEmpty)
                        ? reading.sizeClass
                        : 'size n/a';
                    return '$q · $sz · $w';
                  }(),
                  style: const TextStyle(
                    color: _DashboardPalette.mutedForeground,
                  ),
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _AnalyticsPill extends StatelessWidget {
  const _AnalyticsPill({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: _DashboardPalette.glassBorder),
      ),
      child: Text(
        '$label  $value',
        style: const TextStyle(
          color: _DashboardPalette.foreground,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }
}

class _GradeBar extends StatelessWidget {
  const _GradeBar({
    required this.label,
    required this.count,
    required this.total,
    required this.color,
  });

  final String label;
  final int count;
  final int total;
  final Color color;

  @override
  Widget build(BuildContext context) {
    final double share = total == 0 ? 0 : count / total;
    final bool compact =
        MediaQuery.sizeOf(context).width < EggBreakpoints.compact;
    return Row(
      children: <Widget>[
        SizedBox(
          width: compact ? 64 : 88,
          child: Text(
            label,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(color: _DashboardPalette.mutedForeground),
          ),
        ),
        Expanded(child: _GradientProgressBar(value: share)),
        const SizedBox(width: 8),
        SizedBox(
          width: compact ? 56 : 72,
          child: Text(
            '$count  ${(share * 100).round()}%',
            textAlign: TextAlign.right,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              color: _DashboardPalette.foreground,
              fontWeight: FontWeight.w700,
              fontSize: 12,
            ),
          ),
        ),
      ],
    );
  }
}

DateTime _dashboardDay(DateTime value) {
  final DateTime local = value.toLocal();
  return DateTime(local.year, local.month, local.day);
}

String _dashboardIsoDate(DateTime date) {
  final String month = date.month.toString().padLeft(2, '0');
  final String day = date.day.toString().padLeft(2, '0');
  return '${date.year}-$month-$day';
}

int _productionBetween(AppState appState, DateTime start, DateTime end) {
  final String from = _dashboardIsoDate(start);
  final String to = _dashboardIsoDate(end);
  return appState.productionRecords
      .where(
        (ProductionRecord record) =>
            record.date.compareTo(from) >= 0 && record.date.compareTo(to) <= 0,
      )
      .fold<int>(0, (int sum, ProductionRecord record) => sum + record.count);
}

class _PeriodGradeCounts {
  const _PeriodGradeCounts({
    required this.good,
    required this.cracked,
    required this.produced,
  });

  final int good;
  final int cracked;
  final int produced;

  int get inspected => good + cracked;
}

_PeriodGradeCounts _gradesBetween(
  AppState appState,
  DateTime start,
  DateTime end, {
  required bool useLiveFallback,
}) {
  int good = 0;
  int cracked = 0;
  int dirty = 0;
  // 1) Live Egg Records board (camera Clean/Crack/Dirty).
  for (final DetectionRecord record in appState.detectionRecords) {
    final DateTime? parsed = DateTime.tryParse(record.timestamp);
    if (parsed == null) {
      continue;
    }
    final DateTime day = _dashboardDay(parsed);
    if (day.isBefore(start) || day.isAfter(end)) {
      continue;
    }
    final String cat = record.category.toLowerCase();
    final String lab = record.label.toLowerCase();
    if (cat == 'crackedeggs' ||
        (lab.contains('crack') && !lab.contains('no crack'))) {
      cracked += 1;
    } else if (cat == 'dirtyeggs' ||
        lab.contains('dirty') ||
        lab.contains('soil') ||
        lab.contains('stain')) {
      dirty += 1;
    } else {
      good += 1;
    }
  }
  // 2) Firestore IoT readings (if any).
  for (final IotEggReading reading in appState.iotReadings) {
    final DateTime day = _dashboardDay(reading.createdAt);
    if (day.isBefore(start) || day.isAfter(end)) {
      continue;
    }
    final String grade = reading.displayGrade.toLowerCase();
    if (grade.contains('crack')) {
      cracked += 1;
    } else if (grade.contains('dirt') ||
        grade.contains('soil') ||
        grade.contains('stain')) {
      dirty += 1;
    } else if (grade.contains('good') || grade.contains('clean')) {
      good += 1;
    }
  }
  // 3) Live counters as floor for "today" when board/IoT briefly lag.
  if (useLiveFallback) {
    if (appState.liveGoodEggs > good) {
      good = appState.liveGoodEggs;
    }
    if (appState.liveCrackedEggs > cracked) {
      cracked = appState.liveCrackedEggs;
    }
    if (appState.liveDirtyEggs > dirty) {
      dirty = appState.liveDirtyEggs;
    }
  }
  final int produced = _productionBetween(appState, start, end);
  // Dirty is reject quality — count in produced, never fold into Good.
  final int inspected = good + cracked + dirty;
  return _PeriodGradeCounts(
    good: good,
    cracked: cracked,
    produced: inspected > produced ? inspected : produced,
  );
}

const List<String> _weekDayLabels = <String>[
  'Mon',
  'Tue',
  'Wed',
  'Thu',
  'Fri',
  'Sat',
  'Sun',
];

DateTime _weekStart(DateTime day) {
  final DateTime date = _dashboardDay(day);
  return date.subtract(Duration(days: date.weekday - DateTime.monday));
}

int _eggsOnDay(AppState appState, DateTime day) {
  final DateTime date = _dashboardDay(day);
  final int produced = _productionBetween(appState, date, date);
  int detected = 0;
  for (final DetectionRecord record in appState.detectionRecords) {
    final DateTime? parsed = DateTime.tryParse(record.timestamp);
    if (parsed != null && _dashboardDay(parsed) == date) {
      detected += 1;
    }
  }
  int iot = 0;
  for (final IotEggReading reading in appState.iotReadings) {
    if (_dashboardDay(reading.createdAt) == date) {
      iot += 1;
    }
  }
  int live = 0;
  if (date == _dashboardDay(DateTime.now())) {
    live =
        appState.liveGoodEggs +
        appState.liveCrackedEggs +
        appState.liveDirtyEggs;
  }
  int best = produced;
  if (detected > best) {
    best = detected;
  }
  if (iot > best) {
    best = iot;
  }
  if (live > best) {
    best = live;
  }
  return best;
}

class _DayHarvest {
  const _DayHarvest({
    required this.harvested,
    required this.good,
    required this.crack,
    required this.rejected,
  });

  final int harvested;
  final int good;
  final int crack;
  final int rejected;
}

void _countGrade(String raw, int qty, List<int> counts) {
  final String grade = raw.toLowerCase();
  final int amount = qty <= 0 ? 1 : qty;
  if (grade.contains('crack') && !grade.contains('no crack')) {
    counts[1] += amount;
  } else if (grade.contains('dirty') ||
      grade.contains('soil') ||
      grade.contains('stain')) {
    counts[2] += amount;
  } else if (grade.contains('good') ||
      grade.contains('clean') ||
      grade.contains('no crack')) {
    counts[0] += amount;
  }
}

_DayHarvest _harvestOnDay(AppState appState, DateTime day) {
  final DateTime date = _dashboardDay(day);
  final String iso = _dashboardIsoDate(date);
  final List<List<int>> sources = <List<int>>[];

  final List<int> graded = <int>[0, 0, 0];
  for (final GradingRecord record in appState.gradingRecords) {
    if (record.date != iso) {
      continue;
    }
    _countGrade(record.quality, record.quantity, graded);
  }
  sources.add(graded);

  final List<int> detected = <int>[0, 0, 0];
  for (final DetectionRecord record in appState.detectionRecords) {
    final DateTime? parsed = DateTime.tryParse(record.timestamp);
    if (parsed == null || _dashboardDay(parsed) != date) {
      continue;
    }
    _countGrade('${record.label} ${record.category}', 1, detected);
  }
  sources.add(detected);

  final List<int> iot = <int>[0, 0, 0];
  for (final IotEggReading reading in appState.iotReadings) {
    if (_dashboardDay(reading.createdAt) != date) {
      continue;
    }
    _countGrade(reading.displayGrade, 1, iot);
  }
  sources.add(iot);

  if (date == _dashboardDay(DateTime.now())) {
    sources.add(<int>[
      appState.liveGoodEggs,
      appState.liveCrackedEggs,
      appState.liveDirtyEggs,
    ]);
  }

  List<int> best = <int>[0, 0, 0];
  int bestTotal = 0;
  for (final List<int> source in sources) {
    final int total = source[0] + source[1] + source[2];
    if (total > bestTotal) {
      best = source;
      bestTotal = total;
    }
  }

  final int logged = _eggsOnDay(appState, date);
  return _DayHarvest(
    harvested: logged > bestTotal ? logged : bestTotal,
    good: best[0],
    crack: best[1],
    rejected: best[2],
  );
}

String _shortMonthDay(DateTime date) {
  const List<String> months = <String>[
    'Jan',
    'Feb',
    'Mar',
    'Apr',
    'May',
    'Jun',
    'Jul',
    'Aug',
    'Sep',
    'Oct',
    'Nov',
    'Dec',
  ];
  return '${months[date.month - 1]} ${date.day}';
}

class _WeeklyProductionOverview extends StatefulWidget {
  const _WeeklyProductionOverview({
    required this.appState,
    this.selectedDay,
    this.onDaySelected,
    this.showDayQualityStrip = false,
    this.showCalendar = true,
  });

  final AppState appState;

  /// When set, selection is controlled by the parent (e.g. Production page).
  final DateTime? selectedDay;
  final ValueChanged<DateTime>? onDaySelected;
  final bool showDayQualityStrip;
  final bool showCalendar;

  @override
  State<_WeeklyProductionOverview> createState() =>
      _WeeklyProductionOverviewState();
}

class _WeeklyProductionOverviewState extends State<_WeeklyProductionOverview> {
  late DateTime _internalFocus;

  @override
  void initState() {
    super.initState();
    _internalFocus = _dashboardDay(widget.selectedDay ?? DateTime.now());
  }

  @override
  void didUpdateWidget(covariant _WeeklyProductionOverview oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.selectedDay != null) {
      final DateTime next = _dashboardDay(widget.selectedDay!);
      if (next != _internalFocus) {
        _internalFocus = next;
      }
    }
  }

  DateTime get _focusDay => widget.selectedDay != null
      ? _dashboardDay(widget.selectedDay!)
      : _internalFocus;

  int get _selectedIndex => _focusDay.weekday - DateTime.monday;

  void _setFocus(DateTime day) {
    final DateTime next = _dashboardDay(day);
    if (widget.onDaySelected != null) {
      widget.onDaySelected!(next);
      return;
    }
    setState(() => _internalFocus = next);
  }

  Future<void> _pickOverviewDay() async {
    final DateTime? picked = await _showFloatingEggCalendar(
      context: context,
      appState: widget.appState,
      selected: _focusDay,
    );
    if (picked == null || !mounted) {
      return;
    }
    _setFocus(picked);
  }

  @override
  Widget build(BuildContext context) {
    final AppState appState = widget.appState;
    final DateTime today = _dashboardDay(DateTime.now());
    final DateTime start = _weekStart(_focusDay);
    final List<_SeriesPoint> points = List<_SeriesPoint>.generate(7, (
      int index,
    ) {
      final DateTime day = start.add(Duration(days: index));
      return _SeriesPoint(
        _weekDayLabels[index],
        _eggsOnDay(appState, day).toDouble(),
      );
    });
    final int weekTotal = points.fold<int>(
      0,
      (int sum, _SeriesPoint point) => sum + point.value.round(),
    );
    final DateTime end = start.add(const Duration(days: 6));
    final DateTime selected = _focusDay;
    final _DayHarvest harvest = _harvestOnDay(appState, selected);
    final bool viewingToday = selected == today;
    final int selectedTotal = appState.productionTotalForDate(selected);
    final int calloutTotal = harvest.harvested > selectedTotal
        ? harvest.harvested
        : selectedTotal;

    return _GlassSection(
      title: 'Production Overview',
      titleIcon: Icons.show_chart_rounded,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          Row(
            children: <Widget>[
              Expanded(
                child: Text(
                  viewingToday
                      ? 'This week · ${_shortMonthDay(start)} – ${_shortMonthDay(end)} · $weekTotal eggs'
                      : 'Week of ${_shortMonthDay(start)} · viewing ${_shortMonthDay(selected)} · $selectedTotal eggs',
                  style: const TextStyle(
                    color: _DashboardPalette.mutedForeground,
                  ),
                ),
              ),
              if (widget.showCalendar) ...<Widget>[
                TextButton.icon(
                  onPressed: _pickOverviewDay,
                  icon: const Icon(Icons.calendar_month_outlined, size: 18),
                  label: Text(
                    viewingToday ? 'Calendar' : _shortMonthDay(selected),
                  ),
                  style: TextButton.styleFrom(
                    foregroundColor: _DashboardPalette.primary,
                  ),
                ),
                if (!viewingToday)
                  TextButton(
                    onPressed: () => _setFocus(DateTime.now()),
                    child: const Text('Today'),
                  ),
              ],
            ],
          ),
          const SizedBox(height: 8),
          _SimpleLineChart(
            data: points,
            selectedIndex: _selectedIndex,
            showAxis: true,
            showPointValues: false,
            callout: _DayHarvestCallout(
              day:
                  '${_fullWeekDayLabels[selected.weekday - DateTime.monday]} · ${_shortMonthDay(selected)}',
              total: calloutTotal,
              good: harvest.good,
              dirty: harvest.rejected,
              cracked: harvest.crack,
            ),
            onSelect: widget.showCalendar
                ? (int index) => _setFocus(start.add(Duration(days: index)))
                : null,
          ),
          if (widget.showDayQualityStrip) ...<Widget>[
            const SizedBox(height: 14),
            _ProductionDayQualityStrip(
              dayLabel: viewingToday ? 'Today' : _shortMonthDay(selected),
              total: calloutTotal,
              good: harvest.good,
              dirty: harvest.rejected,
              cracked: harvest.crack,
              previousTotal: _eggsOnDay(
                appState,
                selected.subtract(const Duration(days: 1)),
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _ProductionDayQualityStrip extends StatelessWidget {
  const _ProductionDayQualityStrip({
    required this.dayLabel,
    required this.total,
    required this.good,
    required this.dirty,
    required this.cracked,
    required this.previousTotal,
  });

  final String dayLabel;
  final int total;
  final int good;
  final int dirty;
  final int cracked;
  final int previousTotal;

  @override
  Widget build(BuildContext context) {
    final int delta = total - previousTotal;
    final String vsText;
    if (previousTotal <= 0) {
      vsText = total == 0 ? 'vs yesterday —' : 'vs yesterday +$total';
    } else {
      final int pct = ((delta / previousTotal) * 100).round();
      final String sign = pct > 0 ? '+' : '';
      vsText = 'vs yesterday $sign$pct%';
    }

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: _DashboardPalette.glassBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          Row(
            children: <Widget>[
              Expanded(
                child: Text(
                  '$dayLabel · $total eggs',
                  style: const TextStyle(
                    color: _DashboardPalette.foreground,
                    fontWeight: FontWeight.w800,
                    fontSize: 13,
                  ),
                ),
              ),
              Text(
                vsText,
                style: TextStyle(
                  color: delta < 0
                      ? _DashboardPalette.danger
                      : delta > 0
                      ? _DashboardPalette.success
                      : _DashboardPalette.mutedForeground,
                  fontWeight: FontWeight.w700,
                  fontSize: 12,
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: <Widget>[
              _AnalyticsPill(label: 'Good', value: '$good'),
              _AnalyticsPill(label: 'Dirty', value: '$dirty'),
              _AnalyticsPill(label: 'Cracked', value: '$cracked'),
            ],
          ),
        ],
      ),
    );
  }
}

Future<DateTime?> _showFloatingEggCalendar({
  required BuildContext context,
  required AppState appState,
  required DateTime selected,
}) {
  return showDialog<DateTime>(
    context: context,
    barrierColor: Colors.black.withValues(alpha: 0.55),
    builder: (BuildContext dialogContext) {
      return Dialog(
        backgroundColor: Colors.transparent,
        insetPadding: const EdgeInsets.symmetric(horizontal: 24, vertical: 24),
        child: _FloatingEggCalendarCard(
          appState: appState,
          initialSelected: selected,
        ),
      );
    },
  );
}

class _FloatingEggCalendarCard extends StatefulWidget {
  const _FloatingEggCalendarCard({
    required this.appState,
    required this.initialSelected,
  });

  final AppState appState;
  final DateTime initialSelected;

  @override
  State<_FloatingEggCalendarCard> createState() =>
      _FloatingEggCalendarCardState();
}

class _FloatingEggCalendarCardState extends State<_FloatingEggCalendarCard> {
  late DateTime _visibleMonth;
  late DateTime _selected;

  @override
  void initState() {
    super.initState();
    _selected = _dashboardDay(widget.initialSelected);
    _visibleMonth = DateTime(_selected.year, _selected.month);
  }

  void _shiftMonth(int delta) {
    setState(() {
      _visibleMonth = DateTime(_visibleMonth.year, _visibleMonth.month + delta);
    });
  }

  @override
  Widget build(BuildContext context) {
    final DateTime today = _dashboardDay(DateTime.now());
    final int daysInMonth = DateTime(
      _visibleMonth.year,
      _visibleMonth.month + 1,
      0,
    ).day;
    final int leading =
        DateTime(_visibleMonth.year, _visibleMonth.month, 1).weekday -
        DateTime.monday;
    final List<DateTime?> cells = <DateTime?>[
      ...List<DateTime?>.filled(leading, null),
      for (int day = 1; day <= daysInMonth; day++)
        DateTime(_visibleMonth.year, _visibleMonth.month, day),
    ];
    while (cells.length % 7 != 0) {
      cells.add(null);
    }
    final String monthTitle =
        '${_shortMonthDay(DateTime(_visibleMonth.year, _visibleMonth.month, 1)).split(' ').first} ${_visibleMonth.year}';

    return Material(
      color: const Color(0xFF1A1511),
      elevation: 18,
      shadowColor: Colors.black.withValues(alpha: 0.65),
      borderRadius: BorderRadius.circular(22),
      child: Container(
        width: 340,
        padding: const EdgeInsets.fromLTRB(16, 14, 16, 16),
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(22),
          border: Border.all(color: const Color(0xFF4A4038)),
          gradient: const LinearGradient(
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
            colors: <Color>[Color(0xFF221C17), Color(0xFF15110E)],
          ),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Row(
              children: <Widget>[
                const Icon(
                  Icons.calendar_month_outlined,
                  color: _DashboardPalette.primary,
                  size: 20,
                ),
                const SizedBox(width: 8),
                const Expanded(
                  child: Text(
                    'Pick a day',
                    style: TextStyle(
                      color: _DashboardPalette.foreground,
                      fontWeight: FontWeight.w800,
                      fontSize: 16,
                    ),
                  ),
                ),
                IconButton(
                  onPressed: () => Navigator.of(context).pop(),
                  tooltip: 'Close',
                  icon: const Icon(
                    Icons.close_rounded,
                    color: _DashboardPalette.mutedForeground,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 4),
            Row(
              children: <Widget>[
                IconButton(
                  onPressed: () => _shiftMonth(-1),
                  icon: const Icon(Icons.chevron_left_rounded),
                  color: _DashboardPalette.foreground,
                ),
                Expanded(
                  child: Text(
                    monthTitle,
                    textAlign: TextAlign.center,
                    style: const TextStyle(
                      color: _DashboardPalette.foreground,
                      fontWeight: FontWeight.w800,
                    ),
                  ),
                ),
                IconButton(
                  onPressed: () => _shiftMonth(1),
                  icon: const Icon(Icons.chevron_right_rounded),
                  color: _DashboardPalette.foreground,
                ),
              ],
            ),
            Row(
              children: _weekDayLabels
                  .map(
                    (String label) => Expanded(
                      child: Text(
                        label,
                        textAlign: TextAlign.center,
                        style: const TextStyle(
                          color: _DashboardPalette.mutedForeground,
                          fontSize: 11,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                  )
                  .toList(),
            ),
            const SizedBox(height: 6),
            for (int row = 0; row < cells.length ~/ 7; row++)
              Row(
                children: <Widget>[
                  for (int column = 0; column < 7; column++)
                    Expanded(
                      child: _DayCell(
                        day: cells[row * 7 + column],
                        selected: cells[row * 7 + column] == _selected,
                        today: cells[row * 7 + column] == today,
                        eggs: cells[row * 7 + column] == null
                            ? 0
                            : _eggsOnDay(
                                widget.appState,
                                cells[row * 7 + column]!,
                              ),
                        onTap: cells[row * 7 + column] == null
                            ? null
                            : () {
                                final DateTime day = cells[row * 7 + column]!;
                                if (day.isAfter(today)) {
                                  return;
                                }
                                Navigator.of(context).pop(_dashboardDay(day));
                              },
                      ),
                    ),
                ],
              ),
            const SizedBox(height: 10),
            Align(
              alignment: Alignment.centerRight,
              child: TextButton(
                onPressed: () =>
                    Navigator.of(context).pop(_dashboardDay(DateTime.now())),
                child: const Text('Today'),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _DayCell extends StatelessWidget {
  const _DayCell({
    required this.day,
    required this.selected,
    required this.today,
    required this.eggs,
    required this.onTap,
  });

  final DateTime? day;
  final bool selected;
  final bool today;
  final int eggs;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final DateTime? date = day;
    if (date == null) {
      return const SizedBox(height: 42);
    }
    return Padding(
      padding: const EdgeInsets.all(2),
      child: Material(
        color: selected
            ? _DashboardPalette.primary
            : today
            ? _DashboardPalette.primary.withValues(alpha: 0.16)
            : Colors.transparent,
        borderRadius: BorderRadius.circular(8),
        child: InkWell(
          onTap: onTap,
          borderRadius: BorderRadius.circular(8),
          child: SizedBox(
            height: 42,
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: <Widget>[
                Text(
                  '${date.day}',
                  style: TextStyle(
                    color: selected
                        ? const Color(0xFF2A2118)
                        : _DashboardPalette.foreground,
                    fontWeight: FontWeight.w700,
                    fontSize: 13,
                  ),
                ),
                if (eggs > 0)
                  Container(
                    width: 5,
                    height: 5,
                    decoration: BoxDecoration(
                      color: selected
                          ? const Color(0xFF2A2118)
                          : _DashboardPalette.success,
                      shape: BoxShape.circle,
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

// ── Live Inspection section ────────────────────────────────────────────────

String _friendlyInspectionStatus(String raw, bool ok) {
  final String low = raw.toLowerCase();
  if (low.contains('permission-denied')) {
    return ok
        ? 'Camera records on farm PC. Cloud Firestore sync needs rules (permission-denied).'
        : 'Firestore permission-denied — farm Live Inspection still works from the PC.';
  }
  if (ok) {
    return raw;
  }
  final String lower = raw.toLowerCase();
  if (lower.contains('waiting for esp32') ||
      lower.contains('farm pc is online') ||
      lower.contains('server running')) {
    return raw;
  }
  if (lower.contains('404')) {
    return 'Waiting for ESP32-CAM via Cloudflare tunnel.';
  }
  if (lower.contains('connection') ||
      lower.contains('timeout') ||
      lower.contains('failed host')) {
    return 'Can’t reach live inspection right now. Check the farm connection.';
  }
  return raw;
}

/// Live farm camera embedded inside Live Inspection (full width for demo/UI).
class _LiveCameraStream extends StatefulWidget {
  const _LiveCameraStream({
    required this.appState,
    this.pollSnapshots = false,
    this.expandWidth = false,
  });

  final AppState appState;

  /// Prefer true on hosted web — Cloudflare/QUIC cancels long /stream MJPEG.
  final bool pollSnapshots;

  /// When true, fill the Live Inspection card width (adviser/demo layout).
  final bool expandWidth;

  @override
  State<_LiveCameraStream> createState() => _LiveCameraStreamState();
}

class _LiveCameraStreamState extends State<_LiveCameraStream> {
  static const String _exposurePref = 'liveCamExposure';
  static const double _minExposure = 0.55;
  static const double _maxExposure = 1.60;

  double _exposure = 1.0;

  @override
  void initState() {
    super.initState();
    unawaited(
      SharedPreferences.getInstance()
          .then((SharedPreferences p) {
            final double saved = p.getDouble(_exposurePref) ?? 1.0;
            if (mounted && (saved - _exposure).abs() > 0.001) {
              setState(
                () => _exposure = saved.clamp(_minExposure, _maxExposure),
              );
            }
          })
          .catchError((_) {}),
    );
  }

  void _setExposure(double value) {
    final double v = value.clamp(_minExposure, _maxExposure);
    setState(() => _exposure = v);
    unawaited(
      SharedPreferences.getInstance()
          .then((SharedPreferences p) => p.setDouble(_exposurePref, v))
          .catchError((_) => false),
    );
  }

  @override
  Widget build(BuildContext context) {
    final bool live = widget.appState.liveInspectionConnected;
    final String base = widget.appState.liveInspectionBackendUrl;
    // Live video uses named tunnel direct — Worker 429 was blacking the feed.
    final String camBase = ApiConfig.isHostedHttpsWeb
        ? ApiConfig.liveCamBaseUrl
        : (base.isNotEmpty ? base : ApiConfig.liveCamBaseUrl);
    final String streamUrl = '$camBase/live.mjpeg';
    // Hosted Cloudflare tunnel buffers MJPEG badly (multi-second lag).
    // Always poll latest /live.jpg there; LAN can keep MJPEG.
    final bool usePoll = widget.pollSnapshots || ApiConfig.isHostedHttpsWeb;
    final double exposure = _exposure;
    final int lightPct = (exposure * 100).round();

    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        final double maxW = constraints.maxWidth.isFinite
            ? constraints.maxWidth
            : 640;
        final double camWidth = widget.expandWidth
            ? maxW.clamp(280.0, 1200.0).toDouble()
            : maxW.clamp(240.0, 640.0).toDouble();
        // Keep a real 4:3 frame — fixed short heights looked "collapsed".
        final double camHeight = (camWidth * 0.75).clamp(220.0, 480.0);
        return SizedBox(
          width: widget.expandWidth ? double.infinity : camWidth,
          child: Container(
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: Colors.transparent,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: _DashboardPalette.glassBorder),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Row(
                  children: <Widget>[
                    const Icon(
                      Icons.videocam_outlined,
                      size: 14,
                      color: _DashboardPalette.primary,
                    ),
                    const SizedBox(width: 6),
                    const Expanded(
                      child: Text(
                        'Live Camera',
                        style: TextStyle(
                          color: _DashboardPalette.foreground,
                          fontWeight: FontWeight.w700,
                          fontSize: 12,
                        ),
                      ),
                    ),
                    Text(
                      live
                          ? 'LIVE'
                          : (widget.appState.liveInspectionStatus
                                    .toLowerCase()
                                    .contains('devkit')
                                ? 'CAM OFF'
                                : 'OPEN'),
                      style: TextStyle(
                        color: live
                            ? _DashboardPalette.success
                            : _DashboardPalette.warning,
                        fontSize: 9,
                        fontWeight: FontWeight.w800,
                        letterSpacing: 0.8,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                // Clip + fixed size keeps HtmlElementView INSIDE the Flutter card
                // (web platform views otherwise paint outside / collapse to 0).
                ClipRRect(
                  borderRadius: BorderRadius.circular(8),
                  clipBehavior: Clip.hardEdge,
                  child: SizedBox(
                    height: camHeight,
                    width: double.infinity,
                    child: ColoredBox(
                      color: const Color(0xFF211A16),
                      // Stable key — do not remount on parent rebuilds (restarts stream = lag).
                      child: LiveCamMjpeg(
                        key: ValueKey<String>(
                          'live-cam|${usePoll ? 'jpg' : 'mjpeg'}|$camBase',
                        ),
                        streamUrl: streamUrl,
                        pollSnapshots: usePoll,
                        exposure: exposure,
                      ),
                    ),
                  ),
                ),
                const SizedBox(height: 4),
                // Phone-camera-style light control. Display-only: grading and
                // saved evidence still use untouched CAM frames.
                Row(
                  children: <Widget>[
                    Icon(
                      Icons.brightness_6_outlined,
                      size: 15,
                      color: _DashboardPalette.primary,
                    ),
                    const SizedBox(width: 6),
                    const Text(
                      'Light',
                      style: TextStyle(
                        color: _DashboardPalette.foreground,
                        fontSize: 10,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: SliderTheme(
                        data: SliderTheme.of(context).copyWith(
                          activeTrackColor: _DashboardPalette.primary,
                          thumbColor: _DashboardPalette.primary,
                          inactiveTrackColor: _DashboardPalette.glassBorder,
                          overlayColor: _DashboardPalette.primary.withValues(
                            alpha: 0.16,
                          ),
                          trackHeight: 3,
                          thumbShape: const RoundSliderThumbShape(
                            enabledThumbRadius: 7,
                          ),
                          overlayShape: const RoundSliderOverlayShape(
                            overlayRadius: 12,
                          ),
                        ),
                        child: Slider(
                          value: exposure,
                          min: _minExposure,
                          max: _maxExposure,
                          divisions: 21,
                          onChanged: _setExposure,
                        ),
                      ),
                    ),
                    SizedBox(
                      width: 38,
                      child: Text(
                        '$lightPct%',
                        textAlign: TextAlign.right,
                        style: const TextStyle(
                          color: _DashboardPalette.foreground,
                          fontSize: 10,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                    TextButton(
                      onPressed: (exposure - 1.0).abs() < 0.005
                          ? null
                          : () => _setExposure(1.0),
                      style: TextButton.styleFrom(
                        padding: const EdgeInsets.symmetric(horizontal: 6),
                        minimumSize: Size.zero,
                        tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                      ),
                      child: const Text(
                        'Reset',
                        style: TextStyle(fontSize: 10),
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

/// Main live-inspection panel on the dashboard.
/// Shows: system status bar, last result (Clean → pending weight → full
/// quality+grams+size), and the three egg-count totals.
class _LiveInspectionLedger extends StatelessWidget {
  const _LiveInspectionLedger({required this.appState});

  final AppState appState;

  @override
  Widget build(BuildContext context) {
    // Rebuild on every AppState notify. EggScaffold receives a pre-built body
    // Widget; Flutter skips updating identical body instances, so Live Egg
    // Records otherwise stayed stale until a full page refresh.
    return ListenableBuilder(
      listenable: appState,
      builder: (BuildContext context, Widget? _) {
        final String lab = appState.liveLastLabel.trim();
        final String low = lab.toLowerCase();
        final bool hasResult =
            appState.liveAwaitingWeight ||
            appState.liveScanning ||
            low.startsWith('scanning') ||
            (lab.isNotEmpty &&
                lab != 'N/A' &&
                low != 'empty model' &&
                low != 'egg' &&
                low != 'detecting') ||
            appState.detectionRecords.isNotEmpty;
        final bool ok = appState.liveInspectionConnected;
        final Color frame = ok
            ? const Color(0xFF3A302A)
            : _DashboardPalette.warning.withValues(alpha: 0.35);

        return Container(
          width: double.infinity,
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            color: Colors.transparent,
            borderRadius: BorderRadius.circular(18),
            border: Border.all(color: frame),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Row(
                children: <Widget>[
                  const Icon(
                    Icons.videocam_outlined,
                    size: 18,
                    color: _DashboardPalette.primary,
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      'Live Inspection',
                      style: Theme.of(context).textTheme.titleMedium?.copyWith(
                        color: _DashboardPalette.foreground,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                  ),
                  TextButton.icon(
                    onPressed: () async {
                      final bool? ok = await showDialog<bool>(
                        context: context,
                        builder: (BuildContext ctx) => AlertDialog(
                          title: const Text('Reset today\'s records?'),
                          content: const Text(
                            'This clears Good / Cracked counts for today '
                            'in the app and deletes today\'s eggs from Firebase.',
                          ),
                          actions: <Widget>[
                            TextButton(
                              onPressed: () => Navigator.pop(ctx, false),
                              child: const Text('Cancel'),
                            ),
                            FilledButton(
                              onPressed: () => Navigator.pop(ctx, true),
                              child: const Text('Reset'),
                            ),
                          ],
                        ),
                      );
                      if (ok == true) {
                        final bool farmOk = await appState.resetCounters();
                        if (context.mounted) {
                          ScaffoldMessenger.of(context).showSnackBar(
                            SnackBar(
                              content: Text(
                                farmOk
                                    ? 'Today\'s inspection records were reset.'
                                    : 'Cleared on this device. Farm reset may still be syncing — check you are signed in as admin.',
                              ),
                            ),
                          );
                        }
                      }
                    },
                    icon: const Icon(Icons.refresh_rounded, size: 16),
                    label: const Text('Reset'),
                    style: TextButton.styleFrom(
                      foregroundColor: _DashboardPalette.warning,
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 12),
              _InspectionSystemStatus(appState: appState),
              const SizedBox(height: 12),
              // Capstone demo: live stream must sit INSIDE this UI panel.
              _LiveCameraStream(
                appState: appState,
                pollSnapshots: false,
                expandWidth: true,
              ),
              const SizedBox(height: 12),
              _EggCountRow(appState: appState),
              const SizedBox(height: 12),
              _EggResultCard(appState: appState, hasResult: hasResult),
              const SizedBox(height: 12),
              _IotReadingsPanel(appState: appState),
            ],
          ),
        );
      },
    );
  }
}

// ── System status bar ──────────────────────────────────────────────────────

class _InspectionSystemStatus extends StatelessWidget {
  const _InspectionSystemStatus({required this.appState});

  final AppState appState;

  @override
  Widget build(BuildContext context) {
    final bool live = appState.liveInspectionConnected;
    final bool farmUp = appState.backendReachable;
    final bool awaitingScale = appState.liveAwaitingWeight;
    final Color dot = live
        ? _DashboardPalette.success
        : _DashboardPalette.warning;
    // "IoT offline" was misleading — farm/metrics can be up while CAM frames lag.
    final String title = live
        ? 'Inspection System Running'
        : awaitingScale && farmUp
        ? 'System open — waiting for scale weight'
        : farmUp
        ? 'System open — waiting for camera frames'
        : 'System open — farm PC offline';
    final String badge = live ? 'LIVE' : 'OPEN';

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
      decoration: BoxDecoration(
        color: dot.withValues(alpha: 0.10),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: dot.withValues(alpha: 0.35)),
      ),
      child: Row(
        children: <Widget>[
          _PulsingDot(color: dot, active: live || farmUp),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  title,
                  style: TextStyle(
                    color: dot,
                    fontWeight: FontWeight.w700,
                    fontSize: 13,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  _friendlyInspectionStatus(
                    appState.liveInspectionStatus,
                    live,
                  ),
                  style: const TextStyle(
                    color: _DashboardPalette.mutedForeground,
                    fontSize: 12,
                  ),
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                ),
              ],
            ),
          ),
          const SizedBox(width: 8),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
            decoration: BoxDecoration(
              color: dot.withValues(alpha: 0.18),
              borderRadius: BorderRadius.circular(6),
            ),
            child: Text(
              badge,
              style: TextStyle(
                color: dot,
                fontSize: 10,
                fontWeight: FontWeight.w800,
                letterSpacing: 1.2,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

// ── Camera → quality → weighing → full result card ─────────────────────────

/// Clean path: quality first (weight pending), then grams+size after /weight.
/// Reject path: quality only (no scale).
class _EggResultCard extends StatelessWidget {
  const _EggResultCard({required this.appState, required this.hasResult});

  final AppState appState;
  final bool hasResult;

  Color _qualityColor(String label) {
    final String s = label.toLowerCase();
    if (s.startsWith('scanning') || s.contains('detect')) {
      return const Color(0xFF64B5F6);
    }
    if (s.contains('crack') || s.contains('broken')) {
      return _DashboardPalette.warning;
    }
    if (s.contains('dirty') || s.contains('soil') || s.contains('stain')) {
      return _DashboardPalette.danger;
    }
    if (s.contains('no crack') ||
        s.contains('clean') ||
        s.contains('good') ||
        s.contains('ok')) {
      return _DashboardPalette.success;
    }
    return _DashboardPalette.primary;
  }

  String _qualityShort(String label) {
    final String s = label.toLowerCase();
    if (s.startsWith('scanning') || s.contains('detect')) {
      if (appState.liveScanning && appState.liveScanTotal > 0) {
        final double done = (appState.liveScanTotal - appState.liveScanLeft)
            .clamp(0.0, appState.liveScanTotal)
            .toDouble();
        return 'Scanning ${done.toStringAsFixed(1)}/${appState.liveScanTotal.toStringAsFixed(0)}s';
      }
      return 'Scanning…';
    }
    if (s.contains('crack') || s.contains('broken')) return 'Cracked';
    if (s.contains('dirty') || s.contains('soil') || s.contains('stain')) {
      return 'Dirty';
    }
    if (s.contains('no crack') ||
        s.contains('clean') ||
        s.contains('good') ||
        s.contains('ok')) {
      return 'Clean';
    }
    return label;
  }

  @override
  Widget build(BuildContext context) {
    if (!hasResult) {
      return Container(
        width: double.infinity,
        padding: const EdgeInsets.symmetric(vertical: 16, horizontal: 16),
        decoration: BoxDecoration(
          color: Colors.transparent,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: _DashboardPalette.glassBorder),
        ),
        child: const Row(
          children: <Widget>[
            Icon(
              Icons.egg_outlined,
              size: 28,
              color: _DashboardPalette.mutedForeground,
            ),
            SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    'Waiting for the first egg',
                    style: TextStyle(
                      color: _DashboardPalette.foreground,
                      fontSize: 13,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  SizedBox(height: 2),
                  Text(
                    'Camera → Clean → weigh → full result in UI.',
                    style: TextStyle(
                      color: _DashboardPalette.mutedForeground,
                      fontSize: 12,
                      height: 1.35,
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      );
    }

    String displayLabel = appState.liveLastLabel;
    if ((displayLabel.isEmpty ||
            displayLabel == 'N/A' ||
            displayLabel.toLowerCase() == 'empty model') &&
        appState.detectionRecords.isNotEmpty) {
      displayLabel = appState.detectionRecords.first.label;
    }
    final Color qColor = _qualityColor(displayLabel);
    final String qShort = _qualityShort(displayLabel);
    final bool scanningNow =
        appState.liveScanning || qShort.toLowerCase().startsWith('scanning');
    final double conf = appState.liveLastConfidence;
    final double grams = appState.liveLastWeightGrams;
    // Grams win over a sticky awaiting flag so FULL RESULT always shows.
    final bool hasWeight = !scanningNow && grams >= 5.0;
    final bool awaiting =
        !scanningNow && !hasWeight && appState.liveAwaitingWeight;
    final bool isReject =
        !scanningNow &&
        !hasWeight &&
        (qShort == 'Cracked' ||
            qShort == 'Dirty' ||
            ((appState.liveLastIsReject ||
                    appState.liveLastMeasurementStatus == 'reject') &&
                qShort != 'Clean' &&
                !qShort.toLowerCase().startsWith('scanning') &&
                displayLabel != 'N/A' &&
                displayLabel.isNotEmpty));
    // Clean only waits for pad grams — never Crack/Dirty.
    final bool waitingClean =
        !scanningNow && !hasWeight && !isReject && awaiting;
    final String sizeLabel = appState.liveLastSizeClass.label;
    final String title = scanningNow
        ? 'Camera quality scan'
        : waitingClean
        ? 'Clean recorded — weighing'
        : hasWeight
        ? 'Full egg result'
        : isReject
        ? 'Reject result'
        : 'Last quality result';
    final String weightMain = scanningNow
        ? '—'
        : waitingClean
        ? 'Pending'
        : hasWeight
        ? '${grams.toStringAsFixed(1)} g'
        : isReject
        ? 'Reject'
        : 'No weight';
    final String weightSub = scanningNow
        ? 'Scan in progress'
        : waitingClean
        ? 'Waiting for load cell'
        : hasWeight
        ? sizeLabel
        : isReject
        ? 'Dirty/Crack — no weighing'
        : 'Incomplete — scale never reported';
    final Color wColor = waitingClean
        ? const Color(0xFFC4A574)
        : hasWeight
        ? _DashboardPalette.success
        : isReject
        ? _DashboardPalette.danger
        : _DashboardPalette.mutedForeground;

    return Container(
      width: double.infinity,
      decoration: BoxDecoration(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: _DashboardPalette.glassBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Padding(
            padding: const EdgeInsets.fromLTRB(18, 16, 18, 0),
            child: Row(
              children: <Widget>[
                const Icon(
                  Icons.egg_alt_rounded,
                  size: 16,
                  color: _DashboardPalette.primary,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    title,
                    style: const TextStyle(
                      color: _DashboardPalette.foreground,
                      fontWeight: FontWeight.w700,
                      fontSize: 13,
                    ),
                  ),
                ),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 9,
                    vertical: 3,
                  ),
                  decoration: BoxDecoration(
                    color: qColor.withValues(alpha: 0.15),
                    borderRadius: BorderRadius.circular(20),
                    border: Border.all(color: qColor.withValues(alpha: 0.4)),
                  ),
                  child: Text(
                    conf >= 1.0
                        ? '${conf.toStringAsFixed(1)}% conf.'
                        : (hasWeight ? 'COMPLETE' : 'RECORDED'),
                    style: TextStyle(
                      color: qColor,
                      fontSize: 11,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 14),
          const Divider(height: 1, color: _DashboardPalette.glassBorder),
          const SizedBox(height: 14),
          Padding(
            padding: const EdgeInsets.fromLTRB(18, 0, 18, 18),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Expanded(
                  child: _ResultHalf(
                    topLabel: 'QUALITY',
                    mainText: qShort,
                    subText: displayLabel,
                    accentColor: qColor,
                    badgeText: qShort.toUpperCase(),
                    icon: qShort == 'Clean'
                        ? Icons.check_circle_rounded
                        : qShort == 'Cracked'
                        ? Icons.warning_rounded
                        : qShort.toLowerCase().startsWith('scanning')
                        ? Icons.radar_rounded
                        : Icons.do_not_disturb_on_rounded,
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: _ResultHalf(
                    topLabel: 'WEIGHT',
                    mainText: weightMain,
                    subText: weightSub,
                    accentColor: wColor,
                    badgeText: waitingClean
                        ? 'PENDING'
                        : hasWeight
                        ? sizeLabel.toUpperCase()
                        : isReject
                        ? 'REJECT'
                        : '—',
                    icon: waitingClean
                        ? Icons.hourglass_top_rounded
                        : hasWeight
                        ? Icons.scale_rounded
                        : isReject
                        ? Icons.block_rounded
                        : Icons.remove_circle_outline_rounded,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// One half of the quality/size result card.
class _ResultHalf extends StatelessWidget {
  const _ResultHalf({
    required this.topLabel,
    required this.mainText,
    required this.subText,
    required this.accentColor,
    required this.badgeText,
    required this.icon,
  });

  final String topLabel;
  final String mainText;
  final String subText;
  final Color accentColor;
  final String badgeText;
  final IconData icon;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        // Section micro-label
        Text(
          topLabel,
          style: const TextStyle(
            color: _DashboardPalette.mutedForeground,
            fontSize: 10,
            fontWeight: FontWeight.w700,
            letterSpacing: 1.1,
          ),
        ),
        const SizedBox(height: 8),
        Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: <Widget>[
            Icon(icon, size: 18, color: accentColor),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                mainText,
                style: TextStyle(
                  color: accentColor,
                  fontSize: 22,
                  fontWeight: FontWeight.w800,
                  height: 1.1,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 6),
        // Badge chip
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
          decoration: BoxDecoration(
            color: accentColor.withValues(alpha: 0.14),
            borderRadius: BorderRadius.circular(6),
            border: Border.all(color: accentColor.withValues(alpha: 0.4)),
          ),
          child: Text(
            badgeText,
            style: TextStyle(
              color: accentColor,
              fontSize: 10,
              fontWeight: FontWeight.w800,
              letterSpacing: 0.8,
            ),
          ),
        ),
        const SizedBox(height: 6),
        Text(
          subText,
          style: const TextStyle(
            color: _DashboardPalette.mutedForeground,
            fontSize: 11,
          ),
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
        ),
      ],
    );
  }
}

// ── Egg count totals row ───────────────────────────────────────────────────

class _EggCountRow extends StatelessWidget {
  const _EggCountRow({required this.appState});

  final AppState appState;

  @override
  Widget build(BuildContext context) {
    // Prefer live metrics, but never show 0 when TODAY's board has eggs.
    // Multi-day history must not inflate Good/Dirty/Cracked.
    int good = appState.liveGoodEggs;
    int cracked = appState.liveCrackedEggs;
    int dirty = appState.liveDirtyEggs;
    final String today = _dashboardDay(
      DateTime.now(),
    ).toIso8601String().substring(0, 10);
    int boardGood = 0;
    int boardCrack = 0;
    int boardDirty = 0;
    for (final DetectionRecord row in appState.detectionRecords) {
      final DateTime? parsed = DateTime.tryParse(row.timestamp);
      if (parsed == null) {
        continue;
      }
      final String day = _dashboardDay(
        parsed,
      ).toIso8601String().substring(0, 10);
      if (day != today) {
        continue;
      }
      final String cat = row.category.toLowerCase();
      final String lab = row.label.toLowerCase();
      final bool isCrack =
          cat == 'crackedeggs' ||
          (lab.contains('crack') && !lab.contains('no crack'));
      final bool isDirty =
          !isCrack &&
          (cat == 'dirtyeggs' ||
              lab.contains('dirty') ||
              lab.contains('soil') ||
              lab.contains('stain'));
      if (isCrack) {
        boardCrack += 1;
      } else if (isDirty) {
        boardDirty += 1;
      } else {
        boardGood += 1;
      }
    }
    if (boardGood > good) {
      good = boardGood;
    }
    if (boardCrack > cracked) {
      cracked = boardCrack;
    }
    if (boardDirty > dirty) {
      dirty = boardDirty;
    }
    return Row(
      children: <Widget>[
        Expanded(
          child: _CountTile(
            label: 'Good',
            value: good,
            icon: Icons.check_circle_outline_rounded,
            accent: _DashboardPalette.success,
          ),
        ),
        const SizedBox(width: 10),
        Expanded(
          child: _CountTile(
            label: 'Dirty',
            value: dirty,
            icon: Icons.spa_outlined,
            accent: _DashboardPalette.danger,
          ),
        ),
        const SizedBox(width: 10),
        Expanded(
          child: _CountTile(
            label: 'Cracked',
            value: cracked,
            icon: Icons.warning_amber_rounded,
            accent: _DashboardPalette.warning,
          ),
        ),
      ],
    );
  }
}

class _IotReadingsPanel extends StatelessWidget {
  const _IotReadingsPanel({required this.appState});

  final AppState appState;

  @override
  Widget build(BuildContext context) {
    final List<IotEggReading> readings = appState.iotReadings;
    final List<DetectionRecord> farmRecs = appState.detectionRecords;
    final bool firestoreDenied = appState.liveInspectionStatus
        .toLowerCase()
        .contains('permission-denied');
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: _DashboardPalette.glassBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const Text(
            'LIVE EGG RECORDS',
            style: TextStyle(
              color: _DashboardPalette.mutedForeground,
              fontSize: 10,
              fontWeight: FontWeight.w700,
              letterSpacing: 1.1,
            ),
          ),
          const SizedBox(height: 6),
          Text(
            firestoreDenied
                ? 'Farm PC records below. Firestore cloud sync blocked (permissions) — local pending still shown.'
                : 'Camera Clean/Crack records appear here immediately; weight fills when the pad reports grams.',
            style: TextStyle(
              color: firestoreDenied
                  ? const Color(0xFFE8A838)
                  : const Color(0xFFC4A574),
              fontSize: 11,
            ),
          ),
          const SizedBox(height: 10),
          if (readings.isEmpty && farmRecs.isEmpty)
            const Text(
              'No egg records yet. When the camera says Clean, a pending (no weight) row appears here.',
              style: TextStyle(color: _DashboardPalette.mutedForeground),
            )
          else ...<Widget>[
            if (farmRecs.isNotEmpty)
              ...farmRecs.take(8).map((DetectionRecord rec) {
                final String quality = _farmRecordQuality(rec);
                final Color accent = _iotQualityColor(quality);
                // Clean: pending until grams. Reject: quality-only.
                // Finalized Clean without grams: incomplete (never fake full).
                final bool pending = rec.isPendingWeight;
                final bool rejectDone =
                    rec.isRejectQuality && !pending && rec.weightGrams < 5.0;
                final bool incomplete = rec.isIncompleteClean;
                final bool showSize =
                    !pending && rec.weightGrams >= 5.0 && rec.hasSellableSize;
                final String sizeText = showSize
                    ? AppState.normalizeSellableSize(
                        rec.sizeClassRaw.isNotEmpty
                            ? rec.sizeClassRaw
                            : rec.sizeClass.label,
                      )
                    : '';
                return Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Icon(Icons.egg, color: accent, size: 22),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: <Widget>[
                            Text.rich(
                              TextSpan(
                                children: <InlineSpan>[
                                  TextSpan(
                                    text: quality.toUpperCase(),
                                    style: TextStyle(
                                      color: accent,
                                      fontWeight: FontWeight.w800,
                                    ),
                                  ),
                                  TextSpan(
                                    text: pending
                                        ? '  •  weight pending'
                                        : rejectDone
                                        ? '  •  Reject'
                                        : incomplete
                                        ? '  •  no weight'
                                        : '  •  ${rec.weightGrams.toStringAsFixed(1)} g',
                                    style: TextStyle(
                                      color: pending
                                          ? const Color(0xFFC4A574)
                                          : _DashboardPalette.foreground,
                                      fontWeight: FontWeight.w700,
                                    ),
                                  ),
                                  if (showSize)
                                    TextSpan(
                                      text: '  •  $sizeText',
                                      style: const TextStyle(
                                        color:
                                            _DashboardPalette.mutedForeground,
                                      ),
                                    ),
                                ],
                              ),
                            ),
                            Text(
                              pending
                                  ? 'Clean recorded — waiting for weight'
                                  : rejectDone
                                  ? 'Reject — Dirty/Crack (no weighing)'
                                  : incomplete
                                  ? 'Incomplete — scale never reported'
                                  : 'Full result',
                              style: TextStyle(
                                color: pending
                                    ? const Color(0xFF81C784)
                                    : _DashboardPalette.mutedForeground,
                                fontSize: 10,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ],
                        ),
                      ),
                      Text(
                        rec.timestamp.length >= 8
                            ? rec.timestamp.substring(rec.timestamp.length - 8)
                            : rec.timestamp,
                        style: const TextStyle(
                          color: _DashboardPalette.mutedForeground,
                          fontSize: 11,
                        ),
                      ),
                    ],
                  ),
                );
              })
            else
              ...readings.take(8).map((IotEggReading reading) {
                final String quality = reading.displayGrade;
                final Color accent = _iotQualityColor(quality);
                final String qLow = quality.toLowerCase();
                final bool isReject =
                    qLow.contains('crack') ||
                    qLow.contains('dirt') ||
                    qLow.contains('soil') ||
                    qLow.contains('stain');
                final bool noGrams = reading.weightGrams < 5.0;
                final bool pending =
                    noGrams &&
                    !isReject &&
                    reading.sizeClass.toLowerCase() == 'pending';
                final bool rejectDone = noGrams && isReject;
                final bool incomplete = noGrams && !pending && !rejectDone;
                final bool showSize =
                    !noGrams &&
                    reading.sizeClass.isNotEmpty &&
                    reading.sizeClass.toLowerCase() != 'pending' &&
                    reading.sizeClass.toLowerCase() != 'n/a';
                return Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Icon(Icons.egg, color: accent, size: 22),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: <Widget>[
                            Text.rich(
                              TextSpan(
                                children: <InlineSpan>[
                                  TextSpan(
                                    text: quality.toUpperCase(),
                                    style: TextStyle(
                                      color: accent,
                                      fontWeight: FontWeight.w800,
                                    ),
                                  ),
                                  TextSpan(
                                    text: pending
                                        ? '  •  weight pending'
                                        : rejectDone
                                        ? '  •  Reject'
                                        : incomplete
                                        ? '  •  no weight'
                                        : '  •  ${reading.weightGrams.toStringAsFixed(1)} g',
                                    style: TextStyle(
                                      color: pending
                                          ? const Color(0xFFC4A574)
                                          : _DashboardPalette.foreground,
                                      fontWeight: FontWeight.w700,
                                    ),
                                  ),
                                  if (showSize)
                                    TextSpan(
                                      text: '  •  ${reading.sizeClass}',
                                      style: const TextStyle(
                                        color:
                                            _DashboardPalette.mutedForeground,
                                      ),
                                    ),
                                ],
                              ),
                            ),
                            if (reading.isSimulated || reading.isUncalibrated)
                              Text(
                                reading.measurementBanner,
                                style: TextStyle(
                                  color: reading.isSimulated
                                      ? const Color(0xFFE8A838)
                                      : const Color(0xFFC4A574),
                                  fontSize: 10,
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                          ],
                        ),
                      ),
                      Text(
                        _formatIotTime(reading.createdAt),
                        style: const TextStyle(
                          color: _DashboardPalette.mutedForeground,
                          fontSize: 11,
                        ),
                      ),
                    ],
                  ),
                );
              }),
          ],
        ],
      ),
    );
  }
}

String _farmRecordQuality(DetectionRecord rec) {
  final String s = '${rec.label} ${rec.category}'.toLowerCase();
  if (s.contains('crack') || s.contains('broken')) return 'Cracked';
  if (s.contains('dirty') ||
      s.contains('soil') ||
      s.contains('stain') ||
      s.contains('dirtyeggs')) {
    return 'Dirty';
  }
  if (s.contains('clean') ||
      s.contains('good') ||
      s.contains('no crack') ||
      s.contains('goodeggs')) {
    return 'Good';
  }
  return rec.label.isNotEmpty ? rec.label : 'Egg';
}

String _formatIotTime(DateTime time) {
  final DateTime local = time.toLocal();
  String two(int n) => n.toString().padLeft(2, '0');
  return '${two(local.hour)}:${two(local.minute)}:${two(local.second)}';
}

Color _iotQualityColor(String quality) {
  switch (quality.toLowerCase()) {
    case 'good':
      return _DashboardPalette.success;
    case 'cracked':
      return _DashboardPalette.warning;
    case 'dirty':
      return _DashboardPalette.danger;
    default:
      return const Color(0xFFE4A11B);
  }
}

class _CountTile extends StatelessWidget {
  const _CountTile({
    required this.label,
    required this.value,
    required this.icon,
    required this.accent,
  });

  final String label;
  final int value;
  final IconData icon;
  final Color accent;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
      decoration: BoxDecoration(
        color: accent.withValues(alpha: 0.10),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: accent.withValues(alpha: 0.35)),
      ),
      child: Row(
        children: <Widget>[
          Icon(icon, size: 18, color: accent),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  value.toString(),
                  style: TextStyle(
                    color: accent,
                    fontSize: 22,
                    fontWeight: FontWeight.w800,
                    height: 1.0,
                  ),
                ),
                Text(
                  label,
                  style: const TextStyle(
                    color: _DashboardPalette.mutedForeground,
                    fontSize: 11,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

// ── Pulsing dot ────────────────────────────────────────────────────────────

/// Small dot that pulses when active.
class _PulsingDot extends StatefulWidget {
  const _PulsingDot({required this.color, required this.active});

  final Color color;
  final bool active;

  @override
  State<_PulsingDot> createState() => _PulsingDotState();
}

class _PulsingDotState extends State<_PulsingDot>
    with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl;
  late final Animation<double> _fade;

  @override
  void initState() {
    super.initState();
    _ctrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 900),
    );
    _fade = Tween<double>(
      begin: 0.3,
      end: 1.0,
    ).animate(CurvedAnimation(parent: _ctrl, curve: Curves.easeInOut));
    if (widget.active) {
      _ctrl.repeat(reverse: true);
    }
  }

  @override
  void didUpdateWidget(_PulsingDot old) {
    super.didUpdateWidget(old);
    if (widget.active && !_ctrl.isAnimating) {
      _ctrl.repeat(reverse: true);
    } else if (!widget.active && _ctrl.isAnimating) {
      _ctrl.stop();
      _ctrl.value = 1.0;
    }
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return FadeTransition(
      opacity: _fade,
      child: Container(
        width: 10,
        height: 10,
        decoration: BoxDecoration(shape: BoxShape.circle, color: widget.color),
      ),
    );
  }
}

class _WorkerNotificationTile extends StatelessWidget {
  const _WorkerNotificationTile({
    required this.notification,
    this.onTap,
    this.onDismiss,
  });

  final WorkerNotification notification;
  final VoidCallback? onTap;
  final VoidCallback? onDismiss;

  IconData get _icon {
    // Use icons already referenced elsewhere so Flutter web icon
    // tree-shaking does not strip the glyphs (blank colored squares).
    switch (notification.type) {
      case WorkerNotificationType.warning:
        return Icons.warning_amber_rounded;
      case WorkerNotificationType.success:
        return Icons.check_circle_outline_rounded;
      case WorkerNotificationType.info:
        return Icons.info_outline_rounded;
    }
  }

  Color get _cardFill {
    switch (notification.type) {
      case WorkerNotificationType.warning:
        return const Color(0xFF2A1C12);
      case WorkerNotificationType.success:
        return const Color(0xFF14241A);
      case WorkerNotificationType.info:
        return const Color(0xFF162028);
    }
  }

  Color get _accent {
    switch (notification.type) {
      case WorkerNotificationType.warning:
        return const Color(0xFFE08A2E);
      case WorkerNotificationType.success:
        return const Color(0xFF3CB371);
      case WorkerNotificationType.info:
        return const Color(0xFF4A90D9);
    }
  }

  @override
  Widget build(BuildContext context) {
    final Color accent = _accent;
    final bool unread = !notification.read;
    return Material(
      color: Colors.transparent,
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(14),
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 220),
          padding: const EdgeInsets.fromLTRB(10, 10, 6, 10),
          decoration: BoxDecoration(
            color: unread ? _cardFill : const Color(0xFF201A16),
            borderRadius: BorderRadius.circular(14),
            border: Border.all(
              color: unread
                  ? accent.withValues(alpha: 0.28)
                  : const Color(0xFF332A24),
            ),
          ),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Container(
                width: 38,
                height: 38,
                decoration: BoxDecoration(
                  color: accent,
                  borderRadius: BorderRadius.circular(10),
                ),
                alignment: Alignment.center,
                child: Icon(_icon, color: Colors.white, size: 20),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Row(
                      children: <Widget>[
                        Flexible(
                          child: Text(
                            notification.title,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              color: _DashboardPalette.foreground,
                              fontSize: 13,
                              fontWeight: FontWeight.w800,
                            ),
                          ),
                        ),
                        if (unread) ...<Widget>[
                          const SizedBox(width: 6),
                          Container(
                            width: 7,
                            height: 7,
                            decoration: BoxDecoration(
                              color: _DashboardPalette.primary,
                              shape: BoxShape.circle,
                            ),
                          ),
                        ],
                        const SizedBox(width: 8),
                        Text(
                          _formatNotificationAge(notification.createdAt),
                          style: const TextStyle(
                            color: _DashboardPalette.mutedForeground,
                            fontSize: 11,
                            fontWeight: FontWeight.w500,
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 4),
                    Text(
                      notification.message,
                      style: TextStyle(
                        color: unread
                            ? const Color(0xFFC9B8A2)
                            : _DashboardPalette.mutedForeground,
                        fontSize: 12.5,
                        height: 1.35,
                        fontWeight: FontWeight.w500,
                      ),
                    ),
                    if (notification.route.isNotEmpty) ...<Widget>[
                      const SizedBox(height: 6),
                      Text(
                        '${notification.actionLabel} →',
                        style: TextStyle(
                          color: accent,
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ],
                  ],
                ),
              ),
              IconButton(
                onPressed: onDismiss,
                tooltip: 'Mark read',
                visualDensity: VisualDensity.compact,
                padding: EdgeInsets.zero,
                constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
                icon: const Icon(
                  Icons.close_rounded,
                  size: 16,
                  color: _DashboardPalette.mutedForeground,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _ModulePageHeader extends StatelessWidget {
  const _ModulePageHeader({
    required this.icon,
    required this.title,
    required this.subtitle,
    this.actions,
  });

  final IconData icon;
  final String title;
  final String subtitle;
  final List<Widget>? actions;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: <Widget>[
        Container(
          width: 48,
          height: 48,
          decoration: BoxDecoration(
            color: _DashboardPalette.primary.withValues(alpha: 0.12),
            borderRadius: BorderRadius.circular(16),
          ),
          child: Icon(icon, color: _DashboardPalette.primary),
        ),
        const SizedBox(width: 14),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                title,
                style: Theme.of(context).textTheme.headlineSmall?.copyWith(
                  color: _DashboardPalette.foreground,
                  fontWeight: FontWeight.w800,
                  letterSpacing: 1.2,
                ),
              ),
              if (subtitle.trim().isNotEmpty) ...<Widget>[
                const SizedBox(height: 4),
                Text(
                  subtitle,
                  style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                    color: _DashboardPalette.mutedForeground,
                  ),
                ),
              ],
            ],
          ),
        ),
        if (actions != null) ...actions!,
      ],
    );
  }
}

class _GlassSection extends StatelessWidget {
  const _GlassSection({
    required this.title,
    required this.child,
    this.titleIcon,
    this.trailing,
  });

  final String title;
  final Widget child;
  final IconData? titleIcon;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: _DashboardPalette.glassBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              if (titleIcon != null) ...<Widget>[
                Icon(titleIcon, color: _DashboardPalette.primary, size: 16),
                const SizedBox(width: 6),
              ],
              Expanded(
                child: Text(
                  title,
                  style: const TextStyle(
                    color: Color(0xFFC59E6C),
                    fontSize: 13,
                    fontWeight: FontWeight.w700,
                    letterSpacing: 0.6,
                  ),
                ),
              ),
              ?trailing,
            ],
          ),
          const SizedBox(height: 12),
          child,
        ],
      ),
    );
  }
}

class _GradientProgressBar extends StatelessWidget {
  const _GradientProgressBar({required this.value});

  final double value;

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: 8,
      child: Stack(
        children: <Widget>[
          Container(
            decoration: BoxDecoration(
              color: const Color(0xFF2C2420),
              borderRadius: BorderRadius.circular(4),
            ),
          ),
          FractionallySizedBox(
            widthFactor: value.clamp(0.0, 1.0),
            child: Container(
              decoration: BoxDecoration(
                gradient: const LinearGradient(
                  colors: <Color>[Color(0xFFEFB73E), Color(0xFF3DBA6A)],
                ),
                borderRadius: BorderRadius.circular(4),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

double _chartAxisMax(List<_SeriesPoint> data) {
  double maxVal = 0;
  for (final _SeriesPoint point in data) {
    if (point.value > maxVal) {
      maxVal = point.value;
    }
  }
  if (maxVal <= 0) {
    return 4;
  }
  final int top = (maxVal * 1.2).ceil();
  final int step = (top / 4).ceil().clamp(1, 1000000);
  return (step * 4).toDouble();
}

const List<String> _fullWeekDayLabels = <String>[
  'Monday',
  'Tuesday',
  'Wednesday',
  'Thursday',
  'Friday',
  'Saturday',
  'Sunday',
];

class _DayHarvestCallout extends StatelessWidget {
  const _DayHarvestCallout({
    required this.day,
    required this.total,
    required this.good,
    required this.dirty,
    required this.cracked,
  });

  final String day;
  final int total;
  final int good;
  final int dirty;
  final int cracked;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Text(
          day,
          style: const TextStyle(
            color: Color(0xFFF6F1E7),
            fontWeight: FontWeight.w800,
            fontSize: 16,
          ),
        ),
        const SizedBox(height: 6),
        Text(
          'Total Eggs: $total',
          style: const TextStyle(
            color: Color(0xFFEFB73E),
            fontWeight: FontWeight.w700,
            fontSize: 14,
          ),
        ),
        const Padding(
          padding: EdgeInsets.symmetric(vertical: 8),
          child: Divider(color: Color(0xFFEFB73E), height: 1, thickness: 1),
        ),
        const Text(
          'Egg Breakdown',
          style: TextStyle(
            color: Color(0xFFB4A79A),
            fontWeight: FontWeight.w600,
            fontSize: 13,
          ),
        ),
        const SizedBox(height: 8),
        _DayHarvestCount(label: 'Good Eggs', value: good),
        const SizedBox(height: 6),
        _DayHarvestCount(label: 'Dirty Eggs', value: dirty),
        const SizedBox(height: 6),
        _DayHarvestCount(label: 'Cracked Eggs', value: cracked),
      ],
    );
  }
}

class _DayHarvestCount extends StatelessWidget {
  const _DayHarvestCount({required this.label, required this.value});

  final String label;
  final int value;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: <Widget>[
        Expanded(
          child: Text(
            label,
            style: const TextStyle(
              color: Color(0xFFEFB73E),
              fontWeight: FontWeight.w700,
              fontSize: 13,
            ),
          ),
        ),
        Text(
          '$value',
          style: const TextStyle(
            color: Color(0xFFF6F1E7),
            fontWeight: FontWeight.w700,
            fontSize: 13,
          ),
        ),
      ],
    );
  }
}

class _SimpleLineChart extends StatelessWidget {
  const _SimpleLineChart({
    required this.data,
    this.selectedIndex,
    this.onSelect,
    this.showAxis = false,
    this.showPointValues = true,
    this.calloutLines,
    this.callout,
  });

  final List<_SeriesPoint> data;
  final int? selectedIndex;
  final ValueChanged<int>? onSelect;
  final bool showAxis;
  final bool showPointValues;
  final List<String>? calloutLines;
  final Widget? callout;

  int _indexAt(double dx, double width) {
    if (data.length <= 1 || width <= 0) {
      return 0;
    }
    final double slot = width / (data.length - 1);
    return (dx / slot).round().clamp(0, data.length - 1);
  }

  @override
  Widget build(BuildContext context) {
    if (data.isEmpty) {
      return const SizedBox(
        height: 120,
        child: Center(
          child: Text(
            'No chart data yet',
            style: TextStyle(color: _DashboardPalette.mutedForeground),
          ),
        ),
      );
    }
    final bool detailed =
        showAxis &&
        (callout != null || (calloutLines != null && calloutLines!.isNotEmpty));
    final double tipWidth = callout != null
        ? (MediaQuery.sizeOf(context).width < EggBreakpoints.compact
              ? 200.0
              : 250.0)
        : 148;
    final double tipHeight = callout != null ? 196 : 118;
    return SizedBox(
      height: detailed ? (callout != null ? 300 : 236) : 210,
      child: Column(
        children: <Widget>[
          Expanded(
            child: LayoutBuilder(
              builder: (BuildContext context, BoxConstraints constraints) {
                const double axisWidth = 36;
                final double plotWidth = showAxis
                    ? (constraints.maxWidth - axisWidth).clamp(
                        1,
                        constraints.maxWidth,
                      )
                    : constraints.maxWidth;
                final double axisMax = showAxis ? _chartAxisMax(data) : 0;
                final int index = (selectedIndex ?? 0).clamp(
                  0,
                  data.length - 1,
                );
                final double slot = data.length <= 1
                    ? plotWidth
                    : plotWidth / (data.length - 1);
                final double x = index * slot;
                final double ratio = axisMax > 0
                    ? data[index].value / axisMax
                    : 0;
                final double y =
                    constraints.maxHeight -
                    (ratio * (constraints.maxHeight - 16)) -
                    8;
                double tipLeft = (showAxis ? axisWidth : 0) + x + 14;
                if (tipLeft + tipWidth > constraints.maxWidth - 2) {
                  tipLeft = (showAxis ? axisWidth : 0) + x - tipWidth - 14;
                }
                if (tipLeft < (showAxis ? axisWidth : 0)) {
                  tipLeft = showAxis ? axisWidth : 0;
                }
                double tipTop = y - 36;
                if (tipTop < 2) {
                  tipTop = 2;
                }
                if (tipTop + tipHeight > constraints.maxHeight - 2) {
                  tipTop = constraints.maxHeight - tipHeight - 2;
                }
                return Stack(
                  children: <Widget>[
                    Row(
                      children: <Widget>[
                        if (showAxis)
                          SizedBox(
                            width: axisWidth,
                            child: Column(
                              mainAxisAlignment: MainAxisAlignment.spaceBetween,
                              crossAxisAlignment: CrossAxisAlignment.end,
                              children: <Widget>[
                                for (int tick = 4; tick >= 0; tick--)
                                  Text(
                                    (axisMax * tick / 4).round().toString(),
                                    style: const TextStyle(
                                      color: Color(0xFFB4A79A),
                                      fontSize: 10,
                                    ),
                                  ),
                              ],
                            ),
                          ),
                        Expanded(
                          child: GestureDetector(
                            behavior: HitTestBehavior.opaque,
                            onTapUp: onSelect == null
                                ? null
                                : (TapUpDetails details) {
                                    onSelect!(
                                      _indexAt(
                                        details.localPosition.dx,
                                        plotWidth,
                                      ),
                                    );
                                  },
                            child: CustomPaint(
                              size: Size.infinite,
                              painter: _LineChartPainter(
                                data: data,
                                selectedIndex: selectedIndex,
                                axisMax: showAxis ? axisMax : null,
                                showValues: showPointValues,
                              ),
                            ),
                          ),
                        ),
                      ],
                    ),
                    if (detailed)
                      Positioned(
                        left: tipLeft,
                        top: tipTop,
                        child: IgnorePointer(
                          child: Container(
                            width: tipWidth,
                            padding: const EdgeInsets.fromLTRB(12, 8, 12, 8),
                            decoration: BoxDecoration(
                              color: const Color(0xF21A1410),
                              borderRadius: BorderRadius.circular(12),
                              border: Border.all(
                                color: const Color(0x66EFB73E),
                              ),
                            ),
                            child:
                                callout ??
                                Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  mainAxisSize: MainAxisSize.min,
                                  children: <Widget>[
                                    Text(
                                      calloutLines!.first,
                                      style: const TextStyle(
                                        color: Color(0xFFF6F1E7),
                                        fontWeight: FontWeight.w700,
                                        fontSize: 13,
                                      ),
                                    ),
                                    for (final String line
                                        in calloutLines!.skip(1))
                                      Padding(
                                        padding: const EdgeInsets.only(top: 2),
                                        child: Text(
                                          line,
                                          style: const TextStyle(
                                            color: Color(0xFFEFB73E),
                                            fontWeight: FontWeight.w700,
                                            fontSize: 12,
                                          ),
                                        ),
                                      ),
                                  ],
                                ),
                          ),
                        ),
                      ),
                  ],
                );
              },
            ),
          ),
          const SizedBox(height: 8),
          Row(
            children: <Widget>[
              for (int index = 0; index < data.length; index++)
                Expanded(
                  child: GestureDetector(
                    behavior: HitTestBehavior.opaque,
                    onTap: onSelect == null ? null : () => onSelect!(index),
                    child: Padding(
                      padding: const EdgeInsets.symmetric(vertical: 4),
                      child: Text(
                        data[index].label,
                        textAlign: TextAlign.center,
                        style: TextStyle(
                          color: index == selectedIndex
                              ? const Color(0xFFEFB73E)
                              : const Color(0xFFB4A79A),
                          fontSize: 11,
                          fontWeight: index == selectedIndex
                              ? FontWeight.w800
                              : FontWeight.w500,
                        ),
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ],
      ),
    );
  }
}

class _LineChartPainter extends CustomPainter {
  _LineChartPainter({
    required this.data,
    this.selectedIndex,
    this.axisMax,
    this.showValues = true,
  });

  final List<_SeriesPoint> data;
  final int? selectedIndex;
  final double? axisMax;
  final bool showValues;

  @override
  void paint(Canvas canvas, Size size) {
    if (data.isEmpty || size.width <= 0 || size.height <= 0) {
      return;
    }

    final double maxVal =
        axisMax ??
        data
            .map((point) => point.value)
            .fold<double>(0, (double a, double b) => a > b ? a : b);
    final double minVal = 0;

    final double widthBetweenPoints = data.length <= 1
        ? 0
        : size.width / (data.length - 1);
    final List<Offset> points = <Offset>[];

    for (int i = 0; i < data.length; i++) {
      final double x = data.length <= 1
          ? size.width / 2
          : i * widthBetweenPoints;
      final double ratio = maxVal > 0 ? (data[i].value - minVal) / maxVal : 0;
      final double y = size.height - (ratio * (size.height - 20)) - 10;
      points.add(Offset(x, y));
    }

    final Path path = Path();
    path.moveTo(points.first.dx, points.first.dy);
    for (int i = 1; i < points.length; i++) {
      final Offset p0 = points[i - 1];
      final Offset p1 = points[i];
      final double controlX1 = p0.dx + (p1.dx - p0.dx) / 2;
      final double controlY1 = p0.dy;
      final double controlX2 = p0.dx + (p1.dx - p0.dx) / 2;
      final double controlY2 = p1.dy;
      path.cubicTo(controlX1, controlY1, controlX2, controlY2, p1.dx, p1.dy);
    }

    final Path fillPath = Path.from(path);
    fillPath.lineTo(size.width, size.height);
    fillPath.lineTo(0, size.height);
    fillPath.close();

    final Paint fillPaint = Paint()
      ..shader = const LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: <Color>[Color(0x33EFB73E), Color(0x00EFB73E)],
      ).createShader(Rect.fromLTWH(0, 0, size.width, size.height));

    canvas.drawPath(fillPath, fillPaint);

    if (axisMax != null) {
      final Paint gridPaint = Paint()
        ..color = const Color(0x22EFB73E)
        ..strokeWidth = 1;
      for (int tick = 0; tick <= 4; tick++) {
        final double gridY = size.height - (tick / 4 * (size.height - 16)) - 8;
        canvas.drawLine(Offset(0, gridY), Offset(size.width, gridY), gridPaint);
      }
    }

    final Paint strokePaint = Paint()
      ..color = const Color(0xFFEFB73E)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 3
      ..strokeCap = StrokeCap.round;

    canvas.drawPath(path, strokePaint);

    final Paint dotOuterPaint = Paint()
      ..color = const Color(0xFFEFB73E)
      ..style = PaintingStyle.fill;

    final Paint dotInnerPaint = Paint()
      ..color = const Color(0xFF16110F)
      ..style = PaintingStyle.fill;

    if (selectedIndex != null &&
        selectedIndex! >= 0 &&
        selectedIndex! < points.length) {
      final Offset selected = points[selectedIndex!];
      canvas.drawLine(
        Offset(selected.dx, 0),
        Offset(selected.dx, size.height),
        Paint()
          ..color = const Color(0xFFE8D7B0)
          ..strokeWidth = 1.2,
      );
    }

    for (int i = 0; i < points.length; i++) {
      final Offset pt = points[i];
      final bool selected = i == selectedIndex;
      canvas.drawCircle(pt, selected ? 7 : 5, dotOuterPaint);
      canvas.drawCircle(pt, selected ? 3.5 : 2.5, dotInnerPaint);
      if (!showValues) {
        continue;
      }

      final TextPainter textPainter = TextPainter(
        text: TextSpan(
          text: data[i].value.toInt().toString(),
          style: const TextStyle(
            color: Color(0xFFF6F1E7),
            fontSize: 10,
            fontWeight: FontWeight.bold,
          ),
        ),
        textDirection: TextDirection.ltr,
      )..layout();
      textPainter.paint(
        canvas,
        Offset(pt.dx - textPainter.width / 2, pt.dy - textPainter.height - 4),
      );
    }
  }

  @override
  bool shouldRepaint(covariant _LineChartPainter oldDelegate) => true;
}

class _MiniBar extends StatelessWidget {
  const _MiniBar({required this.heightFactor, required this.color});

  final double heightFactor;
  final Color color;

  @override
  Widget build(BuildContext context) {
    final double safeFactor = heightFactor.isFinite
        ? heightFactor.clamp(0.01, 1.0)
        : 0.01;
    return FractionallySizedBox(
      heightFactor: safeFactor,
      child: Container(
        width: 8,
        decoration: BoxDecoration(
          color: color,
          borderRadius: BorderRadius.circular(4),
        ),
      ),
    );
  }
}

class _BreakdownDonut extends StatelessWidget {
  const _BreakdownDonut({
    required this.breakdown,
    required this.colorForKey,
    required this.centerLabel,
    required this.centerColor,
  });

  final Map<String, int> breakdown;
  final Color Function(String key) colorForKey;
  final String centerLabel;
  final Color centerColor;

  @override
  Widget build(BuildContext context) {
    final List<MapEntry<String, int>> slices = breakdown.entries
        .where((MapEntry<String, int> e) => e.value > 0)
        .toList();
    return SizedBox(
      width: 126,
      height: 126,
      child: Stack(
        fit: StackFit.expand,
        alignment: Alignment.center,
        children: <Widget>[
          CustomPaint(
            painter: _BreakdownDonutPainter(
              slices: slices
                  .map(
                    (MapEntry<String, int> e) => _DonutSlice(
                      value: e.value.toDouble(),
                      color: colorForKey(e.key),
                    ),
                  )
                  .toList(),
            ),
          ),
          Center(
            child: Text(
              centerLabel,
              style: TextStyle(
                color: centerColor,
                fontSize: 24,
                fontWeight: FontWeight.w800,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _DonutSlice {
  const _DonutSlice({required this.value, required this.color});

  final double value;
  final Color color;
}

class _BreakdownDonutPainter extends CustomPainter {
  _BreakdownDonutPainter({required this.slices});

  final List<_DonutSlice> slices;
  static const double _strokeWidth = 12;
  static const Color _trackColor = Color(0xFF2C2420);

  @override
  void paint(Canvas canvas, Size size) {
    final Offset center = size.center(Offset.zero);
    final double radius =
        (math.min(size.width, size.height) - _strokeWidth) / 2;
    final Rect arcRect = Rect.fromCircle(center: center, radius: radius);
    final Paint track = Paint()
      ..color = _trackColor
      ..style = PaintingStyle.stroke
      ..strokeWidth = _strokeWidth
      ..strokeCap = StrokeCap.butt;
    canvas.drawCircle(center, radius, track);

    final double total = slices.fold<double>(
      0,
      (double sum, _DonutSlice s) => sum + s.value,
    );
    if (total <= 0) {
      return;
    }

    double start = -math.pi / 2;
    for (final _DonutSlice slice in slices) {
      final double sweep = (slice.value / total) * math.pi * 2;
      if (sweep <= 0) {
        continue;
      }
      final Paint paint = Paint()
        ..color = slice.color
        ..style = PaintingStyle.stroke
        ..strokeWidth = _strokeWidth
        ..strokeCap = StrokeCap.butt;
      canvas.drawArc(arcRect, start, sweep, false, paint);
      start += sweep;
    }
  }

  @override
  bool shouldRepaint(covariant _BreakdownDonutPainter oldDelegate) {
    if (oldDelegate.slices.length != slices.length) {
      return true;
    }
    for (int i = 0; i < slices.length; i++) {
      if (oldDelegate.slices[i].value != slices[i].value ||
          oldDelegate.slices[i].color != slices[i].color) {
        return true;
      }
    }
    return false;
  }
}

class _LegendRow extends StatelessWidget {
  const _LegendRow({
    required this.label,
    required this.value,
    required this.color,
  });

  final String label;
  final String value;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: <Widget>[
        Container(
          width: 12,
          height: 12,
          decoration: BoxDecoration(
            color: color,
            borderRadius: BorderRadius.circular(4),
          ),
        ),
        const SizedBox(width: 10),
        Expanded(
          child: Text(
            label,
            style: const TextStyle(color: _DashboardPalette.foreground),
          ),
        ),
        Text(
          value,
          style: const TextStyle(
            color: _DashboardPalette.mutedForeground,
            fontWeight: FontWeight.w600,
          ),
        ),
      ],
    );
  }
}

class _DrawerNavTile extends StatelessWidget {
  const _DrawerNavTile({
    required this.item,
    required this.selected,
    required this.onTap,
  });

  final _NavItem item;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(16),
      child: Ink(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
        decoration: BoxDecoration(
          color: selected
              ? _DashboardPalette.primary.withValues(alpha: 0.12)
              : _DashboardPalette.tabBackground,
          borderRadius: BorderRadius.circular(16),
          border: Border.all(
            color: selected
                ? _DashboardPalette.primary.withValues(alpha: 0.28)
                : _DashboardPalette.glassBorder,
          ),
        ),
        child: Row(
          children: <Widget>[
            Icon(
              item.icon,
              color: selected
                  ? _DashboardPalette.primary
                  : _DashboardPalette.mutedForeground,
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Text(
                item.label,
                style: TextStyle(
                  color: selected
                      ? _DashboardPalette.foreground
                      : _DashboardPalette.mutedForeground,
                  fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
