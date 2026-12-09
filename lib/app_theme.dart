import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Brand colors that switch with Light / Dark mode (app + web).
@immutable
class EggColors extends ThemeExtension<EggColors> {
  const EggColors({
    required this.foreground,
    required this.mutedForeground,
    required this.primary,
    required this.primaryForeground,
    required this.border,
    required this.glassBackground,
    required this.glassBorder,
    required this.scaffold,
    required this.sidebar,
    required this.cardFill,
    required this.success,
    required this.warning,
    required this.danger,
  });

  final Color foreground;
  final Color mutedForeground;
  final Color primary;
  final Color primaryForeground;
  final Color border;
  final Color glassBackground;
  final Color glassBorder;
  final Color scaffold;
  final Color sidebar;
  final Color cardFill;
  final Color success;
  final Color warning;
  final Color danger;

  static const EggColors dark = EggColors(
    foreground: Color(0xFFF6F1E7),
    mutedForeground: Color(0xFFB4A79A),
    primary: Color(0xFFEFB73E),
    primaryForeground: Color(0xFF271C15),
    border: Color(0xFF4B3C31),
    glassBackground: Color(0x00000000),
    glassBorder: Color(0x55F6F1E7),
    scaffold: Color(0xFF140F0C),
    sidebar: Color(0xFF130F0D),
    cardFill: Color(0xFF1A1512),
    success: Color(0xFF3DBA6A),
    warning: Color(0xFFE8AA34),
    danger: Color(0xFFE1645A),
  );

  static const EggColors light = EggColors(
    foreground: Color(0xFF2A2118),
    mutedForeground: Color(0xFF6B5B4C),
    primary: Color(0xFFC4891A),
    primaryForeground: Color(0xFFFFF8EC),
    border: Color(0xFFD9C7B0),
    glassBackground: Color(0xCCFFFFFF),
    glassBorder: Color(0x66C4891A),
    scaffold: Color(0xFFF7F1E8),
    sidebar: Color(0xFFFFFBF5),
    cardFill: Color(0xFFFFFFF8),
    success: Color(0xFF2F9E5B),
    warning: Color(0xFFC4891A),
    danger: Color(0xFFC94B42),
  );

  static EggColors of(BuildContext context) {
    return Theme.of(context).extension<EggColors>() ?? EggColors.dark;
  }

  @override
  EggColors copyWith({
    Color? foreground,
    Color? mutedForeground,
    Color? primary,
    Color? primaryForeground,
    Color? border,
    Color? glassBackground,
    Color? glassBorder,
    Color? scaffold,
    Color? sidebar,
    Color? cardFill,
    Color? success,
    Color? warning,
    Color? danger,
  }) {
    return EggColors(
      foreground: foreground ?? this.foreground,
      mutedForeground: mutedForeground ?? this.mutedForeground,
      primary: primary ?? this.primary,
      primaryForeground: primaryForeground ?? this.primaryForeground,
      border: border ?? this.border,
      glassBackground: glassBackground ?? this.glassBackground,
      glassBorder: glassBorder ?? this.glassBorder,
      scaffold: scaffold ?? this.scaffold,
      sidebar: sidebar ?? this.sidebar,
      cardFill: cardFill ?? this.cardFill,
      success: success ?? this.success,
      warning: warning ?? this.warning,
      danger: danger ?? this.danger,
    );
  }

  @override
  EggColors lerp(ThemeExtension<EggColors>? other, double t) {
    if (other is! EggColors) {
      return this;
    }
    return EggColors(
      foreground: Color.lerp(foreground, other.foreground, t)!,
      mutedForeground: Color.lerp(mutedForeground, other.mutedForeground, t)!,
      primary: Color.lerp(primary, other.primary, t)!,
      primaryForeground:
          Color.lerp(primaryForeground, other.primaryForeground, t)!,
      border: Color.lerp(border, other.border, t)!,
      glassBackground: Color.lerp(glassBackground, other.glassBackground, t)!,
      glassBorder: Color.lerp(glassBorder, other.glassBorder, t)!,
      scaffold: Color.lerp(scaffold, other.scaffold, t)!,
      sidebar: Color.lerp(sidebar, other.sidebar, t)!,
      cardFill: Color.lerp(cardFill, other.cardFill, t)!,
      success: Color.lerp(success, other.success, t)!,
      warning: Color.lerp(warning, other.warning, t)!,
      danger: Color.lerp(danger, other.danger, t)!,
    );
  }
}

class AppThemes {
  static ThemeData dark() {
    return ThemeData(
      brightness: Brightness.dark,
      useMaterial3: true,
      colorScheme: ColorScheme.fromSeed(
        seedColor: const Color(0xFFE4A11B),
        brightness: Brightness.dark,
      ),
      scaffoldBackgroundColor: EggColors.dark.scaffold,
      cardTheme: const CardThemeData(elevation: 0, margin: EdgeInsets.zero),
      extensions: const <ThemeExtension<dynamic>>[EggColors.dark],
    );
  }

  static ThemeData light() {
    return ThemeData(
      brightness: Brightness.light,
      useMaterial3: true,
      colorScheme: ColorScheme.fromSeed(
        seedColor: const Color(0xFFC4891A),
        brightness: Brightness.light,
      ),
      scaffoldBackgroundColor: EggColors.light.scaffold,
      cardTheme: const CardThemeData(elevation: 0, margin: EdgeInsets.zero),
      extensions: const <ThemeExtension<dynamic>>[EggColors.light],
    );
  }
}

/// Persisted Light / Dark preference shared by web and Android.
class AppThemeController extends ChangeNotifier {
  ThemeMode _mode = ThemeMode.dark;

  ThemeMode get mode => _mode;
  bool get isDark => _mode != ThemeMode.light;

  static const String _themeModeKey = 'egg_system.theme_mode';

  Future<void> load() async {
    final SharedPreferences prefs = await SharedPreferences.getInstance();
    final String? raw = prefs.getString(_themeModeKey);
    if (raw == 'light') {
      _mode = ThemeMode.light;
    } else {
      _mode = ThemeMode.dark;
    }
    notifyListeners();
  }

  Future<void> setDarkMode(bool enabled) async {
    _mode = enabled ? ThemeMode.dark : ThemeMode.light;
    notifyListeners();
    final SharedPreferences prefs = await SharedPreferences.getInstance();
    await prefs.setString(_themeModeKey, enabled ? 'dark' : 'light');
  }
}
