import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:intl/intl.dart';

import '../models.dart';
import '../providers.dart';

@immutable
class OrderStatusPresentation {
  const OrderStatusPresentation({
    required this.label,
    required this.background,
    required this.foreground,
    required this.icon,
  });

  final String label;
  final Color background;
  final Color foreground;
  final IconData icon;
}

OrderStatusPresentation presentOrderStatus(String status) {
  switch (status.toUpperCase()) {
    case 'FILLED':
      return const OrderStatusPresentation(
        label: 'Filled',
        background: Color(0xFFDCFCE7),
        foreground: Color(0xFF166534),
        icon: Icons.check_circle_outline,
      );
    case 'PARTIAL':
      return const OrderStatusPresentation(
        label: 'Partial fill',
        background: Color(0xFFCCFBF1),
        foreground: Color(0xFF0F766E),
        icon: Icons.hourglass_top_outlined,
      );
    case 'SUBMITTED':
      return const OrderStatusPresentation(
        label: 'Submitted',
        background: Color(0xFFDBEAFE),
        foreground: Color(0xFF1D4ED8),
        icon: Icons.schedule,
      );
    case 'SUBMITTING':
      return const OrderStatusPresentation(
        label: 'Submitting',
        background: Color(0xFFDBEAFE),
        foreground: Color(0xFF1E40AF),
        icon: Icons.autorenew,
      );
    case 'QUEUED':
      return const OrderStatusPresentation(
        label: 'Queued',
        background: Color(0xFFF1F5F9),
        foreground: Color(0xFF334155),
        icon: Icons.schedule,
      );
    case 'WAITING_MARKET':
      return const OrderStatusPresentation(
        label: 'Waiting market',
        background: Color(0xFFE0E7FF),
        foreground: Color(0xFF3730A3),
        icon: Icons.access_time_outlined,
      );
    case 'UNKNOWN':
      return const OrderStatusPresentation(
        label: 'Reconciling',
        background: Color(0xFFFEF3C7),
        foreground: Color(0xFF92400E),
        icon: Icons.help_outline,
      );
    case 'REVIEW':
      return const OrderStatusPresentation(
        label: 'Needs review',
        background: Color(0xFFFEE2E2),
        foreground: Color(0xFF991B1B),
        icon: Icons.warning_amber_rounded,
      );
    case 'SKIPPED':
      return const OrderStatusPresentation(
        label: 'Skipped',
        background: Color(0xFFFEF3C7),
        foreground: Color(0xFF92400E),
        icon: Icons.skip_next_outlined,
      );
    case 'CANCELED':
      return const OrderStatusPresentation(
        label: 'Canceled',
        background: Color(0xFFE2E8F0),
        foreground: Color(0xFF475569),
        icon: Icons.cancel_outlined,
      );
    case 'EXPIRED':
      return const OrderStatusPresentation(
        label: 'Expired',
        background: Color(0xFFE2E8F0),
        foreground: Color(0xFF475569),
        icon: Icons.schedule,
      );
    case 'REJECTED':
      return const OrderStatusPresentation(
        label: 'Rejected',
        background: Color(0xFFFEE2E2),
        foreground: Color(0xFFB91C1C),
        icon: Icons.block_outlined,
      );
    default:
      return OrderStatusPresentation(
        label: status,
        background: const Color(0xFFF1F5F9),
        foreground: const Color(0xFF334155),
        icon: Icons.info_outline,
      );
  }
}

