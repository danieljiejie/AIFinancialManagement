import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:intl/intl.dart';

import '../models.dart';
import '../providers.dart';

/// Opens the idempotent Add Ledger Entry bottom sheet from any screen
/// (used by both the Dashboard landing screen and the Ledger screen).
Future<void> showAddLedgerEntrySheet(
  BuildContext context,
  WidgetRef ref,
) async {
  final created = await showModalBottomSheet<bool>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: Colors.white,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
    ),
    builder: (BuildContext ctx) => const _AddLedgerEntrySheet(),
  );

  if (created == true && context.mounted) {
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(
        content: Text('Entry recorded and budget totals updated.'),
      ),
    );
  }
}

class LedgerScreen extends ConsumerWidget {
  const LedgerScreen({super.key});

  Future<void> _openAddEntrySheet(BuildContext context, WidgetRef ref) {
    return showAddLedgerEntrySheet(context, ref);
  }

  Future<void> _openReverseDialog(
    BuildContext context,
    WidgetRef ref,
    LedgerTransaction tx,
  ) async {
    final reversed = await showDialog<bool>(
      context: context,
      builder: (BuildContext ctx) => _ReverseTransactionDialog(transaction: tx),
    );

    if (reversed == true && context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Reversal appended and budget restored.'),
        ),
      );
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final month = ref.watch(selectedMonthProvider);
    final ledgerAsync = ref.watch(ledgerProvider);

    return Scaffold(
      appBar: AppBar(
        title: Text('Ledger · $month'),
        actions: <Widget>[
          IconButton(
            tooltip: 'Refresh ledger',
            icon: const Icon(Icons.refresh),
            onPressed: () => ref.read(ledgerProvider.notifier).refresh(),
          ),
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        key: const Key('ledger_add_entry_fab'),
        onPressed: () => _openAddEntrySheet(context, ref),
        icon: const Icon(Icons.add),
        label: const Text('Add Entry'),
      ),
      body: ledgerAsync.when(
        loading: () => const Center(
          child: CircularProgressIndicator(),
        ),
        error: (Object error, StackTrace _) {
          final apiErr = error is ApiError ? error : null;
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
                    apiErr?.message ?? error.toString(),
                    textAlign: TextAlign.center,
                  ),
                  const SizedBox(height: 16),
                  FilledButton(
                    onPressed: () =>
                        ref.read(ledgerProvider.notifier).refresh(),
                    child: const Text('Retry'),
                  ),
                ],
              ),
            ),
          );
        },
        data: (LedgerState ledger) {
          if (ledger.items.isEmpty) {
            return Center(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: <Widget>[
                    const Icon(
                      Icons.receipt_long_outlined,
                      size: 44,
                      color: Color(0xFF64748B),
                    ),
                    const SizedBox(height: 12),
                    Text(
                      'No entries recorded for $month',
                      style: const TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.w700,
                        color: Color(0xFF0F172A),
                      ),
                    ),
                    const SizedBox(height: 6),
                    const Text(
                      'Tap Add Entry to record income or expenses. Every write uses a stable Idempotency-Key so retries never duplicate.',
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 13, color: Color(0xFF475569)),
                    ),
                  ],
                ),
              ),
            );
          }

          return RefreshIndicator(
            onRefresh: () => ref.read(ledgerProvider.notifier).refresh(),
            child: ListView.separated(
              padding: const EdgeInsets.fromLTRB(16, 16, 16, 88),
              itemCount: ledger.items.length,
              separatorBuilder: (BuildContext context, int index) =>
                  const SizedBox(height: 10),
              itemBuilder: (BuildContext context, int index) {
                final tx = ledger.items[index];
                return _LedgerTransactionCard(
                  transaction: tx,
                  onReverse: tx.canReverse
                      ? () => _openReverseDialog(context, ref, tx)
                      : null,
                );
              },
            ),
          );
        },
      ),
    );
  }
}

class _LedgerTransactionCard extends StatelessWidget {
  const _LedgerTransactionCard({
    required this.transaction,
    this.onReverse,
  });

