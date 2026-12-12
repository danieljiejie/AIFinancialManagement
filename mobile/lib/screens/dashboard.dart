import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:intl/intl.dart';

import '../models.dart';
import '../providers.dart';
import '../widgets/finance_charts.dart';
import 'ledger.dart';

class DashboardScreen extends ConsumerWidget {
  const DashboardScreen({super.key});

  Future<void> _openEditPlanSheet(
    BuildContext context,
    WidgetRef ref,
    DashboardData? current,
  ) async {
    final saved = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (BuildContext ctx) => _EditMonthlyPlanSheet(
        month: ref.read(selectedMonthProvider),
        initialReserve: current?.reserveContribution ?? '200.00',
        initialCategories: current?.categories ?? const <CategoryBreakdown>[],
      ),
    );

    if (saved == true && context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Monthly spending plan saved.')),
      );
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final month = ref.watch(selectedMonthProvider);
    final viewMode = ref.watch(dashboardViewModeProvider);
    final year = month.split('-').first;

    return Scaffold(
      appBar: AppBar(
        title: const Text('Paper Budget'),
        actions: <Widget>[
          IconButton(
            tooltip: 'Refresh dashboard',
            icon: const Icon(Icons.refresh),
            onPressed: () {
              if (viewMode == DashboardViewMode.year) {
                ref.read(yearlyOverviewProvider.notifier).refresh();
              } else {
                ref.read(dashboardProvider.notifier).refresh();
              }
            },
          ),
          IconButton(
            tooltip: 'Sign out',
            icon: const Icon(Icons.logout),
            onPressed: () => ref.read(sessionProvider.notifier).logout(),
          ),
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        key: const Key('dashboard_add_entry_fab'),
        onPressed: () => showAddLedgerEntrySheet(context, ref),
        icon: const Icon(Icons.add),
        label: const Text('Add Entry'),
      ),
      body: Column(
        children: <Widget>[
          _PeriodSelectorBar(
            label: viewMode == DashboardViewMode.year ? year : month,
            viewMode: viewMode,
            onModeChanged: (DashboardViewMode mode) =>
                ref.read(dashboardViewModeProvider.notifier).setMode(mode),
            onPrevious: () {
              if (viewMode == DashboardViewMode.year) {
                ref.read(selectedMonthProvider.notifier).shiftYear(-1);
              } else {
                ref.read(selectedMonthProvider.notifier).shiftMonth(-1);
              }
            },
            onNext: () {
              if (viewMode == DashboardViewMode.year) {
                ref.read(selectedMonthProvider.notifier).shiftYear(1);
              } else {
                ref.read(selectedMonthProvider.notifier).shiftMonth(1);
              }
            },
          ),
          Expanded(
            child: viewMode == DashboardViewMode.year
                ? _buildYearBody(context, ref)
                : _buildMonthBody(context, ref, month),
          ),
        ],
      ),
    );
  }

  Widget _buildMonthBody(BuildContext context, WidgetRef ref, String month) {
    final dashboardAsync = ref.watch(dashboardProvider);
    return dashboardAsync.when(
      loading: () => const _DashboardLoadingView(),
      error: (Object err, StackTrace _) => _DashboardErrorView(
        error: err,
        onRetry: () => ref.read(dashboardProvider.notifier).refresh(),
      ),
      data: (DashboardData data) {
        if (data.isEmptyPlan) {
          return _DashboardEmptyView(
            month: data.month.isEmpty ? month : data.month,
            onCreatePlan: () => _openEditPlanSheet(context, ref, data),
            onAddEntry: () => showAddLedgerEntrySheet(context, ref),
          );
        }
        return RefreshIndicator(
          onRefresh: () => ref.read(dashboardProvider.notifier).refresh(),
          child: _DashboardPopulatedView(
            data: data,
            onEditPlan: () => _openEditPlanSheet(context, ref, data),
          ),
        );
      },
    );
  }

  Widget _buildYearBody(BuildContext context, WidgetRef ref) {
    final yearlyAsync = ref.watch(yearlyOverviewProvider);
    return yearlyAsync.when(
      loading: () => const _DashboardLoadingView(
        message: 'Loading yearly overview...',
      ),
      error: (Object err, StackTrace _) => _DashboardErrorView(
        error: err,
        onRetry: () => ref.read(yearlyOverviewProvider.notifier).refresh(),
      ),
      data: (YearlyOverviewData overview) => RefreshIndicator(
        onRefresh: () => ref.read(yearlyOverviewProvider.notifier).refresh(),
        child: _DashboardYearlyView(
          overview: overview,
          onSelectMonth: (String targetMonth) {
            ref.read(selectedMonthProvider.notifier).setMonth(targetMonth);
            ref
                .read(dashboardViewModeProvider.notifier)
                .setMode(DashboardViewMode.month);
          },
        ),
      ),
    );
  }
}