/// Returns a clear user-facing explanation and concrete next step for statuses
/// that require attention or explain why an occurrence did not execute.
String? explainOrderNextAction(ExecutionOrder order) {
  final reservedText = formatUsd(order.reservedAmount);
  switch (order.status.toUpperCase()) {
    case 'REVIEW':
      return 'Broker lookup stayed inconclusive after retries. $reservedText remains reserved to prevent double-spending, and automated submission has stopped for this occurrence. Next step: inspect broker order records with client order ID ${order.clientOrderId} before resolving.';
    case 'UNKNOWN':
      return 'Submission outcome is not yet confirmed. $reservedText stays reserved while the worker automatically reconciles using client order ID ${order.clientOrderId}.';
    case 'SKIPPED':
      final code = order.reasonCode?.toUpperCase() ?? '';
      switch (code) {
        case 'PLAN_MISSING':
          return 'Skipped because no monthly spending plan was set for ${order.budgetMonth}. Next step: create a monthly plan on the Dashboard before the next scheduled run.';
        case 'BUDGET_LOW':
          return 'Skipped because remaining paper budget was below ${formatUsd(order.requestedAmount)}. Next step: adjust your monthly plan or lower your weekly DCA amount.';
        case 'CAP_EXCEEDED':
          return 'Skipped because this purchase would exceed your monthly DCA cap. Next step: raise the cap in Rule settings if you want additional purchases this month.';
        case 'BUYING_POWER_LOW':
          return 'Skipped because paper broker buying power was insufficient before dispatch. Next step: check your paper broker balance before the next weekly window.';
        default:
          final reason = order.reasonMessage;
          if (reason != null && reason.isNotEmpty) {
            return '$reason Next step: review your Dashboard budget and Weekly Rule settings.';
          }
          return 'This scheduled occurrence was skipped and no funds were reserved. Next step: review your Dashboard budget and Weekly Rule settings.';
      }
    case 'REJECTED':
      final reason = order.reasonMessage;
      return '${reason != null && reason.isNotEmpty ? '$reason ' : ''}Unused reservation has been released. Next step: verify the eligible ETF symbol and paper broker status.';
    default:
      return null;
  }
}

class OrdersScreen extends ConsumerWidget {
  const OrdersScreen({super.key, this.onOrderSelected});

  /// Optional navigation override primarily useful in standalone widget tests.
  final void Function(ExecutionOrder order)? onOrderSelected;

  static const List<MapEntry<String?, String>> _filters =
      <MapEntry<String?, String>>[
    MapEntry<String?, String>(null, 'All'),
    MapEntry<String?, String>('FILLED', 'Filled'),
    MapEntry<String?, String>('REVIEW', 'Needs review'),
    MapEntry<String?, String>('SKIPPED', 'Skipped'),
    MapEntry<String?, String>('UNKNOWN', 'Reconciling'),
  ];

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final activeFilter = ref.watch(orderStatusFilterProvider);
    final ordersAsync = ref.watch(ordersProvider);

