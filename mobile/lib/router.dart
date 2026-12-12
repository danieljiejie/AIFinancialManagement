import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import 'models.dart';
import 'providers.dart';
import 'screens/dashboard.dart';
import 'screens/ledger.dart';
import 'screens/orders.dart';
import 'screens/rule.dart';
import 'screens/sign_in.dart';

class _RouterRefreshNotifier extends ChangeNotifier {
  void trigger() => notifyListeners();
}

final routerProvider = Provider<GoRouter>((ref) {
  final refreshNotifier = _RouterRefreshNotifier();
  ref.listen<AsyncValue<AuthSession?>>(
    sessionProvider,
    (AsyncValue<AuthSession?>? previous, AsyncValue<AuthSession?> next) =>
        refreshNotifier.trigger(),
  );
  ref.onDispose(refreshNotifier.dispose);

  final router = GoRouter(
    initialLocation: '/splash',
    refreshListenable: refreshNotifier,
    redirect: (BuildContext context, GoRouterState state) {
      final sessionAsync = ref.read(sessionProvider);
      final location = state.matchedLocation;

      // Hold navigation on a lightweight splash screen while persisted tokens
      // are read from secure storage so authenticated routes never fire early.
      if (sessionAsync.isLoading) {
        return location == '/splash' ? null : '/splash';
      }

      final isAuthenticated = sessionAsync.valueOrNull != null;
      final isOnSignIn = location == '/sign-in';
      final isOnSplash = location == '/splash';

      if (!isAuthenticated) {
        return isOnSignIn ? null : '/sign-in';
      }
      if (isOnSignIn || isOnSplash) {
        return '/dashboard';
      }
      return null;
    },
    routes: <RouteBase>[
      GoRoute(
        path: '/splash',
        name: 'splash',
        builder: (BuildContext context, GoRouterState state) =>
            const _SessionSplashScreen(),
      ),
      GoRoute(
        path: '/sign-in',
        name: 'sign-in',
        builder: (BuildContext context, GoRouterState state) =>
            const SignInScreen(),
      ),
      ShellRoute(
        builder: (BuildContext context, GoRouterState state, Widget child) {
          return _AppShellScaffold(
            location: state.uri.path,
            child: child,
          );
        },
        routes: <RouteBase>[
          GoRoute(
            path: '/dashboard',
            name: 'dashboard',
            builder: (BuildContext context, GoRouterState state) =>
                const DashboardScreen(),
          ),
          GoRoute(
            path: '/ledger',
            name: 'ledger',
            builder: (BuildContext context, GoRouterState state) =>
                const LedgerScreen(),
          ),
          GoRoute(
            path: '/rule',
            name: 'rule',
            builder: (BuildContext context, GoRouterState state) =>
                const RuleScreen(),
          ),
          GoRoute(
            path: '/orders',
            name: 'orders',
            builder: (BuildContext context, GoRouterState state) =>
                const OrdersScreen(),
            routes: <RouteBase>[
              GoRoute(
                path: ':id',
                name: 'order-detail',
                builder: (BuildContext context, GoRouterState state) {
                  final orderId = state.pathParameters['id'] ?? '';
                  return OrderDetailScreen(orderId: orderId);
                },
              ),
            ],
          ),
        ],
      ),
    ],
  );
  ref.onDispose(router.dispose);
  return router;
});

class _SessionSplashScreen extends StatelessWidget {
  const _SessionSplashScreen();

  @override
  Widget build(BuildContext context) {
    return const Scaffold(
      body: Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            CircularProgressIndicator(),
            SizedBox(height: 14),
            Text(
              'Restoring session...',
              style: TextStyle(
                fontSize: 14,
                color: Color(0xFF475569),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _AppShellScaffold extends StatelessWidget {
  const _AppShellScaffold({
    required this.location,
    required this.child,
  });

  final String location;
  final Widget child;

  int _selectedIndex() {
    if (location.startsWith('/ledger')) return 1;
    if (location.startsWith('/rule')) return 2;
    if (location.startsWith('/orders')) return 3;
    return 0;
  }

  void _onTap(BuildContext context, int index) {
    switch (index) {
      case 0:
        context.go('/dashboard');
      case 1:
        context.go('/ledger');
      case 2:
        context.go('/rule');
      case 3:
        context.go('/orders');
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: child,
      bottomNavigationBar: NavigationBar(
        selectedIndex: _selectedIndex(),
        onDestinationSelected: (int index) => _onTap(context, index),
        destinations: const <NavigationDestination>[
          NavigationDestination(
            icon: Icon(Icons.account_balance_wallet_outlined),
            selectedIcon: Icon(Icons.account_balance_wallet),
            label: 'Dashboard',
          ),
          NavigationDestination(
            icon: Icon(Icons.receipt_long_outlined),
            selectedIcon: Icon(Icons.receipt_long),
            label: 'Ledger',
          ),
          NavigationDestination(
            icon: Icon(Icons.autorenew_outlined),
            selectedIcon: Icon(Icons.autorenew),
            label: 'Rule',
          ),
          NavigationDestination(
            icon: Icon(Icons.history_outlined),
            selectedIcon: Icon(Icons.history),
            label: 'Orders',
          ),
        ],
      ),
    );
  }
}
