import 'package:egg_system_flutter/app_router.dart';
import 'package:egg_system_flutter/app_state.dart';
import 'package:egg_system_flutter/flutter_conversion.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('sidebar hides to full width and docks beside the page', (
    WidgetTester tester,
  ) async {
    tester.view.physicalSize = const Size(1280, 800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final AppState appState = AppState();
    addTearDown(appState.dispose);

    await tester.pumpWidget(
      MaterialApp(
        home: EggScaffold(
          appState: appState,
          title: 'Dashboard',
          selectedRoute: AppPaths.dashboard,
          body: const Text('MAIN CONTENT'),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(
      tester.getSize(find.byKey(const ValueKey<String>('docked-sidebar'))).width,
      268,
    );
    expect(tester.getTopLeft(find.text('MAIN CONTENT')).dx, greaterThan(260));
    expect(
      find.image(const AssetImage('assets/egg-factory-bg.jpg')),
      findsOneWidget,
    );
    expect(find.text('Home'), findsWidgets);
    expect(find.text('Production'), findsWidgets);
    expect(find.text('Profile'), findsWidgets);
    expect(find.text('ACCOUNT'), findsOneWidget);
    final double homeTop = tester.getTopLeft(find.text('Home').last).dy;
    final double productionTop = tester.getTopLeft(find.text('Production').last).dy;
    final double profileTop = tester.getTopLeft(find.text('Profile').last).dy;
    expect(homeTop, lessThan(productionTop));
    expect(productionTop, lessThan(profileTop));

    await tester.tap(find.byIcon(Icons.menu_open_rounded));
    await tester.pumpAndSettle();

    expect(tester.getSize(find.byKey(const ValueKey<String>('docked-sidebar'))).width, 0);
    expect(tester.getTopLeft(find.text('MAIN CONTENT')).dx, lessThan(80));

    await tester.tap(find.byIcon(Icons.menu_rounded));
    await tester.pumpAndSettle();

    expect(
      tester.getSize(find.byKey(const ValueKey<String>('docked-sidebar'))).width,
      268,
    );
    expect(find.text('SmartSort'), findsOneWidget);
    expect(find.text('ACCOUNT'), findsOneWidget);
    expect(find.text('Profile'), findsOneWidget);
    expect(find.text('Settings'), findsOneWidget);
    expect(find.text('MAIN CONTENT'), findsOneWidget);
    expect(tester.getTopLeft(find.text('MAIN CONTENT')).dx, greaterThan(260));

    await tester.tap(find.byIcon(Icons.menu_open_rounded));
    await tester.pumpAndSettle();

    expect(tester.getSize(find.byKey(const ValueKey<String>('docked-sidebar'))).width, 0);
    expect(find.text('MAIN CONTENT'), findsOneWidget);
    expect(tester.getTopLeft(find.text('MAIN CONTENT')).dx, lessThan(80));
  });
}
