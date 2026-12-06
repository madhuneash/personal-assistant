import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:assistant_phone/chat/chat_view.dart';
import 'package:assistant_phone/chat/history.dart';

void main() {
  testWidgets('the transcript and the thinking dots lay out', (tester) async {
    final h = ChatHistory()
      ..add(fromMe: true, text: 'Hello')
      ..add(fromMe: false, text: 'Hi. ' * 80)
      ..add(fromMe: true, text: 'What time is it?');
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(body: ChatList(messages: h.messages, typing: true)),
    ));
    expect(find.text('What time is it?'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
}