    return Scaffold(
      appBar: AppBar(
        title: const Text('Orders'),
        actions: <Widget>[
          IconButton(
            tooltip: 'Refresh orders',
            icon: const Icon(Icons.refresh),
            onPressed: () => ref.read(ordersProvider.notifier).refresh(),
          ),
        ],
      ),
      body: Column(
        children: <Widget>[
          SizedBox(
            height: 52,
            child: ListView.separated(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
              scrollDirection: Axis.horizontal,
              itemCount: _filters.length,
              separatorBuilder: (BuildContext context, int index) =>
                  const SizedBox(width: 8),
              itemBuilder: (BuildContext context, int index) {
                final entry = _filters[index];
                final isSelected = activeFilter == entry.key;
                return FilterChip(
                  selected: isSelected,
                  label: Text(entry.value),
                  onSelected: (_) {
                    ref
                        .read(orderStatusFilterProvider.notifier)
                        .setStatus(entry.key);
                  },
                );
              },
            ),
          ),
          Expanded(
            child: ordersAsync.when(
              loading: () => const Center(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: <Widget>[
                    CircularProgressIndicator(),
                    SizedBox(height: 12),
                    Text(
                      'Loading order history...',
                      style: TextStyle(fontSize: 14, color: Color(0xFF475569)),
                    ),
                  ],
                ),
              ),
              error: (Object error, StackTrace _) {
                final apiError = error is ApiError ? error : null;
                return Center(
                  child: Padding(
                    padding: const EdgeInsets.all(24),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: <Widget>[
                        const Icon(
                          Icons.error_outline,
                          size: 40,
                          color: Color(0xFFB91C1C),
                        ),
                        const SizedBox(height: 12),
                        Text(
                          apiError?.message ?? error.toString(),
                          textAlign: TextAlign.center,
                        ),
                        const SizedBox(height: 16),
                        FilledButton(
                          onPressed: () =>
                              ref.read(ordersProvider.notifier).refresh(),
                          child: const Text('Retry'),
                        ),
                      ],
                    ),
                  ),
                );
              },
              data: (List<ExecutionOrder> orders) {
                if (orders.isEmpty) {
                  return const Center(
                    child: Padding(
                      padding: EdgeInsets.all(24),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: <Widget>[
                          Icon(
                            Icons.history_outlined,
                            size: 44,
                            color: Color(0xFF64748B),
                          ),
                          SizedBox(height: 12),
                          Text(
                            'No orders yet',
                            style: TextStyle(
                              fontSize: 16,
                              fontWeight: FontWeight.w700,
                              color: Color(0xFF0F172A),
                            ),
                          ),
                          SizedBox(height: 6),
                          Text(
                            'Scheduled weekly purchases and skipped occurrences will appear here with a full audit timeline.',
                            textAlign: TextAlign.center,
                            style: TextStyle(
                              fontSize: 13,
                              color: Color(0xFF475569),
                            ),
                          ),
                        ],
                      ),
                    ),
                  );
                }

                return RefreshIndicator(
                  onRefresh: () => ref.read(ordersProvider.notifier).refresh(),
                  child: ListView.separated(
                    padding: const EdgeInsets.all(16),
                    itemCount: orders.length,
                    separatorBuilder: (BuildContext context, int index) =>
                        const SizedBox(height: 12),
                    itemBuilder: (BuildContext context, int index) {
                      final order = orders[index];
                      return _OrderSummaryCard(
                        order: order,
                        onTap: () {
                          if (onOrderSelected != null) {
                            onOrderSelected!(order);
                          } else {
                            context.push('/orders/${order.id}');
                          }
                        },
                      );
                    },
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

class _OrderSummaryCard extends StatelessWidget {
  const _OrderSummaryCard({
    required this.order,
    required this.onTap,
  });

  final ExecutionOrder order;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final statusStyle = presentOrderStatus(order.status);
    final explanation = explainOrderNextAction(order);
    final scheduledLabel = DateFormat('MMM d, yyyy · HH:mm')
        .format(order.scheduledFor.toLocal());

    return InkWell(
      key: Key('order_card_${order.id}'),
      onTap: onTap,
      borderRadius: BorderRadius.circular(16),
      child: Container(
        padding: const EdgeInsets.all(16),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(16),
          border: Border.all(
            color: order.status == 'REVIEW'
                ? const Color(0xFFFCA5A5)
                : const Color(0xFFE2E8F0),
          ),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              children: <Widget>[
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text(
                        'Buy ${order.symbol} · ${formatUsd(order.requestedAmount)}',
                        style: const TextStyle(
                          fontSize: 16,
                          fontWeight: FontWeight.w700,
                          color: Color(0xFF0F172A),
                        ),
                      ),
                      const SizedBox(height: 3),
                      Text(
                        '$scheduledLabel · ${order.budgetMonth}',
                        style: const TextStyle(
                          fontSize: 12,
                          color: Color(0xFF64748B),
                        ),
                      ),
                    ],
                  ),
                ),
                _OrderStatusBadge(presentation: statusStyle),
              ],
            ),
            const SizedBox(height: 12),
            Row(
              children: <Widget>[
                _MiniAmountPill(
                  label: 'Reserved',
                  value: formatUsd(order.reservedAmount),
                ),
                const SizedBox(width: 10),
                _MiniAmountPill(
                  label: 'Filled',
                  value: formatUsd(order.filledAmount),
                ),
                const Spacer(),
                const Icon(
                  Icons.chevron_right_rounded,
                  color: Color(0xFF94A3B8),
                ),
              ],
            ),
            if (explanation != null) ...<Widget>[
              const SizedBox(height: 12),
              _OrderExplanationBanner(
                status: order.status,
                reasonCode: order.reasonCode,
                text: explanation,
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _OrderStatusBadge extends StatelessWidget {
  const _OrderStatusBadge({required this.presentation});

  final OrderStatusPresentation presentation;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: presentation.background,
        borderRadius: BorderRadius.circular(20),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Icon(presentation.icon, size: 14, color: presentation.foreground),
          const SizedBox(width: 5),
          Text(
            presentation.label,
            style: TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w700,
              color: presentation.foreground,
            ),
          ),
        ],
      ),
    );
  }
}

class _MiniAmountPill extends StatelessWidget {
  const _MiniAmountPill({
    required this.label,
    required this.value,
  });

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: const Color(0xFFF8FAFC),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: const Color(0xFFE2E8F0)),
      ),
      child: RichText(
        text: TextSpan(
          children: <TextSpan>[
            TextSpan(
              text: '$label ',
              style: const TextStyle(
                fontSize: 12,
                color: Color(0xFF64748B),
              ),
            ),
            TextSpan(
              text: value,
              style: const TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w700,
                color: Color(0xFF0F172A),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _OrderExplanationBanner extends StatelessWidget {
  const _OrderExplanationBanner({
    required this.status,
    required this.text,
    this.reasonCode,
  });

  final String status;
  final String text;
  final String? reasonCode;

  @override
  Widget build(BuildContext context) {
    final bool isReview = status.toUpperCase() == 'REVIEW' ||
        status.toUpperCase() == 'REJECTED';
    final bg = isReview ? const Color(0xFFFEF2F2) : const Color(0xFFFFFBEB);
    final border =
        isReview ? const Color(0xFFFECACA) : const Color(0xFFFDE68A);
    final fg = isReview ? const Color(0xFF991B1B) : const Color(0xFF92400E);

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          if (reasonCode != null && reasonCode!.isNotEmpty) ...<Widget>[
            Text(
              reasonCode!,
              style: TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w800,
                color: fg,
                letterSpacing: 0.4,
              ),
            ),
            const SizedBox(height: 4),
          ],
          Text(
            text,
            style: TextStyle(
              fontSize: 12.5,
              color: fg,
              height: 1.4,
            ),
          ),
        ],
      ),
    );
  }
}

class OrderDetailScreen extends ConsumerWidget {
  const OrderDetailScreen({
    super.key,
    required this.orderId,
  });