class _PeriodSelectorBar extends StatelessWidget {
  const _PeriodSelectorBar({
    required this.label,
    required this.viewMode,
    required this.onModeChanged,
    required this.onPrevious,
    required this.onNext,
  });

  final String label;
  final DashboardViewMode viewMode;
  final ValueChanged<DashboardViewMode> onModeChanged;
  final VoidCallback onPrevious;
  final VoidCallback onNext;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.fromLTRB(12, 8, 12, 10),
      decoration: const BoxDecoration(
        color: Colors.white,
        border: Border(bottom: BorderSide(color: Color(0xFFE2E8F0))),
      ),
      child: Column(
        children: <Widget>[
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: <Widget>[
              IconButton(
                key: const Key('dashboard_prev_month'),
                tooltip: viewMode == DashboardViewMode.year
                    ? 'Previous year'
                    : 'Previous month',
                icon: const Icon(Icons.chevron_left),
                onPressed: onPrevious,
              ),
              Row(
                children: <Widget>[
                  const Icon(
                    Icons.calendar_today_outlined,
                    size: 16,
                    color: Color(0xFF475569),
                  ),
                  const SizedBox(width: 8),
                  Text(
                    label,
                    key: const Key('dashboard_selected_month'),
                    style: const TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.w700,
                      color: Color(0xFF0F172A),
                    ),
                  ),
                ],
              ),
              IconButton(
                key: const Key('dashboard_next_month'),
                tooltip: viewMode == DashboardViewMode.year
                    ? 'Next year'
                    : 'Next month',
                icon: const Icon(Icons.chevron_right),
                onPressed: onNext,
              ),
            ],
          ),
          const SizedBox(height: 4),
          SizedBox(
            width: double.infinity,
            child: SegmentedButton<DashboardViewMode>(
              key: const Key('dashboard_view_mode_toggle'),
              showSelectedIcon: false,
              segments: const <ButtonSegment<DashboardViewMode>>[
                ButtonSegment<DashboardViewMode>(
                  value: DashboardViewMode.month,
                  label: Text('Month'),
                  icon: Icon(Icons.pie_chart_outline, size: 16),
                ),
                ButtonSegment<DashboardViewMode>(
                  value: DashboardViewMode.year,
                  label: Text('Year'),
                  icon: Icon(Icons.bar_chart_outlined, size: 16),
                ),
              ],
              selected: <DashboardViewMode>{viewMode},
              onSelectionChanged: (Set<DashboardViewMode> next) {
                onModeChanged(next.first);
              },
            ),
          ),
        ],
      ),
    );
  }
}

class _DashboardLoadingView extends StatelessWidget {
  const _DashboardLoadingView({
    this.message = 'Loading budget breakdown...',
  });

  final String message;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          const CircularProgressIndicator(),
          const SizedBox(height: 16),
          Text(
            message,
            style: const TextStyle(
              fontSize: 14,
              color: Color(0xFF475569),
            ),
          ),
        ],
      ),
    );
  }
}

class _DashboardErrorView extends StatelessWidget {
  const _DashboardErrorView({
    required this.error,
    required this.onRetry,
  });

