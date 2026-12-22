import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:assistant_phone/inbox_screen.dart';

void main() {
  test('parseInbox keeps only items with an id', () {
    final items = parseInbox('{"items": [{"id": "1797451787-aa"}, {"no": 1}, 5, {"id": 3}]}');
    expect(items.map((i) => i['id']), ['1797451787-aa']);
    expect(parseInbox('{"other": []}'), isEmpty);
  });

  test('unread counts alerts newer than the last seen', () {
    final items = [
      {'id': '300-c'},
      {'id': '200-b'},
      {'id': '100-a'},
    ];
    expect(unreadCount(items, null), 3);
    expect(unreadCount(items, '200-b'), 1);
    expect(unreadCount(items, '300-c'), 0);
  });

  test('ago', () {
    final now = DateTime.parse('2026-12-16T20:00:00Z');
    expect(ago('2026-12-16T19:59:40+00:00', now), 'just now');
    expect(ago('2026-12-16T19:15:00+00:00', now), '45 min ago');
    expect(ago('2026-12-16T15:00:00+00:00', now), '5 h ago');
    expect(ago(null, now), '');
  });

  testWidgets('an alert card shows the summary, sources, track record and outlook', (tester) async {
    final item = {
      'id': '1-a', 'ticker': 'NVDA', 'title': 'NVIDIA is buying Enfabrica for \$900m.', 'time': null,
      'price': {'last': 182.5, 'change_pct': -1.25},
      'news': [
        {'summary': 'NVIDIA is buying Enfabrica for \$900m.', 'impact': 1, 'sources': [
          {'name': 'reuters.com', 'title': 'Nvidia to buy Enfabrica', 'url': 'https://reuters.com/x', 'original': false},
        ]}
      ],
      'signals': [
        {'pattern': 'hammer', 'timeframe': 'daily', 'direction': 'up', 'hit_rate': 0.62, 'base_rate': 0.55, 'samples': 13}
      ],
      'outlook': {'direction': 'up', 'confidence': 'low', 'reasons': ['price above its 50-day average'],
                  'typical_day_range': [178.1, 186.9]},
      'note': 'Technical and news reading only, not financial advice.',
    };
    await tester.pumpWidget(MaterialApp(home: Scaffold(body: ListView(children: [AlertCard(item: item)]))));
    expect(find.text('NVDA'), findsOneWidget);
    expect(find.text('  -1.25%'), findsOneWidget);
    await tester.tap(find.text('NVDA'));
    await tester.pumpAndSettle();
    expect(find.textContaining('reuters.com: Nvidia to buy Enfabrica'), findsOneWidget);
    expect(find.textContaining('worked 62% of 13 times'), findsOneWidget);
    expect(find.text('Outlook: up (low confidence)'), findsOneWidget);
    expect(find.textContaining('not financial advice'), findsOneWidget);
  });

  test('evidence lines: history and estimate', () {
    final lines = evidence({
      'history': {'n': 3, 'basis': 'this company', 'median_pct': -6.0, 'low_pct': -9.5, 'high_pct': 1.0},
      'estimate': {'expected_move_pct': -5, 'low_pct': -9, 'high_pct': 0, 'run': 'bear', 'reasoning': 'Second probe.'},
    });
    expect(lines[0], contains('3 similar events (this company) moved the stock -6.0% in 5 days'));
    expect(lines[1], "Estimate over 5 days: -5.0%; 80% range -9.0% to +0.0% · bear run risk");
    expect(lines[2], 'Second probe.');
    expect(evidence({'history': null}), ['History: no similar events recorded yet']);
    expect(evidence({}), isEmpty);
  });

  test('estimate with chance, actor and factors; market context', () {
    final lines = evidence({
      'estimate': {'expected_move_pct': 4, 'low_pct': -3, 'high_pct': 11, 'chance_pct': 64,
        'actor': 'major_holder', 'drivers': ['Berkshire stake', 'short squeeze']},
    });
    expect(lines[0], "Estimate over 5 days: +4.0%, 64% chance of that direction; 80% range -3.0% to +11.0%");
    expect(lines[1], 'Driven by: major holder');
    expect(lines[2], 'Factors: Berkshire stake; short squeeze');
    expect(contextLines({'context': {'expected_move': {'pct': 6.4, 'basis': 'options market'},
      'notes': ['holder: FMR raised its stake by 11%']}}),
        ['Market expects ±6.4% over 5 days (80% range, from options market)', '· FMR raised its stake by 11%']);
    expect(contextLines({}), isEmpty);
  });
}