  final String orderId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final detailAsync = ref.watch(orderDetailProvider(orderId));

    return Scaffold(
      appBar: AppBar(
        title: const Text('Order Detail'),
        actions: <Widget>[
          IconButton(
            tooltip: 'Refresh order',
            icon: const Icon(Icons.refresh),
            onPressed: () => ref.invalidate(orderDetailProvider(orderId)),
          ),
        ],
      ),
      body: detailAsync.when(
        loading: () => const Center(child: CircularProgressIndicator()),
        error: (Object error, StackTrace _) {
          final apiError = error is ApiError ? error : null;
          return Center(
            child: Padding(
              padding: const EdgeInsets.all(24),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  const Icon(
                    Icons.error_outline,
                    size: 40,
                    color: Color(0xFFB91C1C),
                  ),
                  const SizedBox(height: 12),
                  Text(
                    apiError?.message ?? error.toString(),
                    textAlign: TextAlign.center,
                  ),
                  const SizedBox(height: 16),
                  FilledButton(
                    onPressed: () =>
                        ref.invalidate(orderDetailProvider(orderId)),
                    child: const Text('Retry'),
                  ),
                ],
              ),
            ),
          );
        },
        data: (ExecutionOrder order) {
          final statusStyle = presentOrderStatus(order.status);
          final explanation = explainOrderNextAction(order);

          return ListView(
            padding: const EdgeInsets.all(16),
            children: <Widget>[
              // Header & Status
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
                        Text(
                          'Buy ${order.symbol}',
                          style: const TextStyle(
                            fontSize: 20,
                            fontWeight: FontWeight.w800,
                            color: Color(0xFF0F172A),
                          ),
                        ),
                        _OrderStatusBadge(presentation: statusStyle),
                      ],
                    ),
                    const SizedBox(height: 14),
                    Row(
                      children: <Widget>[
                        Expanded(
                          child: _AmountStat(
                            label: 'Requested',
                            value: formatUsd(order.requestedAmount),
                          ),
                        ),
                        Expanded(
                          child: _AmountStat(
                            label: 'Reserved',
                            value: formatUsd(order.reservedAmount),
                          ),
                        ),
                        Expanded(
                          child: _AmountStat(
                            label: 'Filled',
                            value: formatUsd(order.filledAmount),
                          ),
                        ),
                      ],
                    ),
                    if ((order.filledQty != null &&
                            (double.tryParse(order.filledQty!) ?? 0) > 0) ||
                        order.avgFillPrice != null) ...<Widget>[
                      const Divider(height: 22, color: Color(0xFFE2E8F0)),
                      Row(
                        children: <Widget>[
                          if (order.filledQty != null &&
                              (double.tryParse(order.filledQty!) ?? 0) > 0)
                            Expanded(
                              child: _AmountStat(
                                label: 'Filled Qty',
                                value: order.filledQty!,
                              ),
                            ),
                          if (order.avgFillPrice != null)
                            Expanded(
                              child: _AmountStat(
                                label: 'Avg Fill Price',
                                value: formatUsd(order.avgFillPrice!),
                              ),
                            ),
                        ],
                      ),
                    ],
                    if (explanation != null) ...<Widget>[
                      const SizedBox(height: 14),
                      _OrderExplanationBanner(
                        status: order.status,
                        reasonCode: order.reasonCode,
                        text: explanation,
                      ),
                    ],
                  ],
                ),
              ),
              const SizedBox(height: 16),

              // Identifiers & Traceability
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
                    const Text(
                      'Execution Identifiers',
                      style: TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w700,
                        color: Color(0xFF0F172A),
                      ),
                    ),
                    const SizedBox(height: 10),
                    _MetadataRow(
                      label: 'Client Order ID',
                      value: order.clientOrderId,
                    ),
                    _MetadataRow(
                      label: 'Broker Order ID',
                      value: order.brokerOrderId ?? 'Not confirmed yet',
                    ),
                    _MetadataRow(
                      label: 'Occurrence Key',
                      value: order.occurrenceKey,
                    ),
                    _MetadataRow(
                      label: 'Budget Month',
                      value: order.budgetMonth,
                    ),
                    if (order.rawBrokerStatus != null &&
                        order.rawBrokerStatus!.isNotEmpty)
                      _MetadataRow(
                        label: 'Raw Broker Status',
                        value: order.rawBrokerStatus!,
                      ),
                  ],
                ),
              ),
              const SizedBox(height: 16),

              // Chronological Event Timeline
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
                    const Text(
                      'Order Event Timeline',
                      style: TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w700,
                        color: Color(0xFF0F172A),
                      ),
                    ),
                    const SizedBox(height: 14),
                    if (order.events.isEmpty)
                      const Text(
                        'No transition events recorded yet.',
                        style: TextStyle(
                          fontSize: 13,
                          color: Color(0xFF64748B),
                        ),
                      )
                    else
                      ...List<Widget>.generate(order.events.length, (int i) {
                        final event = order.events[i];
                        final isLast = i == order.events.length - 1;
                        return _TimelineEventTile(
                          event: event,
                          isLast: isLast,
                        );
                      }),
                  ],
                ),
              ),
            ],
          );
        },
      ),
    );
  }
}

