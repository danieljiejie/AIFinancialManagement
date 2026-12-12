import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:intl/intl.dart';

import '../models.dart';
import '../providers.dart';

class RuleScreen extends ConsumerStatefulWidget {
  const RuleScreen({super.key});

  @override
  ConsumerState<RuleScreen> createState() => _RuleScreenState();
}

class _RuleScreenState extends ConsumerState<RuleScreen> {
  final _formKey = GlobalKey<FormState>();
  final _amountController = TextEditingController(text: '50.00');
  final _capController = TextEditingController(text: '200.00');
  final _symbolController = TextEditingController(text: 'SPY');
  final _timezoneController = TextEditingController(text: 'Asia/Singapore');

  bool _enabled = true;
  int _weekday = 0; // 0 = Monday .. 6 = Sunday
  String _localTime = '09:30';
  bool _hydrated = false;
  bool _saving = false;
  ApiError? _saveError;

  static const List<String> _weekdayNames = <String>[
    'Monday',
    'Tuesday',
    'Wednesday',
    'Thursday',
    'Friday',
    'Saturday',
    'Sunday',
  ];

  static const List<String> _commonTimezones = <String>[
    'Asia/Singapore',
    'America/New_York',
    'UTC',
  ];

  @override
  void dispose() {
    _amountController.dispose();
    _capController.dispose();
    _symbolController.dispose();
    _timezoneController.dispose();
    super.dispose();
  }

  void _hydrateFromRule(DcaRule? rule) {
    if (_hydrated) return;
    _hydrated = true;
    if (rule != null) {
      _enabled = rule.enabled;
      _amountController.text = rule.amount;
      _capController.text = rule.cap;
      _symbolController.text = rule.symbol;
      _weekday = rule.weekday.clamp(0, 6);
      _localTime = rule.localTime;
      _timezoneController.text = rule.timezone;
    } else {
      final userTz = ref.read(sessionProvider).valueOrNull?.user.timezone;
      if (userTz != null && userTz.isNotEmpty) {
        _timezoneController.text = userTz;
      }
    }
  }

  Future<void> _pickLocalTime() async {
    final parts = _localTime.split(':');
    final initialHour = parts.length == 2 ? (int.tryParse(parts[0]) ?? 9) : 9;
    final initialMinute =
        parts.length == 2 ? (int.tryParse(parts[1]) ?? 30) : 30;

    final picked = await showTimePicker(
      context: context,
      initialTime: TimeOfDay(hour: initialHour, minute: initialMinute),
    );
    if (picked != null && mounted) {
      final hh = picked.hour.toString().padLeft(2, '0');
      final mm = picked.minute.toString().padLeft(2, '0');
      setState(() {
        _localTime = '$hh:$mm';
      });
    }
  }