  final Object error;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final apiError = error is ApiError ? error as ApiError : null;
    final message = apiError?.message ?? error.toString();

    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Container(
          padding: const EdgeInsets.all(20),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: const Color(0xFFFECACA)),
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              const Icon(
                Icons.error_outline,
                size: 40,
                color: Color(0xFFB91C1C),
              ),
              const SizedBox(height: 12),
              const Text(
                'Unable to load dashboard',
                style: TextStyle(
                  fontSize: 17,
                  fontWeight: FontWeight.w700,
                  color: Color(0xFF0F172A),
                ),
              ),
              const SizedBox(height: 8),
              Text(
                message,
                textAlign: TextAlign.center,
                style: const TextStyle(
                  fontSize: 14,
                  color: Color(0xFF475569),
                ),
              ),
              if (apiError?.requestId != null) ...<Widget>[
                const SizedBox(height: 6),
                Text(
                  'Request ID: ${apiError!.requestId}',
                  style: const TextStyle(
                    fontSize: 12,
                    color: Color(0xFF64748B),
                  ),
                ),
              ],
              const SizedBox(height: 18),
              FilledButton.icon(
                key: const Key('dashboard_retry_button'),
                onPressed: onRetry,
                icon: const Icon(Icons.refresh),
                label: const Text('Retry'),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _DashboardEmptyView extends StatelessWidget {
  const _DashboardEmptyView({
    required this.month,
    required this.onCreatePlan,
    required this.onAddEntry,
  });

  final String month;
  final VoidCallback onCreatePlan;
  final VoidCallback onAddEntry;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Container(
          padding: const EdgeInsets.all(24),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: const Color(0xFFE2E8F0)),
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              const Icon(
                Icons.account_balance_wallet_outlined,
                size: 44,
                color: Color(0xFF0F766E),
              ),
              const SizedBox(height: 14),
              Text(
                'No monthly plan for $month',
                textAlign: TextAlign.center,
                style: const TextStyle(
                  fontSize: 18,
                  fontWeight: FontWeight.w700,
                  color: Color(0xFF0F172A),
                ),
              ),
              const SizedBox(height: 8),
              const Text(
                'Set a reserve contribution and category spending limits, or record your first income/expense entry right away.',
                textAlign: TextAlign.center,
                style: TextStyle(
                  fontSize: 14,
                  color: Color(0xFF475569),
                  height: 1.45,
                ),
              ),
              const SizedBox(height: 20),
              FilledButton.icon(
                key: const Key('dashboard_create_plan_button'),
                onPressed: onCreatePlan,
                icon: const Icon(Icons.edit_outlined),
                label: const Text('Set Up Monthly Plan'),
              ),
              const SizedBox(height: 10),
              OutlinedButton.icon(
                key: const Key('dashboard_empty_add_entry_button'),
                onPressed: onAddEntry,
                icon: const Icon(Icons.add),
                label: const Text('Quick Add Entry'),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _DashboardPopulatedView extends StatelessWidget {
  const _DashboardPopulatedView({
    required this.data,
    required this.onEditPlan,
  });

  final DashboardData data;
  final VoidCallback onEditPlan;

  @override
  Widget build(BuildContext context) {
    final updatedLabel = data.updatedAt != null
        ? 'Updated ${DateFormat('MMM d, HH:mm').format(data.updatedAt!.toLocal())}'
        : null;

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 92),
      children: <Widget>[
        // Hero Remaining Paper Budget card
        Container(
          padding: const EdgeInsets.all(20),
          decoration: BoxDecoration(
            gradient: const LinearGradient(
              colors: <Color>[Color(0xFF0F766E), Color(0xFF115E59)],
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
            ),
            borderRadius: BorderRadius.circular(20),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: <Widget>[
                  const Text(
                    'Remaining Paper Budget',
                    style: TextStyle(
                      color: Color(0xFFCCFBF1),
                      fontSize: 14,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 4,
                    ),
                    decoration: BoxDecoration(
                      color: const Color(0x33FFFFFF),
                      borderRadius: BorderRadius.circular(20),
                    ),
                    child: Text(
                      data.currency,
                      style: const TextStyle(
                        color: Colors.white,
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 10),
              Text(
                formatUsd(data.remainingCapacity),
                key: const Key('dashboard_remaining_capacity'),
                style: const TextStyle(
                  color: Colors.white,
                  fontSize: 36,
                  fontWeight: FontWeight.w800,
                  letterSpacing: -1.0,
                ),
              ),
              const SizedBox(height: 8),
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: <Widget>[
                  Text(
                    'Budget month ${data.month}',
                    style: const TextStyle(
                      color: Color(0xFF99F6E4),
                      fontSize: 13,
                    ),
                  ),
                  if (updatedLabel != null)
                    Text(
                      updatedLabel,
                      style: const TextStyle(
                        color: Color(0xFF99F6E4),
                        fontSize: 12,
                      ),
                    ),
                ],
              ),
            ],
          ),
        ),
        const SizedBox(height: 16),

        // Interactive Income Allocation Donut Chart
        BudgetAllocationDonutChart(data: data),
        const SizedBox(height: 16),

        // Arithmetic Waterfall Card
        Container(
          padding: const EdgeInsets.all(18),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: const Color(0xFFE2E8F0)),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: <Widget>[
                  const Text(
                    'Budget Calculation',
                    style: TextStyle(
                      fontSize: 16,
                      fontWeight: FontWeight.w700,
                      color: Color(0xFF0F172A),
                    ),
                  ),
                  OutlinedButton.icon(
                    key: const Key('dashboard_edit_plan_button'),
                    onPressed: onEditPlan,
                    icon: const Icon(Icons.tune_outlined, size: 16),
                    label: const Text('Edit Plan'),
                  ),
                ],
              ),
              const SizedBox(height: 12),
              _WaterfallRow(
                label: 'Posted Income',
                amount: formatUsd(data.postedIncome),
                valueColor: const Color(0xFF0F766E),
              ),
              _WaterfallRow(
                label: '− Net Expenses',
                amount: '−${formatUsd(data.netExpenses)}',
              ),
              _WaterfallRow(
                label: '− Remaining Allowances',
                amount: '−${formatUsd(data.remainingAllowances)}',
              ),
              _WaterfallRow(
                label: '− Reserve Contribution',
                amount: '−${formatUsd(data.reserveContribution)}',
              ),
              _WaterfallRow(
                label: '− Paper Commitments',
                amount: '−${formatUsd(data.paperCommitments)}',
              ),
              const Divider(height: 24, color: Color(0xFFE2E8F0)),
              _WaterfallRow(
                label: 'Remaining Capacity',
                amount: formatUsd(data.remainingCapacity),
                isTotal: true,
                valueColor: const Color(0xFF0F766E),
              ),
              const SizedBox(height: 10),
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: const Color(0xFFF1F5F9),
                  borderRadius: BorderRadius.circular(10),
                ),
                child: const Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Icon(
                      Icons.info_outline,
                      size: 16,
                      color: Color(0xFF475569),
                    ),
                    SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        'Spending inside an existing category allowance lowers that remaining allowance instead of reducing paper capacity twice.',
                        style: TextStyle(
                          fontSize: 12,
                          color: Color(0xFF475569),
                          height: 1.35,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 16),

        // Unified Category Budget vs. Actual Bar Chart & Allowances
        CategoryComparisonBarChart(
          categories: data.categories,
          title: 'Category Allowances & Spending',
          subtitle: 'Monthly budget limits compared to actual net spending',
        ),
      ],
    );
  }
}

class _DashboardYearlyView extends StatelessWidget {
  const _DashboardYearlyView({
    required this.overview,
    required this.onSelectMonth,
  });

