/// Stock alerts from the PC's hourly watchlist check (modules/stocks), newest first.
///
/// Only verified news reaches this list: an original source (company, regulator) or two trusted newsrooms,
/// then checked by the assistant on the PC. Nothing is saved on the phone except the id of the newest alert seen.
library;

import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'chat/chat_view.dart';

class InboxApi {
  /// The newest alerts; throws when the PC cannot be reached.
  static Future<List<Map<String, dynamic>>> fetch(Uri gateway, String token) async {
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 10);
    try {
      final request = await client.getUrl(gateway.replace(path: '/inbox', queryParameters: {'limit': '50'}));
      request.headers.set('Authorization', 'Bearer $token');
      final response = await request.close().timeout(const Duration(seconds: 20));
      final text = await utf8.decodeStream(response);
      if (response.statusCode != 200) throw HttpException('inbox ${response.statusCode}');
      return parseInbox(text);
    } finally {
      client.close();
    }
  }
}

/// The gateway's JSON -> alert maps, skipping anything malformed.
List<Map<String, dynamic>> parseInbox(String text) {
  final json = jsonDecode(text);
  if (json is! Map || json['items'] is! List) return [];
  return [
    for (final item in json['items'] as List)
      if (item is Map<String, dynamic> && item['id'] is String) item
  ];
}

/// Alerts newer than the last one seen (ids start with the time they were made).
int unreadCount(List<Map<String, dynamic>> items, String? seenId) {
  if (seenId == null) return items.length;
  final seen = _stamp(seenId);
  return items.where((i) => _stamp(i['id'] as String) > seen).length;
}

int _stamp(String id) => int.tryParse(id.split('-').first) ?? 0;

String _pct(num? v) => v == null ? '?' : '${v >= 0 ? '+' : ''}${v.toStringAsFixed(1)}%';

/// The lines under a news item: how similar events moved stocks before, and the assistant's estimate for this one.
List<String> evidence(Map<String, dynamic> news) {
  final out = <String>[];
  final h = news['history'];
  if (h is Map<String, dynamic>) {
    out.add('History: ${h['n']} similar event${h['n'] == 1 ? '' : 's'} (${h['basis']}) moved the stock '
        '${_pct(h['median_pct'] as num?)} in 5 days against the market (from ${_pct(h['low_pct'] as num?)} '
        'to ${_pct(h['high_pct'] as num?)})');
  } else if (news.containsKey('history')) {
    out.add('History: no similar events recorded yet');
  }
  final e = news['estimate'];
  if (e is Map<String, dynamic>) {
    final run = e['run'] == 'bear' ? ' · bear run risk' : e['run'] == 'bull' ? ' · bull run building' : '';
    final chance = e['chance_pct'] is num ? ', ${(e['chance_pct'] as num).round()}% chance of that direction' : '';
    out.add("Estimate over 5 days: ${_pct(e['expected_move_pct'] as num?)}$chance; 80% range "
        '${_pct(e['low_pct'] as num?)} to ${_pct(e['high_pct'] as num?)}$run');
    final actor = e['actor'] as String?;
    if (actor != null && actor != 'other' && actor != 'company') {
      out.add('Driven by: ${actor.replaceAll('_', ' ')}');
    }
    final drivers = (e['drivers'] as List? ?? []).whereType<String>().toList();
    if (drivers.isNotEmpty) out.add('Factors: ${drivers.join('; ')}');
    if ((e['reasoning'] as String? ?? '').isNotEmpty) out.add('${e['reasoning']}');
  }
  return out;
}

/// The market's expected move and the outside drivers (big holders, results date, short interest).
List<String> contextLines(Map<String, dynamic> item) {
  final c = item['context'];
  if (c is! Map<String, dynamic>) return [];
  final out = <String>[];
  final m = c['expected_move'];
  if (m is Map<String, dynamic> && m['pct'] is num) {
    out.add('Market expects ±${(m['pct'] as num).toStringAsFixed(1)}% over 5 days (80% range, from ${m['basis']})');
  }
  out.addAll((c['notes'] as List? ?? []).whereType<String>().map((n) => '· ${n.replaceFirst('holder: ', '')}'));
  return out;
}

/// "3 h ago" style age of an ISO time.
String ago(String? iso, DateTime now) {
  final t = iso == null ? null : DateTime.tryParse(iso);
  if (t == null) return '';
  final d = now.difference(t);
  if (d.inMinutes < 1) return 'just now';
  if (d.inMinutes < 60) return '${d.inMinutes} min ago';
  if (d.inHours < 24) return '${d.inHours} h ago';
  return '${d.inDays} d ago';
}

class InboxScreen extends StatefulWidget {
  const InboxScreen({super.key, required this.gateway, required this.token, required this.items});
  final Uri gateway;
  final String token;
  final List<Map<String, dynamic>> items;
  @override
  State<InboxScreen> createState() => _InboxScreenState();
}

class _InboxScreenState extends State<InboxScreen> {
  late List<Map<String, dynamic>> items = widget.items;
  String error = '';

