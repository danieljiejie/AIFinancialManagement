import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../models.dart';

/// A single slice in [BudgetAllocationDonutChart].
@immutable
class AllocationSlice {
  const AllocationSlice({
    required this.label,
    required this.value,
    required this.color,
  });

  final String label;
  final double value;
  final Color color;
}

/// Interactive Donut/Pie chart visualizing how monthly income is allocated
/// across expenses, remaining allowances, reserve contribution, paper
/// commitments, and available paper-trading capacity.
class BudgetAllocationDonutChart extends StatefulWidget {
  const BudgetAllocationDonutChart({
    super.key,
    required this.data,
  });

  final DashboardData data;

  @override
  State<BudgetAllocationDonutChart> createState() =>
      _BudgetAllocationDonutChartState();
}

class _BudgetAllocationDonutChartState
    extends State<BudgetAllocationDonutChart> {
  int? _selectedIndex;

  List<AllocationSlice> _buildSlices() {
    final candidates = <AllocationSlice>[
      AllocationSlice(
        label: 'Net Expenses',
        value: parseMoney(widget.data.netExpenses),
        color: const Color(0xFF334155),
      ),
      AllocationSlice(
        label: 'Allowances Left',
        value: parseMoney(widget.data.remainingAllowances),
        color: const Color(0xFFF59E0B),
      ),
      AllocationSlice(
        label: 'Reserve',
        value: parseMoney(widget.data.reserveContribution),
        color: const Color(0xFF2563EB),
      ),
      AllocationSlice(
        label: 'Paper Orders',
        value: parseMoney(widget.data.paperCommitments),
        color: const Color(0xFF7C3AED),
      ),
      AllocationSlice(
        label: 'Available Budget',
        value: parseMoney(widget.data.remainingCapacity),
        color: const Color(0xFF0F766E),
      ),
    ];
    return candidates.where((AllocationSlice s) => s.value > 0).toList();
  }

  @override
  Widget build(BuildContext context) {
    final slices = _buildSlices();
    final total = slices.fold<double>(
      0.0,
      (double sum, AllocationSlice s) => sum + s.value,
    );
    final selected = (_selectedIndex != null && _selectedIndex! < slices.length)
        ? slices[_selectedIndex!]
        : null;

    return Container(
      key: const Key('budget_allocation_donut_card'),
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
                'Income Allocation',
                style: TextStyle(
                  fontSize: 16,
                  fontWeight: FontWeight.w700,
                  color: Color(0xFF0F172A),
                ),
              ),
              Text(
                'Income ${formatUsd(widget.data.postedIncome)}',
                style: const TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                  color: Color(0xFF64748B),
                ),
              ),
            ],
          ),
          const SizedBox(height: 16),
          if (slices.isEmpty || total <= 0)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 20),
              child: Center(
                child: Text(
                  'Record income or expenses to see your budget allocation chart.',
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 13, color: Color(0xFF64748B)),
                ),
              ),
            )
          else ...<Widget>[
            Center(
              child: SizedBox(
                width: 184,
                height: 184,
                child: Stack(
                  alignment: Alignment.center,
                  children: <Widget>[
                    CustomPaint(
                      size: const Size(184, 184),
                      painter: _DonutChartPainter(
                        slices: slices,
                        total: total,
                        selectedIndex: _selectedIndex,
                      ),
                    ),
                    Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 26),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: <Widget>[
                          Text(
                            selected != null
                                ? selected.label
                                : 'Available',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            textAlign: TextAlign.center,
                            style: const TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.w600,
                              color: Color(0xFF64748B),
                            ),
                          ),
                          const SizedBox(height: 2),
                          Text(
                            selected != null
                                ? formatUsd(selected.value.toStringAsFixed(2))
                                : formatUsd(widget.data.remainingCapacity),
                            style: TextStyle(
                              fontSize: 17,
                              fontWeight: FontWeight.w800,
                              color: selected?.color ??
                                  const Color(0xFF0F766E),
                            ),
                          ),
                          const SizedBox(height: 2),
                          Text(
                            selected != null
                                ? '${((selected.value / total) * 100).toStringAsFixed(1)}%'
                                : '${((parseMoney(widget.data.remainingCapacity) / total) * 100).toStringAsFixed(1)}% free',
                            style: const TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.w600,
                              color: Color(0xFF475569),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 16),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: List<Widget>.generate(slices.length, (int i) {
                final slice = slices[i];
                final pct = ((slice.value / total) * 100).toStringAsFixed(0);
                final isSelected = _selectedIndex == i;
                return InkWell(
                  borderRadius: BorderRadius.circular(20),
                  onTap: () {
                    setState(() {
                      _selectedIndex = isSelected ? null : i;
                    });
                  },
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 6,
                    ),
                    decoration: BoxDecoration(
                      color: isSelected
                          ? const Color(0xFFF1F5F9)
                          : const Color(0xFFF8FAFC),
                      borderRadius: BorderRadius.circular(20),
                      border: Border.all(
                        color: isSelected
                            ? slice.color
                            : const Color(0xFFE2E8F0),
                        width: isSelected ? 1.5 : 1,
                      ),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: <Widget>[
                        Container(
                          width: 9,
                          height: 9,
                          decoration: BoxDecoration(
                            color: slice.color,
                            shape: BoxShape.circle,
                          ),
                        ),
                        const SizedBox(width: 6),
                        Text(
                          '${slice.label} · $pct%',
                          style: const TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                            color: Color(0xFF1E293B),
                          ),
                        ),
                      ],
                    ),
                  ),
                );
              }),
            ),
          ],
        ],
      ),
    );
  }
}