  final YearlyOverviewData overview;
  final ValueChanged<String> onSelectMonth;

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 92),
      children: <Widget>[
        // Yearly Summary Hero Card
        Container(
          key: const Key('yearly_summary_hero'),
          padding: const EdgeInsets.all(20),
          decoration: BoxDecoration(
            gradient: const LinearGradient(
              colors: <Color>[Color(0xFF0F172A), Color(0xFF1E293B)],
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
            ),
            borderRadius: BorderRadius.circular(20),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: <Widget>[
                  Text(
                    '${overview.year} Annual Cashflow',
                    style: const TextStyle(
                      color: Color(0xFFCBD5E1),
                      fontSize: 14,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 4,
                    ),
                    decoration: BoxDecoration(
                      color: const Color(0x3314B8A6),
                      borderRadius: BorderRadius.circular(20),
                    ),
                    child: Text(
                      'Savings ${overview.savingsRatePct}%',
                      key: const Key('yearly_savings_rate'),
                      style: const TextStyle(
                        color: Color(0xFF5EEAD4),
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 14),
              Row(
                children: <Widget>[
                  Expanded(
                    child: _YearlyKpiMetric(
                      label: 'Total Income',
                      value: formatUsd(overview.totalIncome),
                      valueColor: const Color(0xFF5EEAD4),
                    ),
                  ),
                  Expanded(
                    child: _YearlyKpiMetric(
                      label: 'Net Expenses',
                      value: formatUsd(overview.totalExpenses),
                      valueColor: Colors.white,
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 12),
              Row(
                children: <Widget>[
                  Expanded(
                    child: _YearlyKpiMetric(
                      label: 'Paper Invested',
                      value: formatUsd(overview.totalPaperCommitments),
                      valueColor: const Color(0xFFC4B5FD),
                    ),
                  ),
                  Expanded(
                    child: _YearlyKpiMetric(
                      label: 'Reserve Saved',
                      value: formatUsd(overview.totalReserve),
                      valueColor: const Color(0xFF93C5FD),
                    ),
                  ),
                ],
              ),
            ],
          ),
        ),
        const SizedBox(height: 16),

        // 12-Month Grouped Bar Chart
        YearlyCashflowBarChart(
          overview: overview,
          onSelectMonth: onSelectMonth,
        ),
        const SizedBox(height: 16),

        // Annual Category Breakdown Bar Chart
        CategoryComparisonBarChart(
          categories: overview.topCategories,
          title: '${overview.year} Spending by Category',
          subtitle: 'Annual category totals ready for trend & advisor analysis',
        ),
      ],
    );
  }
}

class _YearlyKpiMetric extends StatelessWidget {
  const _YearlyKpiMetric({
    required this.label,
    required this.value,
    required this.valueColor,
  });

  final String label;
  final String value;
  final Color valueColor;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(
          label,
          style: const TextStyle(
            color: Color(0xFF94A3B8),
            fontSize: 12,
            fontWeight: FontWeight.w500,
          ),
        ),
        const SizedBox(height: 3),
        Text(
          value,
          style: TextStyle(
            color: valueColor,
            fontSize: 19,
            fontWeight: FontWeight.w800,
          ),
        ),
      ],
    );
  }
}

