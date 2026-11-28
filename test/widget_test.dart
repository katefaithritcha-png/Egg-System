import 'package:flutter_test/flutter_test.dart';

import 'package:egg_system_flutter/app_state.dart';
import 'package:egg_system_flutter/main.dart';

void main() {
  testWidgets('boots converted egg system app', (WidgetTester tester) async {
    final AppState appState = AppState();
    await tester.pumpWidget(EggSystemBootstrap(appState: appState));
    await tester.pumpAndSettle();

    expect(find.text('SMARTSORT'), findsOneWidget);
    expect(find.text('Sign in'), findsWidgets);
  });
}

