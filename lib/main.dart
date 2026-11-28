import 'dart:async';

import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/material.dart';

import 'app_router.dart';
import 'app_state.dart';
import 'app_theme.dart';
import 'app_update.dart';
import 'firebase_options.dart';
import 'flutter_conversion.dart';
import 'egg_sqlite_stub.dart'
    if (dart.library.io) 'egg_sqlite_io.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  ErrorWidget.builder = (FlutterErrorDetails details) {
    return Material(
      color: const Color(0xFF140F0C),
      child: Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Text(
            'SmartSort could not open this screen.\n${details.exceptionAsString()}',
            textAlign: TextAlign.center,
            style: const TextStyle(color: Color(0xFFE4A11B), fontSize: 16),
          ),
        ),
      ),
    );
  };
  // Show AuthScreen ASAP — do not block first paint on Firebase / SQLite.
  final AppState appState = AppState();
  unawaited(() async {
    try {
      await initEggDatabase();
    } catch (_) {}
    try {
      await Firebase.initializeApp(
        options: DefaultFirebaseOptions.currentPlatform,
      );
    } catch (_) {}
    try {
      await appState.themeController.load();
    } catch (_) {}
  }());
  runApp(EggSystemBootstrap(appState: appState));
}

class EggSystemBootstrap extends StatefulWidget {
  const EggSystemBootstrap({super.key, required this.appState});

  final AppState appState;

  @override
  State<EggSystemBootstrap> createState() => _EggSystemBootstrapState();
}

class _EggSystemBootstrapState extends State<EggSystemBootstrap> {
  @override
  void initState() {
    super.initState();
    widget.appState.onUnauthenticated = () {
      final NavigatorState? nav = AppRouter.navigatorKey.currentState;
      if (nav == null) {
        return;
      }
      nav.pushNamedAndRemoveUntil(
        AppPaths.auth,
        (Route<dynamic> route) => false,
      );
    };
    widget.appState.themeController.addListener(_onThemeChanged);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      unawaited(_afterFirstFrame());
    });
  }

  @override
  void dispose() {
    widget.appState.themeController.removeListener(_onThemeChanged);
    super.dispose();
  }

  void _onThemeChanged() {
    if (mounted) {
      setState(() {});
    }
  }

  Future<void> _afterFirstFrame() async {
    try {
      await widget.appState.restoreLocalSession();
    } catch (_) {}
    if (!mounted) {
      return;
    }
    if (widget.appState.isAuthenticated) {
      AppRouter.navigatorKey.currentState?.pushNamedAndRemoveUntil(
        widget.appState.isSales ? AppPaths.sales : AppPaths.dashboard,
        (Route<dynamic> route) => false,
      );
    }
    try {
      await widget.appState.startBackgroundServices();
    } catch (_) {}
    unawaited(_checkForAppUpdate());
  }

  Future<void> _checkForAppUpdate() async {
    try {
      final bool available = await AppUpdateService.isUpdateAvailable();
      if (!available || !mounted) {
        return;
      }
      final AppReleaseInfo? latest = await AppUpdateService.fetchLatest();
      if (latest == null || !mounted) {
        return;
      }
      final BuildContext? ctx = AppRouter.navigatorKey.currentContext;
      if (ctx == null || !ctx.mounted) {
        return;
      }
      final bool? update = await showDialog<bool>(
        context: ctx,
        barrierDismissible: false,
        builder: (BuildContext context) {
          return AlertDialog(
            title: const Text('Update available'),
            content: Text(
              'SMARTSORT ${latest.versionName} is ready.\n'
              '${latest.changelog.isEmpty ? 'Install the latest farm app build.' : latest.changelog}',
            ),
            actions: <Widget>[
              TextButton(
                onPressed: () => Navigator.of(context).pop(false),
                child: const Text('Later'),
              ),
              FilledButton(
                onPressed: () => Navigator.of(context).pop(true),
                child: const Text('Update now'),
              ),
            ],
          );
        },
      );
      if (update == true) {
        await AppUpdateService.downloadAndInstall(latest);
      }
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'SmartSort',
      debugShowCheckedModeBanner: false,
      theme: AppThemes.light(),
      darkTheme: AppThemes.dark(),
      themeMode: widget.appState.themeController.mode,
      navigatorKey: AppRouter.navigatorKey,
      builder: (BuildContext context, Widget? child) {
        final MediaQueryData media = MediaQuery.of(context);
        final double scale = media.textScaler.scale(1.0).clamp(0.85, 1.15);
        return MediaQuery(
          data: media.copyWith(textScaler: TextScaler.linear(scale)),
          child: child ?? AuthScreen(appState: widget.appState),
        );
      },
      initialRoute: AppPaths.auth,
      onGenerateRoute: (RouteSettings settings) =>
          AppRouter.onGenerateRoute(settings, widget.appState),
      onUnknownRoute: (RouteSettings settings) =>
          AppRouter.onGenerateRoute(settings, widget.appState),
    );
  }
}