class _DonutChartPainter extends CustomPainter {
  _DonutChartPainter({
    required this.slices,
    required this.total,
    required this.selectedIndex,
  });

  final List<AllocationSlice> slices;
  final double total;
  final int? selectedIndex;

  @override
  void paint(Canvas canvas, Size size) {
    if (total <= 0 || slices.isEmpty) return;
    final center = Offset(size.width / 2, size.height / 2);
    final baseRadius = math.min(size.width, size.height) / 2 - 14;
    const gapRadians = 0.03;
    final totalGap = slices.length > 1 ? gapRadians * slices.length : 0.0;
    final usableSweep = math.max(0.0, (2 * math.pi) - totalGap);

    var startAngle = -math.pi / 2;
    for (var i = 0; i < slices.length; i++) {
      final slice = slices[i];
      final sweep = (slice.value / total) * usableSweep;
      final isSelected = selectedIndex == i;
      final strokeWidth = isSelected ? 26.0 : 21.0;

      final paint = Paint()
        ..color = slice.color
        ..style = PaintingStyle.stroke
        ..strokeWidth = strokeWidth
        ..strokeCap = StrokeCap.butt;

      canvas.drawArc(
        Rect.fromCircle(center: center, radius: baseRadius),
        startAngle,
        sweep,
        false,
        paint,
      );
      startAngle += sweep + (slices.length > 1 ? gapRadians : 0.0);
    }
  }

  @override
  bool shouldRepaint(covariant _DonutChartPainter oldDelegate) {
    return oldDelegate.slices != slices ||
        oldDelegate.total != total ||
        oldDelegate.selectedIndex != selectedIndex;
  }
}

/// Horizontal grouped bar chart comparing Budget Limit vs. Net Spent across
/// categories (works for both monthly and yearly category breakdowns).
class CategoryComparisonBarChart extends StatelessWidget {
  const CategoryComparisonBarChart({
    super.key,
    required this.categories,
    this.title = 'Category Budget vs. Actual',
    this.subtitle,
  });

  final List<CategoryBreakdown> categories;
  final String title;
  final String? subtitle;