  Future<void> _saveRule() async {
    if (!(_formKey.currentState?.validate() ?? false)) {
      return;
    }

    setState(() {
      _saving = true;
      _saveError = null;
    });

    final amount =
        (double.tryParse(_amountController.text.trim()) ?? 50).toStringAsFixed(2);
    final cap =
        (double.tryParse(_capController.text.trim()) ?? 200).toStringAsFixed(2);

    try {
      await ref.read(dcaRuleProvider.notifier).saveRule(
            enabled: _enabled,
            amount: amount,
            cap: cap,
            symbol: _symbolController.text.trim().toUpperCase(),
            weekday: _weekday,
            localTime: _localTime,
            timezone: _timezoneController.text.trim(),
          );
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Weekly DCA rule saved.')),
      );
    } on ApiError catch (e) {
      if (!mounted) return;
      setState(() {
        _saveError = e;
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
    final ruleAsync = ref.watch(dcaRuleProvider);

    return Scaffold(
      appBar: AppBar(
        title: const Text('Weekly DCA Rule'),
        actions: <Widget>[
          IconButton(
            tooltip: 'Reload rule',
            icon: const Icon(Icons.refresh),
            onPressed: () {
              setState(() {
                _hydrated = false;
              });
              ref.read(dcaRuleProvider.notifier).refresh();
            },
          ),
        ],
      ),
      body: ruleAsync.when(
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
                        ref.read(dcaRuleProvider.notifier).refresh(),
                    child: const Text('Retry'),
                  ),
                ],
              ),
            ),
          );
        },
        data: (DcaRule? rule) {
          _hydrateFromRule(rule);

          return ListView(
            padding: const EdgeInsets.all(16),
            children: <Widget>[
              if (rule == null)
                Container(
                  padding: const EdgeInsets.all(14),
                  margin: const EdgeInsets.only(bottom: 16),
                  decoration: BoxDecoration(
                    color: const Color(0xFFF0FDFA),
                    borderRadius: BorderRadius.circular(14),
                    border: Border.all(color: const Color(0xFF99F6E4)),
                  ),
                  child: const Row(
                    children: <Widget>[
                      Icon(
                        Icons.trending_up_outlined,
                        color: Color(0xFF0F766E),
                      ),
                      SizedBox(width: 10),
                      Expanded(
                        child: Text(
                          'No weekly purchase rule configured yet. Set your weekly amount and schedule below to start simulated DCA investing.',
                          style: TextStyle(
                            fontSize: 13,
                            color: Color(0xFF115E59),
                          ),
                        ),
                      ),
                    ],
                  ),
                )
              else if (rule.nextDueAt != null)
                Container(
                  padding: const EdgeInsets.all(14),
                  margin: const EdgeInsets.only(bottom: 16),
                  decoration: BoxDecoration(
                    color: rule.enabled
                        ? const Color(0xFFF0FDFA)
                        : const Color(0xFFF1F5F9),
                    borderRadius: BorderRadius.circular(14),
                    border: Border.all(
                      color: rule.enabled
                          ? const Color(0xFF99F6E4)
                          : const Color(0xFFCBD5E1),
                    ),
                  ),
                  child: Row(
                    children: <Widget>[
                      Icon(
                        Icons.schedule,
                        color: rule.enabled
                            ? const Color(0xFF0F766E)
                            : const Color(0xFF64748B),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: <Widget>[
                            Text(
                              rule.enabled
                                  ? 'Next scheduled occurrence'
                                  : 'Rule paused',
                              style: const TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.w700,
                                color: Color(0xFF0F172A),
                              ),
                            ),
                            const SizedBox(height: 2),
                            Text(
                              DateFormat('EEE, MMM d, yyyy · HH:mm')
                                  .format(rule.nextDueAt!.toLocal()),
                              key: const Key('rule_next_due_text'),
                              style: const TextStyle(
                                fontSize: 14,
                                fontWeight: FontWeight.w600,
                                color: Color(0xFF0F766E),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
                ),
              if (_saveError != null) ...<Widget>[
                Container(
                  padding: const EdgeInsets.all(12),
                  margin: const EdgeInsets.only(bottom: 14),
                  decoration: BoxDecoration(
                    color: const Color(0xFFFEF2F2),
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: const Color(0xFFFECACA)),
                  ),
                  child: Text(
                    '${_saveError!.message}'
                    '${_saveError!.field != null ? ' (field: ${_saveError!.field})' : ''}'
                    '${_saveError!.requestId != null ? ' · Request ID: ${_saveError!.requestId}' : ''}',
                    style: const TextStyle(
                      color: Color(0xFF991B1B),
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
              Container(
                padding: const EdgeInsets.all(18),
                decoration: BoxDecoration(
                  color: Colors.white,
                  borderRadius: BorderRadius.circular(16),
                  border: Border.all(color: const Color(0xFFE2E8F0)),
                ),
                child: Form(
                  key: _formKey,
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: <Widget>[
                      SwitchListTile(
                        key: const Key('rule_enabled_switch'),
                        contentPadding: EdgeInsets.zero,
                        title: const Text(
                          'Enable Weekly Purchase',
                          style: TextStyle(fontWeight: FontWeight.w700),
                        ),
                        subtitle: const Text(
                          'Automatically reserve budget and submit one simulated ETF buy per week.',
                          style: TextStyle(fontSize: 12),
                        ),
                        value: _enabled,
                        onChanged: (bool value) {
                          setState(() {
                            _enabled = value;
                          });
                        },
                      ),
                      const Divider(height: 20, color: Color(0xFFE2E8F0)),
                      Row(
                        children: <Widget>[
                          Expanded(
                            child: TextFormField(
                              key: const Key('rule_amount_field'),
                              controller: _amountController,
                              keyboardType:
                                  const TextInputType.numberWithOptions(
                                decimal: true,
                              ),
                              decoration: const InputDecoration(
                                labelText: 'Weekly Amount',
                                prefixText: '\$ ',
                              ),
                              validator: (String? v) {
                                final parsed =
                                    double.tryParse(v?.trim() ?? '');
                                if (parsed == null || parsed <= 0) {
                                  return 'Must be > 0';
                                }
                                return null;
                              },
                            ),
                          ),
                          const SizedBox(width: 12),
                          Expanded(
                            child: TextFormField(
                              key: const Key('rule_cap_field'),
                              controller: _capController,
                              keyboardType:
                                  const TextInputType.numberWithOptions(
                                decimal: true,
                              ),
                              decoration: const InputDecoration(
                                labelText: 'Monthly Cap',
                                prefixText: '\$ ',
                              ),
                              validator: (String? v) {
                                final cap = double.tryParse(v?.trim() ?? '');
                                final amt = double.tryParse(
                                  _amountController.text.trim(),
                                );
                                if (cap == null || cap <= 0) {
                                  return 'Must be > 0';
                                }
                                if (amt != null && cap < amt) {
                                  return 'Cap < amount';
                                }
                                return null;
                              },
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: 14),
                      TextFormField(
                        key: const Key('rule_symbol_field'),
                        controller: _symbolController,
                        textCapitalization: TextCapitalization.characters,
                        decoration: const InputDecoration(
                          labelText: 'Eligible ETF Symbol',
                          helperText: 'MVP supports simulated purchases of SPY.',
                        ),
                        validator: (String? v) {
                          if (v == null || v.trim().isEmpty) {
                            return 'Enter a ticker symbol (e.g. SPY).';
                          }
                          return null;
                        },
                      ),
                      const SizedBox(height: 14),
                      Row(
                        children: <Widget>[
                          Expanded(
                            child: InputDecorator(
                              decoration: const InputDecoration(
                                labelText: 'Weekday',
                                contentPadding: EdgeInsets.symmetric(
                                  horizontal: 14,
                                  vertical: 4,
                                ),
                              ),
                              child: DropdownButtonHideUnderline(
                                child: DropdownButton<int>(
                                  key: const Key('rule_weekday_dropdown'),
                                  value: _weekday,
                                  isExpanded: true,
                                  items: List<DropdownMenuItem<int>>.generate(
                                    _weekdayNames.length,
                                    (int i) => DropdownMenuItem<int>(
                                      value: i,
                                      child: Text(_weekdayNames[i]),
                                    ),
                                  ),
                                  onChanged: (int? value) {
                                    if (value != null) {
                                      setState(() {
                                        _weekday = value;
                                      });
                                    }
                                  },
                                ),
                              ),
                            ),
                          ),
                          const SizedBox(width: 12),
                          Expanded(
                            child: InkWell(
                              key: const Key('rule_time_picker'),
                              onTap: _pickLocalTime,
                              borderRadius: BorderRadius.circular(12),
                              child: InputDecorator(
                                decoration: const InputDecoration(
                                  labelText: 'Local Time',
                                  suffixIcon: Icon(
                                    Icons.access_time_outlined,
                                    size: 18,
                                  ),
                                ),
                                child: Text(
                                  _localTime,
                                  style: const TextStyle(fontSize: 15),
                                ),
                              ),
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: 14),
                      TextFormField(
                        key: const Key('rule_timezone_field'),
                        controller: _timezoneController,
                        decoration: const InputDecoration(
                          labelText: 'IANA Timezone',
                          prefixIcon: Icon(Icons.public_outlined),
                        ),
                        validator: (String? v) {
                          if (v == null || v.trim().isEmpty) {
                            return 'Enter an IANA timezone (e.g. Asia/Singapore).';
                          }
                          return null;
                        },
                      ),
                      const SizedBox(height: 8),
                      Wrap(
                        spacing: 8,
                        children: _commonTimezones
                            .map(
                              (String tz) => ActionChip(
                                label: Text(tz),
                                onPressed: () {
                                  _timezoneController.text = tz;
                                },
                              ),
                            )
                            .toList(),
                      ),
                      const SizedBox(height: 18),
                      FilledButton(
                        key: const Key('rule_save_button'),
                        onPressed: _saving ? null : _saveRule,
                        child: _saving
                            ? const SizedBox(
                                width: 20,
                                height: 20,
                                child: CircularProgressIndicator(
                                  strokeWidth: 2.2,
                                  color: Colors.white,
                                ),
                              )
                            : const Text('Save Weekly Rule'),
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 16),
              Container(
                padding: const EdgeInsets.all(16),
                decoration: BoxDecoration(
                  color: Colors.white,
                  borderRadius: BorderRadius.circular(16),
                  border: Border.all(color: const Color(0xFFE2E8F0)),
                ),
                child: const Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Row(
                      children: <Widget>[
                        Icon(
                          Icons.shield_outlined,
                          size: 18,
                          color: Color(0xFF0F766E),
                        ),
                        SizedBox(width: 8),
                        Text(
                          'Pre-Trade Safeguards',
                          style: TextStyle(
                            fontSize: 14,
                            fontWeight: FontWeight.w700,
                            color: Color(0xFF0F172A),
                          ),
                        ),
                      ],
                    ),
                    SizedBox(height: 8),
                    Text(
                      '• Budget capacity check: Before reserving funds, the worker verifies that your monthly plan exists and remaining paper capacity covers the weekly amount.\n'
                      '• Cap & broker buying power check: If the monthly cap is exceeded or paper broker buying power is insufficient, the occurrence is recorded as SKIPPED in Order History while your rule remains active for future weeks.\n'
                      '• Duplicate protection: Each weekly occurrence gets a unique occurrence key and client_order_id so retries never buy twice.',
                      style: TextStyle(
                        fontSize: 13,
                        color: Color(0xFF475569),
                        height: 1.45,
                      ),
                    ),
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