  Future<void> _refresh() async {
    try {
      final fresh = await InboxApi.fetch(widget.gateway, widget.token);
      if (mounted) {
        setState(() {
          items = fresh;
          error = '';
        });
      }
    } catch (_) {
      if (mounted) setState(() => error = 'Could not reach the PC.');
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        backgroundColor: AppColors.background,
        appBar: AppBar(title: const Text('Stock alerts')),
        body: RefreshIndicator(
          onRefresh: _refresh,
          child: items.isEmpty
              ? ListView(children: [
                  Padding(
                    padding: const EdgeInsets.all(32),
                    child: Text(error.isNotEmpty ? error : 'No alerts yet. The PC checks your watchlist every hour.',
                        textAlign: TextAlign.center, style: const TextStyle(color: AppColors.meta)),
                  )
                ])
              : ListView.builder(
                  padding: const EdgeInsets.symmetric(vertical: 8),
                  itemCount: items.length + (error.isEmpty ? 0 : 1),
                  itemBuilder: (context, i) {
                    if (error.isNotEmpty && i == 0) {
                      return Padding(padding: const EdgeInsets.all(8),
                          child: Text(error, textAlign: TextAlign.center, style: const TextStyle(color: AppColors.meta)));
                    }
                    return AlertCard(item: items[i - (error.isEmpty ? 0 : 1)]);
                  },
                ),
        ),
      );
}

const _up = Color(0xFF5DBB7A), _down = Color(0xFFE0675F);

class AlertCard extends StatelessWidget {
  const AlertCard({super.key, required this.item});
  final Map<String, dynamic> item;

  Color _dirColor(String? d) => d == 'up' ? _up : d == 'down' ? _down : AppColors.meta;

  @override
  Widget build(BuildContext context) {
    final price = item['price'] as Map<String, dynamic>?;
    final change = (price?['change_pct'] as num?)?.toDouble();
    final outlook = item['outlook'] as Map<String, dynamic>?;
    final news = (item['news'] as List?)?.whereType<Map<String, dynamic>>().toList() ?? [];
    final signals = (item['signals'] as List?)?.whereType<Map<String, dynamic>>().toList() ?? [];
    const meta = TextStyle(color: AppColors.meta, fontSize: 12);
    return Card(
      color: AppColors.mine,
      margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
      child: Theme(
        data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
        child: ExpansionTile(
          iconColor: AppColors.gold,
          collapsedIconColor: AppColors.meta,
          title: Row(children: [
            Text('${item['ticker'] ?? ''}',
                style: const TextStyle(color: AppColors.gold, fontWeight: FontWeight.w700, letterSpacing: 1)),
            const SizedBox(width: 8),
            if (price != null) Text('${price['last']}', style: const TextStyle(color: AppColors.assistantText)),
            if (change != null)
              Text('  ${change >= 0 ? '+' : ''}${change.toStringAsFixed(2)}%',
                  style: TextStyle(color: change >= 0 ? _up : _down)),
            const Spacer(),
            Text(ago(item['time'] as String?, DateTime.now()), style: meta),
          ]),
          subtitle: Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text('${item['title'] ?? ''}', style: const TextStyle(color: AppColors.assistantText)),
          ),
          childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
          expandedCrossAxisAlignment: CrossAxisAlignment.start,
          children: [
            for (final n in news) ...[
              Text('${n['impact'] == 1 ? '▲' : n['impact'] == -1 ? '▼' : '•'} ${n['summary']}',
                  style: TextStyle(color: n['impact'] == 1 ? _up : n['impact'] == -1 ? _down : AppColors.assistantText)),
              ...evidence(n).map((line) => Padding(
                    padding: const EdgeInsets.only(left: 14, top: 3),
                    child: Text(line, style: const TextStyle(color: AppColors.assistantText, fontSize: 13)),
                  )),
              for (final s in (n['sources'] as List? ?? []).whereType<Map<String, dynamic>>())
                InkWell(
                  onLongPress: () {
                    Clipboard.setData(ClipboardData(text: '${s['url']}'));
                    ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Link copied')));
                  },
                  child: Padding(
                    padding: const EdgeInsets.only(left: 14, top: 2),
                    child: Text('${s['name']}${s['original'] == true ? ' (original source)' : ''}: ${s['title']}',
                        style: meta),
                  ),
                ),
              const SizedBox(height: 8),
            ],
            if (news.isEmpty) const Text('No confirmed news explains this yet.', style: meta),
            for (final s in signals)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text(
                    '${s['pattern']} (${s['timeframe']} chart, points ${s['direction']}): worked '
                    '${((s['hit_rate'] as num) * 100).round()}% of ${s['samples']} times on this stock, '
                    'against ${((s['base_rate'] as num) * 100).round()}% by chance',
                    style: const TextStyle(color: AppColors.assistantText)),
              ),
            if (outlook != null) ...[
              const SizedBox(height: 10),
              Text('Outlook: ${outlook['direction']} (${outlook['confidence']} confidence)',
                  style: TextStyle(color: _dirColor(outlook['direction'] as String?), fontWeight: FontWeight.w600)),
              for (final r in (outlook['reasons'] as List? ?? [])) Text('· $r', style: meta),
              if (outlook['typical_day_range'] is List)
                Text('Typical day range: ${(outlook['typical_day_range'] as List).join(' – ')}', style: meta),
            ],
            ...contextLines(item).map((line) => Text(line, style: meta)),
            const SizedBox(height: 6),
            Text('${item['note'] ?? ''}', style: meta.copyWith(fontStyle: FontStyle.italic)),
          ],
        ),
      ),
    );
  }
}