  @override
  Widget build(BuildContext context) {
    double maxVal = 0.0;
    for (final c in categories) {
      if (c.limitValue > maxVal) maxVal = c.limitValue;
      if (c.netSpentValue > maxVal) maxVal = c.netSpentValue;
    }

    return Container(
      key: const Key('category_comparison_bar_card'),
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
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      title,
                      style: const TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.w700,
                        color: Color(0xFF0F172A),
                      ),
                    ),
                    if (subtitle != null) ...<Widget>[
                      const SizedBox(height: 2),
                      Text(
                        subtitle!,
                        style: const TextStyle(
                          fontSize: 12,
                          color: Color(0xFF64748B),
                        ),
                      ),
                    ],
                  ],
                ),
              ),
              const Row(
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  _TinyLegendDot(color: Color(0xFFCBD5E1), label: 'Limit'),
                  SizedBox(width: 10),
                  _TinyLegendDot(color: Color(0xFF0F766E), label: 'Spent'),
                ],
              ),
            ],
          ),
          const SizedBox(height: 14),
          if (categories.isEmpty || maxVal <= 0)
            const Text(
              'No category activity to visualize yet.',
              style: TextStyle(fontSize: 13, color: Color(0xFF64748B)),
            )
          else
            ...categories.map((CategoryBreakdown item) {
              final limitFrac = (item.limitValue / maxVal).clamp(0.0, 1.0);
              final spentFrac = (item.netSpentValue / maxVal).clamp(0.0, 1.0);
              final Color spentColor;
              if (item.isOverBudget || !item.budgeted) {
                spentColor = const Color(0xFFDC2626);
              } else if (item.progress >= 0.85) {
                spentColor = const Color(0xFFD97706);
              } else {
                spentColor = const Color(0xFF0F766E);
              }

              final displayName = item.category.isEmpty
                  ? 'Uncategorized'
                  : item.category[0].toUpperCase() + item.category.substring(1);

              return Padding(
                padding: const EdgeInsets.only(bottom: 14),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: <Widget>[
                        Row(
                          children: <Widget>[
                            Text(
                              displayName,
                              style: const TextStyle(
                                fontSize: 13,
                                fontWeight: FontWeight.w700,
                                color: Color(0xFF0F172A),
                              ),
                            ),
                            if (!item.budgeted) ...<Widget>[
                              const SizedBox(width: 6),
                              Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 6,
                                  vertical: 1,
                                ),
                                decoration: BoxDecoration(
                                  color: const Color(0xFFFEE2E2),
                                  borderRadius: BorderRadius.circular(8),
                                ),
                                child: const Text(
                                  'Unbudgeted',
                                  style: TextStyle(
                                    fontSize: 10,
                                    fontWeight: FontWeight.w700,
                                    color: Color(0xFFB91C1C),
                                  ),
                                ),
                              ),
                            ],
                          ],
                        ),
                        Text(
                          item.limitValue > 0
                              ? '${formatUsd(item.netSpent)} / ${formatUsd(item.limitAmount)}'
                              : formatUsd(item.netSpent),
                          style: const TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                            color: Color(0xFF475569),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 6),
                    // Limit bar
                    if (item.limitValue > 0) ...<Widget>[
                      _HorizontalBarTrack(
                        fraction: limitFrac,
                        color: const Color(0xFFCBD5E1),
                        height: 7,
                      ),
                      const SizedBox(height: 4),
                    ],
                    // Actual spent bar
                    _HorizontalBarTrack(
                      fraction: spentFrac,
                      color: spentColor,
                      height: 9,
                    ),
                    const SizedBox(height: 4),
                    Text(
                      item.isOverBudget
                          ? 'Over allowance (remaining ${formatUsd(item.remainingAllowance)})'
                          : (item.budgeted
                              ? '${formatUsd(item.remainingAllowance)} remaining'
                              : 'Unbudgeted spending reduces paper capacity'),
                      style: TextStyle(
                        fontSize: 12,
                        color: (item.isOverBudget || !item.budgeted)
                            ? const Color(0xFFB91C1C)
                            : const Color(0xFF64748B),
                      ),
                    ),
                  ],
                ),
              );
            }),
        ],
      ),
    );
  }
}

class _HorizontalBarTrack extends StatelessWidget {
  const _HorizontalBarTrack({
    required this.fraction,
    required this.color,
    required this.height,
  });

