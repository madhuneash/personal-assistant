import 'package:flutter_test/flutter_test.dart';
import 'package:assistant_phone/alerts_background.dart';

void main() {
  final items = [
    {'id': '300-c', 'ticker': 'CRWV', 'title': 'Up 14.1% on the day', 'price': {'last': 46.9, 'change_pct': 14.08}},
    {'id': '200-b', 'ticker': 'NVDA', 'title': 'x'},
    {'id': '100-a', 'ticker': 'SMCI', 'title': 'y'},
  ];

  test('first check notifies nothing; later only newer alerts', () {
    expect(toNotify(items, null), isEmpty);
    expect(toNotify(items, '100-a').map((i) => i['id']), ['300-c', '200-b']);
    expect(toNotify(items, '300-c'), isEmpty);
  });

  test('notification text', () {
    expect(priceText(items[0]), '46.9 (+14.1%)');
    expect(priceText(items[1]), 'alert');
    expect(alertLine(items[0]), 'CRWV: Up 14.1% on the day');
    expect(alertLine({'ticker': 'UNH', 'title': 'Probe widens', 'news': [{'estimate': {'expected_move_pct': -4.5}}]}),
        'UNH: Probe widens (est. -4.5% in 5 days)');
  });
}
