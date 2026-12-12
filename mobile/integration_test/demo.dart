import 'package:cashflow_paper_mobile/main.dart';
import 'package:cashflow_paper_mobile/providers.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';

class _DemoMonthNotifier extends SelectedMonthNotifier {
  _DemoMonthNotifier(this._demoMonth);

  final String _demoMonth;

  @override
  String build() => _demoMonth;
}

/// Seeded end-to-end integration test.
///
/// Prerequisites before running:
/// 1. Start backend stack (`docker compose up -d`)
/// 2. Seed demo data (`python -m app.cli seed`)
/// 3. Run:
///    `flutter test integration_test/demo.dart --dart-define=API_BASE_URL=http://127.0.0.1:8000`
void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets(
      'seeded user journey: sign in, verify \$400 dashboard, record expense, save weekly rule, inspect orders',
      (WidgetTester tester) async {
    const apiBaseUrl = String.fromEnvironment(
      'API_BASE_URL',
      defaultValue: 'http://10.0.2.2:8000',
    );
    const demoMonth = String.fromEnvironment(
      'DEMO_MONTH',
      defaultValue: '2026-12',
    );

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          apiBaseUrlProvider.overrideWithValue(apiBaseUrl),
          selectedMonthProvider.overrideWith(
            () => _DemoMonthNotifier(demoMonth),
          ),
        ],
        child: const CashflowApp(),
      ),
    );
    await tester.pumpAndSettle(const Duration(seconds: 3));

    // 1. Sign in with the seeded demo account if redirected to Sign In.
    if (find.byKey(const Key('sign_in_submit_button')).evaluate().isNotEmpty) {
      await tester.enterText(
        find.byKey(const Key('sign_in_email_field')),
        'demo@cashflow.local',
      );
      await tester.enterText(
        find.byKey(const Key('sign_in_password_field')),
        'demo1234',
      );
      await tester.tap(find.byKey(const Key('sign_in_submit_button')));
      await tester.pumpAndSettle(const Duration(seconds: 5));
    }

    // 2. Verify Dashboard displays the transparent $400.00 paper budget.
    expect(find.text('Remaining Paper Budget'), findsOneWidget);
    expect(
      find.byKey(const Key('dashboard_remaining_capacity')),
      findsOneWidget,
    );
    expect(find.text('\$400.00'), findsWidgets);

    // 3. Navigate to Ledger and record a $10.00 budgeted grocery expense.
    await tester.tap(find.text('Ledger'));
    await tester.pumpAndSettle(const Duration(seconds: 3));

    await tester.tap(find.byKey(const Key('ledger_add_entry_fab')));
    await tester.pumpAndSettle();

    await tester.enterText(
      find.byKey(const Key('ledger_amount_field')),
      '10.00',
    );
    await tester.enterText(
      find.byKey(const Key('ledger_category_field')),
      'groceries',
    );
    await tester.enterText(
      find.byKey(const Key('ledger_note_field')),
      'Integration test grocery spend',
    );
    await tester.tap(find.byKey(const Key('ledger_submit_button')));
    await tester.pumpAndSettle(const Duration(seconds: 4));

    expect(find.text('Integration test grocery spend'), findsOneWidget);

    // 4. Navigate to Rule tab and save a weekly $50.00 SPY DCA rule.
    await tester.tap(find.text('Rule'));
    await tester.pumpAndSettle(const Duration(seconds: 3));

    await tester.enterText(
      find.byKey(const Key('rule_amount_field')),
      '50.00',
    );
    await tester.enterText(
      find.byKey(const Key('rule_cap_field')),
      '200.00',
    );
    await tester.enterText(
      find.byKey(const Key('rule_symbol_field')),
      'SPY',
    );

    await tester.scrollUntilVisible(
      find.byKey(const Key('rule_save_button')),
      200,
      scrollable: find.byType(Scrollable).first,
    );
    await tester.tap(find.byKey(const Key('rule_save_button')));
    await tester.pumpAndSettle(const Duration(seconds: 4));

    expect(find.text('Weekly DCA rule saved.'), findsOneWidget);

    // 5. Navigate to Orders tab and inspect order history / timeline.
    await tester.tap(find.text('Orders'));
    await tester.pumpAndSettle(const Duration(seconds: 3));

    expect(find.text('Orders'), findsWidgets);
    final orderCards = find.byWidgetPredicate(
      (Widget w) =>
          w.key is ValueKey<String> &&
          (w.key! as ValueKey<String>).value.startsWith('order_card_'),
    );
    if (orderCards.evaluate().isNotEmpty) {
      await tester.tap(orderCards.first);
      await tester.pumpAndSettle(const Duration(seconds: 3));
      expect(find.text('Order Event Timeline'), findsOneWidget);
    }
  });
}