class _AmountStat extends StatelessWidget {
  const _AmountStat({
    required this.label,
    required this.value,
  });

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(
          label,
          style: const TextStyle(
            fontSize: 12,
            color: Color(0xFF64748B),
          ),
        ),
        const SizedBox(height: 4),
        Text(
          value,
          style: const TextStyle(
            fontSize: 16,
            fontWeight: FontWeight.w800,
            color: Color(0xFF0F172A),
          ),
        ),
      ],
    );
  }
}

class _MetadataRow extends StatelessWidget {
  const _MetadataRow({
    required this.label,
    required this.value,
  });

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 5),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          SizedBox(
            width: 126,
            child: Text(
              label,
              style: const TextStyle(
                fontSize: 12.5,
                color: Color(0xFF64748B),
              ),
            ),
          ),
          Expanded(
            child: SelectableText(
              value,
              style: const TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w600,
                color: Color(0xFF0F172A),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _TimelineEventTile extends StatelessWidget {
  const _TimelineEventTile({
    required this.event,
    required this.isLast,
  });

  final OrderEvent event;
  final bool isLast;

  @override
  Widget build(BuildContext context) {
    final toPresentation = presentOrderStatus(event.toStatus);
    final transitionLabel = event.fromStatus != null &&
            event.fromStatus!.isNotEmpty
        ? '${event.fromStatus} → ${event.toStatus}'
        : event.toStatus;
    final timestamp = DateFormat('MMM d, HH:mm:ss')
        .format(event.createdAt.toLocal());

    return IntrinsicHeight(
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          SizedBox(
            width: 24,
            child: Column(
              children: <Widget>[
                Container(
                  width: 12,
                  height: 12,
                  margin: const EdgeInsets.only(top: 4),
                  decoration: BoxDecoration(
                    color: toPresentation.foreground,
                    shape: BoxShape.circle,
                  ),
                ),
                if (!isLast)
                  Expanded(
                    child: Container(
                      width: 2,
                      color: const Color(0xFFCBD5E1),
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Padding(
              padding: EdgeInsets.only(bottom: isLast ? 0 : 16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: <Widget>[
                      Expanded(
                        child: Text(
                          transitionLabel,
                          style: const TextStyle(
                            fontSize: 13.5,
                            fontWeight: FontWeight.w700,
                            color: Color(0xFF0F172A),
                          ),
                        ),
                      ),
                      Text(
                        timestamp,
                        style: const TextStyle(
                          fontSize: 11.5,
                          color: Color(0xFF64748B),
                        ),
                      ),
                    ],
                  ),
                  if (event.reasonCode != null &&
                      event.reasonCode!.isNotEmpty) ...<Widget>[
                    const SizedBox(height: 3),
                    Text(
                      event.reasonCode!,
                      style: TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w700,
                        color: toPresentation.foreground,
                      ),
                    ),
                  ],
                  if (event.reasonMessage != null &&
                      event.reasonMessage!.isNotEmpty) ...<Widget>[
                    const SizedBox(height: 2),
                    Text(
                      event.reasonMessage!,
                      style: const TextStyle(
                        fontSize: 12.5,
                        color: Color(0xFF475569),
                      ),
                    ),
                  ],
                  if (event.correlationId != null &&
                      event.correlationId!.isNotEmpty) ...<Widget>[
                    const SizedBox(height: 3),
                    Text(
                      'Correlation ID: ${event.correlationId}',
                      style: const TextStyle(
                        fontSize: 11,
                        color: Color(0xFF64748B),
                      ),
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
}