class _WaterfallRow extends StatelessWidget {
  const _WaterfallRow({
    required this.label,
    required this.amount,
    this.isTotal = false,
    this.valueColor,
  });

  final String label;
  final String amount;
  final bool isTotal;
  final Color? valueColor;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 5),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        children: <Widget>[
          Expanded(
            child: Text(
              label,
              style: TextStyle(
                fontSize: isTotal ? 15 : 14,
                fontWeight: isTotal ? FontWeight.w700 : FontWeight.w500,
                color: isTotal
                    ? const Color(0xFF0F172A)
                    : const Color(0xFF334155),
              ),
            ),
          ),
          Text(
            amount,
            style: TextStyle(
              fontSize: isTotal ? 16 : 14,
              fontWeight: isTotal ? FontWeight.w800 : FontWeight.w600,
              color: valueColor ?? const Color(0xFF0F172A),
            ),
          ),
        ],
      ),
    );
  }
}

class _EditableCategoryRow {
  _EditableCategoryRow({
    required String category,
    required String limit,
  })  : categoryController = TextEditingController(text: category),
        limitController = TextEditingController(text: limit);

  final TextEditingController categoryController;
  final TextEditingController limitController;

  void dispose() {
    categoryController.dispose();
    limitController.dispose();
  }
}

class _EditMonthlyPlanSheet extends ConsumerStatefulWidget {
  const _EditMonthlyPlanSheet({
    required this.month,
    required this.initialReserve,
    required this.initialCategories,
  });

  final String month;
  final String initialReserve;
  final List<CategoryBreakdown> initialCategories;

  @override
  ConsumerState<_EditMonthlyPlanSheet> createState() =>
      _EditMonthlyPlanSheetState();
}

class _EditMonthlyPlanSheetState extends ConsumerState<_EditMonthlyPlanSheet> {
  final _formKey = GlobalKey<FormState>();
  late final TextEditingController _reserveController;
  late final List<_EditableCategoryRow> _rows;
  bool _saving = false;
  ApiError? _error;

  @override
  void initState() {
    super.initState();
    _reserveController = TextEditingController(text: widget.initialReserve);
    if (widget.initialCategories.isNotEmpty) {
      _rows = widget.initialCategories
          .map(
            (CategoryBreakdown c) => _EditableCategoryRow(
              category: c.category,
              limit: c.limitAmount,
            ),
          )
          .toList();
    } else {
      _rows = <_EditableCategoryRow>[
        _EditableCategoryRow(category: 'groceries', limit: '500.00'),
        _EditableCategoryRow(category: 'dining', limit: '300.00'),
      ];
    }
  }

  @override
  void dispose() {
    _reserveController.dispose();
    for (final row in _rows) {
      row.dispose();
    }
    super.dispose();
  }

  void _addRow() {
    setState(() {
      _rows.add(_EditableCategoryRow(category: '', limit: '100.00'));
    });
  }

  void _removeRow(int index) {
    setState(() {
      final removed = _rows.removeAt(index);
      removed.dispose();
    });
  }

  String? _validateDecimal(String? value) {
    final trimmed = value?.trim() ?? '';
    final parsed = double.tryParse(trimmed);
    if (parsed == null || parsed < 0) {
      return 'Enter a valid USD amount (e.g. 200.00).';
    }
    return null;
  }