  final double fraction;
  final Color color;
  final double height;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        final width = constraints.maxWidth * fraction;
        return Container(
          height: height,
          width: constraints.maxWidth,
          decoration: BoxDecoration(
            color: const Color(0xFFF1F5F9),
            borderRadius: BorderRadius.circular(6),
          ),
          alignment: Alignment.centerLeft,
          child: Container(
            height: height,
            width: fraction > 0 ? math.max(4.0, width) : 0,
            decoration: BoxDecoration(
              color: color,
              borderRadius: BorderRadius.circular(6),
            ),
          ),
        );
      },
    );
  }
}

/// Interactive 12-month grouped vertical bar chart comparing Income, Expenses,
/// and Paper Commitments across Jan–Dec. Tapping any month column highlights
/// its exact metrics and provides a button to open that month's detail.
class YearlyCashflowBarChart extends StatefulWidget {
  const YearlyCashflowBarChart({
    super.key,
    required this.overview,
    required this.onSelectMonth,
  });

  final YearlyOverviewData overview;
  final ValueChanged<String> onSelectMonth;

  @override
  State<YearlyCashflowBarChart> createState() => _YearlyCashflowBarChartState();
}

class _YearlyCashflowBarChartState extends State<YearlyCashflowBarChart> {
  static const List<String> _monthShortNames = <String>[
    'J',
    'F',
    'M',
    'A',
    'M',
    'J',
    'J',
    'A',
    'S',
    'O',
    'N',
    'D',
  ];

  int? _focusedIndex;

  @override
  void initState() {
    super.initState();
    _focusedIndex = _defaultFocusIndex();
  }