  final LedgerTransaction transaction;
  final VoidCallback? onReverse;

  @override
  Widget build(BuildContext context) {
    final bool isIncome = transaction.isIncome;
    final bool isReversal = transaction.isReversal;
    final bool isReversed = transaction.isReversed;

    final Color badgeBg;
    final Color badgeFg;
    final IconData icon;

    if (isReversal) {
      badgeBg = const Color(0xFFFEF3C7);
      badgeFg = const Color(0xFF92400E);
      icon = Icons.undo;
    } else if (isIncome) {
      badgeBg = const Color(0xFFCCFBF1);
      badgeFg = const Color(0xFF0F766E);
      icon = Icons.arrow_downward;
    } else {
      badgeBg = const Color(0xFFF1F5F9);
      badgeFg = const Color(0xFF334155);
      icon = Icons.arrow_upward;
    }

    final rawAmount = parseMoney(transaction.amount);
    final signedEffect = isIncome ? rawAmount : -rawAmount;
    final absAmountStr = rawAmount.abs().toStringAsFixed(2);
    final String formattedAmount;
    if (signedEffect > 0) {
      formattedAmount = formatUsd(absAmountStr, showPlus: true);
    } else if (signedEffect < 0) {
      formattedAmount = '−${formatUsd(absAmountStr)}';
    } else {
      formattedAmount = formatUsd(absAmountStr);
    }
    final bool isPositiveEffect = signedEffect > 0;

    final dateLabel = DateFormat('MMM d, yyyy · HH:mm')
        .format(transaction.occurredAt.toLocal());

    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: const Color(0xFFE2E8F0)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Container(
                width: 38,
                height: 38,
                decoration: BoxDecoration(
                  color: badgeBg,
                  borderRadius: BorderRadius.circular(10),
                ),
                child: Icon(icon, size: 20, color: badgeFg),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Row(
                      children: <Widget>[
                        Text(
                          transaction.category.isEmpty
                              ? 'Uncategorized'
                              : transaction.category[0].toUpperCase() +
                                  transaction.category.substring(1),
                          style: TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.w700,
                            color: isReversed
                                ? const Color(0xFF94A3B8)
                                : const Color(0xFF0F172A),
                            decoration: isReversed
                                ? TextDecoration.lineThrough
                                : TextDecoration.none,
                          ),
                        ),
                        if (isReversal) ...<Widget>[
                          const SizedBox(width: 8),
                          const _StatusPill(
                            label: 'Reversal',
                            background: Color(0xFFFEF3C7),
                            foreground: Color(0xFF92400E),
                          ),
                        ] else if (isReversed) ...<Widget>[
                          const SizedBox(width: 8),
                          const _StatusPill(
                            label: 'Reversed',
                            background: Color(0xFFE2E8F0),
                            foreground: Color(0xFF475569),
                          ),
                        ],
                      ],
                    ),
                    const SizedBox(height: 2),
                    Text(
                      '$dateLabel · ${transaction.budgetMonth}',
                      style: const TextStyle(
                        fontSize: 12,
                        color: Color(0xFF64748B),
                      ),
                    ),
                  ],
                ),
              ),
              Text(
                formattedAmount,
                style: TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w800,
                  color: isReversed
                      ? const Color(0xFF94A3B8)
                      : (isReversal
                          ? const Color(0xFF92400E)
                          : (isPositiveEffect
                              ? const Color(0xFF0F766E)
                              : const Color(0xFF0F172A))),
                  decoration: isReversed
                      ? TextDecoration.lineThrough
                      : TextDecoration.none,
                ),
              ),
            ],
          ),
          if ((transaction.note != null && transaction.note!.isNotEmpty) ||
              (transaction.reason != null &&
                  transaction.reason!.isNotEmpty)) ...<Widget>[
            const SizedBox(height: 8),
            Text(
              (transaction.note != null && transaction.note!.isNotEmpty)
                  ? transaction.note!
                  : 'Reason: ${transaction.reason!}',
              style: const TextStyle(
                fontSize: 13,
                color: Color(0xFF475569),
              ),
            ),
          ],
          if (onReverse != null) ...<Widget>[
            const SizedBox(height: 8),
            Align(
              alignment: Alignment.centerRight,
              child: TextButton.icon(
                key: Key('reverse_tx_${transaction.id}'),
                onPressed: onReverse,
                icon: const Icon(Icons.undo, size: 16),
                label: const Text('Reverse Entry'),
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _StatusPill extends StatelessWidget {
  const _StatusPill({
    required this.label,
    required this.background,
    required this.foreground,
  });

  final String label;
  final Color background;
  final Color foreground;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Text(
        label,
        style: TextStyle(
          fontSize: 11,
          fontWeight: FontWeight.w700,
          color: foreground,
        ),
      ),
    );
  }
}

class _AddLedgerEntrySheet extends ConsumerStatefulWidget {
  const _AddLedgerEntrySheet();

  @override
  ConsumerState<_AddLedgerEntrySheet> createState() =>
      _AddLedgerEntrySheetState();
}

class _AddLedgerEntrySheetState extends ConsumerState<_AddLedgerEntrySheet> {
  final _formKey = GlobalKey<FormState>();
  final _amountController = TextEditingController();
  final _categoryController = TextEditingController(text: 'groceries');
  final _noteController = TextEditingController();

  String _type = 'expense';
  DateTime? _draftOccurredAt;
  String? _idempotencyKey;
  bool _submitting = false;
  ApiError? _lastError;

  static const List<String> _expenseCategories = <String>[
    'groceries',
    'dining',
    'utilities',
    'transport',
    'misc',
  ];

  static const List<String> _incomeCategories = <String>[
    'salary',
    'freelance',
    'bonus',
  ];

  @override
  void dispose() {
    _amountController.dispose();
    _categoryController.dispose();
    _noteController.dispose();
    super.dispose();
  }

  Future<void> _submit({bool forceNewKey = false}) async {
    if (!(_formKey.currentState?.validate() ?? false)) {
      return;
    }

    // Generate key BEFORE the first attempt and retain the exact same key
    // (and occurredAt timestamp) across retries for this draft.
    if (forceNewKey) {
      ref.read(ledgerProvider.notifier).resetDraftIdempotencyKey();
      _idempotencyKey = null;
      _draftOccurredAt = null;
    }

    _idempotencyKey ??=
        ref.read(ledgerProvider.notifier).ensureDraftIdempotencyKey();
    _draftOccurredAt ??= _resolveOccurredAtForMonth(
      ref.read(selectedMonthProvider),
    );

    final normalizedAmount =
        (double.tryParse(_amountController.text.trim()) ?? 0)
            .toStringAsFixed(2);

    setState(() {
      _submitting = true;
      _lastError = null;
    });

    try {
      await ref.read(ledgerProvider.notifier).createEntry(
            type: _type,
            amount: normalizedAmount,
            category: _categoryController.text.trim().toLowerCase(),
            occurredAt: _draftOccurredAt!,
            note: _noteController.text.trim().isEmpty
                ? null
                : _noteController.text.trim(),
            idempotencyKey: _idempotencyKey,
          );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ApiError catch (e) {
      if (!mounted) return;
      setState(() {
        _lastError = e;
      });
    } finally {
      if (mounted) {
        setState(() {
          _submitting = false;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final bottomInset = MediaQuery.of(context).viewInsets.bottom;
    final suggestions =
        _type == 'income' ? _incomeCategories : _expenseCategories;

    return Padding(
      padding: EdgeInsets.fromLTRB(20, 20, 20, bottomInset + 20),
      child: SingleChildScrollView(
        child: Form(
          key: _formKey,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              const Text(
                'Add Ledger Entry',
                style: TextStyle(
                  fontSize: 18,
                  fontWeight: FontWeight.w700,
                  color: Color(0xFF0F172A),
                ),
              ),
              const SizedBox(height: 14),
              SegmentedButton<String>(
                key: const Key('ledger_type_segmented'),
                segments: const <ButtonSegment<String>>[
                  ButtonSegment<String>(
                    value: 'expense',
                    label: Text('Expense'),
                    icon: Icon(Icons.arrow_upward, size: 16),
                  ),
                  ButtonSegment<String>(
                    value: 'income',
                    label: Text('Income'),
                    icon: Icon(Icons.arrow_downward, size: 16),
                  ),
                ],
                selected: <String>{_type},
                onSelectionChanged: (Set<String> next) {
                  setState(() {
                    _type = next.first;
                    _categoryController.text =
                        _type == 'income' ? 'salary' : 'groceries';
                  });
                },
              ),
              const SizedBox(height: 16),
              if (_lastError != null) ...<Widget>[
                Container(
                  key: const Key('ledger_retry_banner'),
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: const Color(0xFFFEF2F2),
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: const Color(0xFFFECACA)),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text(
                        _lastError!.message,
                        style: const TextStyle(
                          color: Color(0xFF991B1B),
                          fontWeight: FontWeight.w700,
                          fontSize: 13,
                        ),
                      ),
                      const SizedBox(height: 4),
                      Text(
                        _lastError!.isIdempotencyConflict
                            ? 'This request key was already used with different input. Start a new request key if you changed the fields.'
                            : 'Retrying reuses Idempotency-Key ${_shortKey(_idempotencyKey)} so a timeout will not create a duplicate entry.',
                        style: const TextStyle(
                          color: Color(0xFFB91C1C),
                          fontSize: 12,
                        ),
                      ),
                      if (_lastError!.requestId != null) ...<Widget>[
                        const SizedBox(height: 2),
                        Text(
                          'Request ID: ${_lastError!.requestId}',
                          style: const TextStyle(
                            color: Color(0xFFB91C1C),
                            fontSize: 11,
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
                const SizedBox(height: 14),
              ],
              TextFormField(
                key: const Key('ledger_amount_field'),
                controller: _amountController,
                keyboardType:
                    const TextInputType.numberWithOptions(decimal: true),
                decoration: const InputDecoration(
                  labelText: 'Amount (USD)',
                  hintText: '10.00',
                  prefixText: '\$ ',
                ),
                validator: (String? value) {
                  final parsed = double.tryParse(value?.trim() ?? '');
                  if (parsed == null || parsed <= 0) {
                    return 'Enter an amount greater than 0.00.';
                  }
                  return null;
                },
              ),
              const SizedBox(height: 12),
              TextFormField(
                key: const Key('ledger_category_field'),
                controller: _categoryController,
                decoration: const InputDecoration(
                  labelText: 'Category',
                  hintText: 'groceries',
                ),
                validator: (String? value) {
                  if (value == null || value.trim().isEmpty) {
                    return 'Enter a category.';
                  }
                  return null;
                },
              ),
              const SizedBox(height: 8),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                children: suggestions
                    .map(
                      (String cat) => ActionChip(
                        label: Text(cat),
                        onPressed: () {
                          _categoryController.text = cat;
                        },
                      ),
                    )
                    .toList(),
              ),
              const SizedBox(height: 12),
              TextFormField(
                key: const Key('ledger_note_field'),
                controller: _noteController,
                decoration: const InputDecoration(
                  labelText: 'Note (optional)',
                  hintText: 'Weekly market groceries',
                ),
              ),
              const SizedBox(height: 18),
              FilledButton(
                key: const Key('ledger_submit_button'),
                onPressed: _submitting ? null : () => _submit(),
                child: _submitting
                    ? const SizedBox(
                        width: 20,
                        height: 20,
                        child: CircularProgressIndicator(
                          strokeWidth: 2.2,
                          color: Colors.white,
                        ),
                      )
                    : Text(
                        _lastError != null
                            ? 'Retry Same Request'
                            : 'Record Entry',
                      ),
              ),
              if (_lastError != null &&
                  _lastError!.isIdempotencyConflict) ...<Widget>[
                const SizedBox(height: 8),
                OutlinedButton(
                  onPressed: _submitting
                      ? null
                      : () => _submit(forceNewKey: true),
                  child: const Text('Submit as New Entry (New Key)'),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }

  String _shortKey(String? key) {
    if (key == null || key.length <= 8) return key ?? '';
    return '${key.substring(0, 8)}...';
  }

  /// Anchors new entries inside [selectedMonth] when viewing a non-current
  /// month (using mid-month 12:00 UTC so every IANA timezone resolves to the
  /// same YYYY-MM budget month).
  DateTime _resolveOccurredAtForMonth(String selectedMonth) {
    if (selectedMonth == currentBudgetMonth()) {
      return DateTime.now().toUtc();
    }
    final parts = selectedMonth.split('-');
    if (parts.length == 2) {
      final year = int.tryParse(parts[0]);
      final month = int.tryParse(parts[1]);
      if (year != null && month != null && month >= 1 && month <= 12) {
        return DateTime.utc(year, month, 15, 12, 0);
      }
    }
    return DateTime.now().toUtc();
  }
}

class _ReverseTransactionDialog extends ConsumerStatefulWidget {
  const _ReverseTransactionDialog({required this.transaction});

  final LedgerTransaction transaction;

  @override
  ConsumerState<_ReverseTransactionDialog> createState() =>
      _ReverseTransactionDialogState();
}

class _ReverseTransactionDialogState
    extends ConsumerState<_ReverseTransactionDialog> {
  final _reasonController = TextEditingController(text: 'Entered in error');
  String? _idempotencyKey;
  bool _submitting = false;
  ApiError? _error;

  @override
  void dispose() {
    _reasonController.dispose();
    super.dispose();
  }

  Future<void> _confirmReverse() async {
    final reason = _reasonController.text.trim();
    if (reason.isEmpty) {
      setState(() {
        _error = const ApiError(
          code: 'INVALID_REASON',
          message: 'Please provide a short reason for this reversal.',
        );
      });
      return;
    }

    _idempotencyKey ??= ref
        .read(ledgerProvider.notifier)
        .ensureReversalIdempotencyKey(widget.transaction.id);

    setState(() {
      _submitting = true;
      _error = null;
    });

    try {
      await ref.read(ledgerProvider.notifier).reverseEntry(
            transactionId: widget.transaction.id,
            reason: reason,
            idempotencyKey: _idempotencyKey,
          );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ApiError catch (e) {
      if (!mounted) return;
      if (e.isAlreadyReversed) {
        Navigator.of(context).pop(true);
        return;
      }
      setState(() {
        _error = e;
      });
    } finally {
      if (mounted) {
        setState(() {
          _submitting = false;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('Reverse Entry'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            'This appends a full reversal for ${formatUsd(widget.transaction.amount)} (${widget.transaction.category}) in ${widget.transaction.budgetMonth}. Original ledger rows are never deleted.',
            style: const TextStyle(fontSize: 13, color: Color(0xFF475569)),
          ),
          const SizedBox(height: 12),
          TextField(
            key: const Key('reverse_reason_field'),
            controller: _reasonController,
            decoration: const InputDecoration(
              labelText: 'Reversal reason',
            ),
          ),
          if (_error != null) ...<Widget>[
            const SizedBox(height: 10),
            Text(
              _error!.message,
              style: const TextStyle(
                color: Color(0xFFB91C1C),
                fontSize: 12,
                fontWeight: FontWeight.w600,
              ),
            ),
          ],
        ],
      ),
      actions: <Widget>[
        TextButton(
          onPressed: _submitting ? null : () => Navigator.of(context).pop(false),
          child: const Text('Cancel'),
        ),
        FilledButton(
          key: const Key('confirm_reverse_button'),
          onPressed: _submitting ? null : _confirmReverse,
          child: _submitting
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(
                    strokeWidth: 2,
                    color: Colors.white,
                  ),
                )
              : const Text('Confirm Reversal'),
        ),
      ],
    );
  }
}
