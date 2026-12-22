/// Pop-up notifications for new stock alerts, also while the app is closed (Android).
///
/// Android's WorkManager wakes a small background task about every 15 minutes (its minimum; the phone may stretch
/// it to save battery). The task asks the PC's gateway for the inbox with the paired token and shows a notification
/// for each alert it has not shown before. Nothing goes through Google or any other push service: the phone asks
/// the PC directly, over Tailscale. On the lock screen the content is hidden.
library;

import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:workmanager/workmanager.dart';

import 'inbox_screen.dart';

const _task = 'assistant-stock-alerts';
const _channel = AndroidNotificationChannel('stock_alerts', 'Stock alerts',
    description: 'New alerts from the hourly watchlist check on your PC', importance: Importance.high);
const _storage = FlutterSecureStorage();
final _notes = FlutterLocalNotificationsPlugin();

/// Bumped when a notification is tapped, so the open app can show the inbox.
final openInboxRequests = ValueNotifier<int>(0);

/// Call once at app start: notification setup, permission, and the periodic background check.
Future<void> startAlerts() async {
  if (!Platform.isAndroid) return;
  await _init(onTap: (_) => openInboxRequests.value++);
  final android = _notes.resolvePlatformSpecificImplementation<AndroidFlutterLocalNotificationsPlugin>();
  await android?.requestNotificationsPermission();
  final launch = await _notes.getNotificationAppLaunchDetails();
  if (launch?.didNotificationLaunchApp ?? false) openInboxRequests.value++;
  await Workmanager().initialize(alertsDispatcher);
  await Workmanager().registerPeriodicTask(_task, _task,
      frequency: const Duration(minutes: 15),
      constraints: Constraints(networkType: NetworkType.connected),
      existingWorkPolicy: ExistingPeriodicWorkPolicy.keep);
}

Future<void> _init({DidReceiveNotificationResponseCallback? onTap}) async {
  await _notes.initialize(
      settings: const InitializationSettings(android: AndroidInitializationSettings('@mipmap/ic_launcher')),
      onDidReceiveNotificationResponse: onTap);
  await _notes
      .resolvePlatformSpecificImplementation<AndroidFlutterLocalNotificationsPlugin>()
      ?.createNotificationChannel(_channel);
}

@pragma('vm:entry-point')
void alertsDispatcher() {
  Workmanager().executeTask((task, input) async {
    WidgetsFlutterBinding.ensureInitialized();
    try {
      await _init();
      await checkAndNotify();
    } catch (_) {
      // the PC is away or Tailscale is off: try again next time
    }
    return true;
  });
}

/// Fetch the inbox and pop up anything new. Also called by the open app, with [show] false, to mark what the
/// owner can already see on screen.
Future<void> checkAndNotify({List<Map<String, dynamic>>? items, bool show = true}) async {
  final gateway = await _storage.read(key: 'gateway');
  final token = await _storage.read(key: 'token');
  if (gateway == null || token == null) return;
  items ??= await InboxApi.fetch(Uri.parse(gateway), token);
  if (items.isEmpty) return;
  final shown = await _storage.read(key: 'inbox_notified');
  final fresh = toNotify(items, shown);
  await _storage.write(key: 'inbox_notified', value: items.first['id'] as String);
  if (!show || shown == null) return; // first run: the badge in the app covers what was already there
  if (fresh.length > 3) {
    await _pop(0, '${fresh.length} new stock alerts', fresh.take(4).map(alertLine).join('\n'));
    return;
  }
  for (final item in fresh) {
    await _pop((item['id'] as String).hashCode & 0x7fffffff, '${item['ticker']} · ${priceText(item)}',
        '${item['title'] ?? ''}');
  }
}

Future<void> _pop(int id, String title, String body) => _notes.show(
      id: id,
      title: title,
      body: body,
      payload: 'inbox',
      notificationDetails: NotificationDetails(
        android: AndroidNotificationDetails(_channel.id, _channel.name,
            channelDescription: _channel.description,
            importance: Importance.high,
            priority: Priority.high,
            styleInformation: BigTextStyleInformation(body),
            visibility: NotificationVisibility.private), // lock screen: the app name and "contents hidden"
      ),
    );

/// Alerts newer than the last one notified, newest first.
@visibleForTesting
List<Map<String, dynamic>> toNotify(List<Map<String, dynamic>> items, String? shownId) {
  if (shownId == null) return const [];
  final shown = int.tryParse(shownId.split('-').first) ?? 0;
  return items.where((i) => (int.tryParse((i['id'] as String).split('-').first) ?? 0) > shown).toList();
}

String priceText(Map<String, dynamic> item) {
  final price = item['price'] as Map<String, dynamic>?;
  final change = (price?['change_pct'] as num?)?.toDouble();
  if (price == null || change == null) return 'alert';
  return '${price['last']} (${change >= 0 ? '+' : ''}${change.toStringAsFixed(1)}%)';
}

/// "UNH: title", plus the estimate for the first news item when there is one.
String alertLine(Map<String, dynamic> item) {
  final line = '${item['ticker']}: ${item['title'] ?? ''}';
  final news = item['news'];
  final est = news is List && news.isNotEmpty && news.first is Map ? (news.first as Map)['estimate'] : null;
  if (est is! Map || est['expected_move_pct'] is! num) return line;
  final v = est['expected_move_pct'] as num;
  return '$line (est. ${v >= 0 ? '+' : ''}${v.toStringAsFixed(1)}% in 5 days)';
}