  @override
  void didUpdateWidget(covariant YearlyCashflowBarChart oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.overview.year != widget.overview.year) {
      _focusedIndex = _defaultFocusIndex();
    }
  }

  int? _defaultFocusIndex() {
    for (var i = widget.overview.months.length - 1; i >= 0; i--) {
      if (widget.overview.months[i].hasActivity) {
        return i;
      }
    }
    return widget.overview.months.isNotEmpty ? 0 : null;
  }

  @override
  Widget build(BuildContext context) {
    final months = widget.overview.months;
    var maxValue = 0.0;
    for (final m in months) {
      final inc = parseMoney(m.postedIncome);
      final exp = parseMoney(m.netExpenses);
      final pap = parseMoney(m.paperCommitments);
      if (inc > maxValue) maxValue = inc;
      if (exp > maxValue) maxValue = exp;
      if (pap > maxValue) maxValue = pap;
    }

    final focused =
        (_focusedIndex != null && _focusedIndex! < months.length)
            ? months[_focusedIndex!]
            : null;

    return Container(
      key: const Key('yearly_cashflow_bar_card'),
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
              Text(
                '${widget.overview.year} Monthly Cashflow',
                style: const TextStyle(
                  fontSize: 16,
                  fontWeight: FontWeight.w700,
                  color: Color(0xFF0F172A),
                ),
              ),
              if (maxValue > 0)
                Text(
                  'Peak ${formatUsd(maxValue.toStringAsFixed(0))}',
                  style: const TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                    color: Color(0xFF64748B),
                  ),
                ),
            ],
          ),
          const SizedBox(height: 10),
          const Wrap(
            spacing: 14,
            runSpacing: 6,
            children: <Widget>[
              _TinyLegendDot(color: Color(0xFF0F766E), label: 'Income'),
              _TinyLegendDot(color: Color(0xFF334155), label: 'Expenses'),
              _TinyLegendDot(color: Color(0xFF7C3AED), label: 'Paper'),
            ],
          ),
          const SizedBox(height: 16),
          SizedBox(
            height: 170,
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: List<Widget>.generate(months.length, (int idx) {
                final m = months[idx];
                final isFocused = _focusedIndex == idx;
                final incH = maxValue > 0
                    ? (parseMoney(m.postedIncome) / maxValue) * 124
                    : 0.0;
                final expH = maxValue > 0
                    ? (parseMoney(m.netExpenses) / maxValue) * 124
                    : 0.0;
                final papH = maxValue > 0
                    ? (parseMoney(m.paperCommitments) / maxValue) * 124
                    : 0.0;
                final label = idx < _monthShortNames.length
                    ? _monthShortNames[idx]
                    : '${idx + 1}';

                return Expanded(
                  child: GestureDetector(
                    key: Key('yearly_bar_${m.month}'),
                    behavior: HitTestBehavior.opaque,
                    onTap: () {
                      setState(() {
                        _focusedIndex = idx;
                      });
                    },
                    child: Container(
                      margin: const EdgeInsets.symmetric(horizontal: 1.5),
                      padding: const EdgeInsets.only(top: 6, bottom: 4),
                      decoration: BoxDecoration(
                        color: isFocused
                            ? const Color(0xFFF0FDFA)
                            : Colors.transparent,
                        borderRadius: BorderRadius.circular(8),
                      ),
                      child: Column(
                        mainAxisAlignment: MainAxisAlignment.end,
                        children: <Widget>[
                          SizedBox(
                            height: 128,
                            child: Row(
                              mainAxisAlignment: MainAxisAlignment.center,
                              crossAxisAlignment: CrossAxisAlignment.end,
                              children: <Widget>[
                                _MiniVerticalBar(
                                  height: incH,
                                  color: const Color(0xFF0F766E),
                                ),
                                const SizedBox(width: 1.5),
                                _MiniVerticalBar(
                                  height: expH,
                                  color: const Color(0xFF334155),
                                ),
                                const SizedBox(width: 1.5),
                                _MiniVerticalBar(
                                  height: papH,
                                  color: const Color(0xFF7C3AED),
                                ),
                              ],
                            ),
                          ),
                          const SizedBox(height: 6),
                          Text(
                            label,
                            style: TextStyle(
                              fontSize: 11,
                              fontWeight:
                                  isFocused ? FontWeight.w800 : FontWeight.w600,
                              color: isFocused
                                  ? const Color(0xFF0F766E)
                                  : const Color(0xFF64748B),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                );
              }),
            ),
          ),
          if (focused != null) ...<Widget>[
            const SizedBox(height: 14),
            Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: const Color(0xFFF8FAFC),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: const Color(0xFFE2E8F0)),
              ),
              child: Row(
                children: <Widget>[
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          focused.month,
                          style: const TextStyle(
                            fontSize: 13,
                            fontWeight: FontWeight.w800,
                            color: Color(0xFF0F172A),
                          ),
                        ),
                        const SizedBox(height: 3),
                        Text(
                          'In ${formatUsd(focused.postedIncome)} · Out ${formatUsd(focused.netExpenses)} · Paper ${formatUsd(focused.paperCommitments)}',
                          style: const TextStyle(
                            fontSize: 12,
                            color: Color(0xFF475569),
                          ),
                        ),
                      ],
                    ),
                  ),
                  TextButton(
                    key: const Key('yearly_open_month_button'),
                    onPressed: () => widget.onSelectMonth(focused.month),
                    child: const Text('Inspect'),
                  ),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _MiniVerticalBar extends StatelessWidget {
  const _MiniVerticalBar({
    required this.height,
    required this.color,
  });

  final double height;
  final Color color;

  @override
  Widget build(BuildContext context) {
    final double displayHeight = height > 0 ? math.max(3.0, height) : 2.0;
    return Container(
      width: 5,
      height: displayHeight,
      decoration: BoxDecoration(
        color: height > 0 ? color : const Color(0xFFE2E8F0),
        borderRadius: BorderRadius.circular(3),
      ),
    );
  }
}

class _TinyLegendDot extends StatelessWidget {
  const _TinyLegendDot({
    required this.color,
    required this.label,
  });

  final Color color;
  final String label;

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Container(
          width: 8,
          height: 8,
          decoration: BoxDecoration(color: color, shape: BoxShape.circle),
        ),
        const SizedBox(width: 5),
        Text(
          label,
          style: const TextStyle(
            fontSize: 11,
            fontWeight: FontWeight.w600,
            color: Color(0xFF475569),
          ),
        ),
      ],
    );
  }
}