  Future<void> _save() async {
    if (!(_formKey.currentState?.validate() ?? false)) {
      return;
    }

    setState(() {
      _saving = true;
      _error = null;
    });

    final reserve = (double.tryParse(_reserveController.text.trim()) ?? 0)
        .toStringAsFixed(2);
    final limits = <CategoryLimitItem>[];
    for (final row in _rows) {
      final cat = row.categoryController.text.trim().toLowerCase();
      if (cat.isEmpty) continue;
      final amt = (double.tryParse(row.limitController.text.trim()) ?? 0)
          .toStringAsFixed(2);
      limits.add(CategoryLimitItem(category: cat, limitAmount: amt));
    }

    try {
      await ref.read(dashboardProvider.notifier).saveMonthlyPlan(
            reserveContribution: reserve,
            categoryLimits: limits,
          );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ApiError catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e;
      });
    } finally {
      if (mounted) {
        setState(() {
          _saving = false;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final bottomInset = MediaQuery.of(context).viewInsets.bottom;

    return Padding(
      padding: EdgeInsets.fromLTRB(20, 20, 20, bottomInset + 20),
      child: SingleChildScrollView(
        child: Form(
          key: _formKey,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              Text(
                'Monthly Plan (${widget.month})',
                style: const TextStyle(
                  fontSize: 18,
                  fontWeight: FontWeight.w700,
                  color: Color(0xFF0F172A),
                ),
              ),
              const SizedBox(height: 6),
              const Text(
                'Set how much to hold in cash reserve and cap monthly category spending.',
                style: TextStyle(fontSize: 13, color: Color(0xFF64748B)),
              ),
              const SizedBox(height: 16),
              if (_error != null) ...<Widget>[
                Container(
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: const Color(0xFFFEF2F2),
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: const Color(0xFFFECACA)),
                  ),
                  child: Text(
                    '${_error!.message}'
                    '${_error!.field != null ? ' (field: ${_error!.field})' : ''}'
                    '${_error!.requestId != null ? ' · req: ${_error!.requestId}' : ''}',
                    style: const TextStyle(
                      color: Color(0xFF991B1B),
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                const SizedBox(height: 14),
              ],
              TextFormField(
                key: const Key('plan_reserve_field'),
                controller: _reserveController,
                keyboardType:
                    const TextInputType.numberWithOptions(decimal: true),
                decoration: const InputDecoration(
                  labelText: 'Reserve Contribution (USD)',
                  prefixText: '\$ ',
                ),
                validator: _validateDecimal,
              ),
              const SizedBox(height: 16),
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: <Widget>[
                  const Text(
                    'Category Limits',
                    style: TextStyle(
                      fontSize: 14,
                      fontWeight: FontWeight.w700,
                      color: Color(0xFF0F172A),
                    ),
                  ),
                  TextButton.icon(
                    onPressed: _saving ? null : _addRow,
                    icon: const Icon(Icons.add, size: 18),
                    label: const Text('Add Category'),
                  ),
                ],
              ),
              ...List<Widget>.generate(_rows.length, (int index) {
                final row = _rows[index];
                return Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: Row(
                    children: <Widget>[
                      Expanded(
                        flex: 3,
                        child: TextFormField(
                          controller: row.categoryController,
                          decoration: const InputDecoration(
                            labelText: 'Category',
                            hintText: 'groceries',
                          ),
                          validator: (String? v) {
                            if (v == null || v.trim().isEmpty) {
                              return 'Required';
                            }
                            return null;
                          },
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        flex: 2,
                        child: TextFormField(
                          controller: row.limitController,
                          keyboardType: const TextInputType.numberWithOptions(
                            decimal: true,
                          ),
                          decoration: const InputDecoration(
                            labelText: 'Limit',
                            prefixText: '\$ ',
                          ),
                          validator: _validateDecimal,
                        ),
                      ),
                      IconButton(
                        tooltip: 'Remove category',
                        icon: const Icon(
                          Icons.close,
                          size: 18,
                          color: Color(0xFF64748B),
                        ),
                        onPressed: _saving ? null : () => _removeRow(index),
                      ),
                    ],
                  ),
                );
              }),
              const SizedBox(height: 12),
              FilledButton(
                key: const Key('plan_save_button'),
                onPressed: _saving ? null : _save,
                child: _saving
                    ? const SizedBox(
                        width: 20,
                        height: 20,
                        child: CircularProgressIndicator(
                          strokeWidth: 2.2,
                          color: Colors.white,
                        ),
                      )
                    : const Text('Save Monthly Plan'),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
