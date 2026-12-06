import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:assistant_phone/chat/history.dart';
import 'package:assistant_phone/voice_meter.dart';

void main() {
  test('the chat is this session only: in memory, capped, clearable', () {
    final h = ChatHistory(limit: 3);
    h.add(fromMe: true, text: 'one');
    final reply = h.add(fromMe: false, text: 'tw');
    reply.text = 'two'; // a reply grows as it streams
    h.add(fromMe: true, text: 'three');
    h.add(fromMe: false, text: 'four');
    expect([for (final m in h.messages) m.text], ['two', 'three', 'four']);
    h.clear();
    expect(h.messages, isEmpty);
  });

  test('voice level follows loudness, 40 ms at a time', () {
    const rate = 16000;
    final pcm = Int16List(rate ~/ 5); // 200 ms: quiet, then loud
    for (var i = rate ~/ 10; i < pcm.length; i++) {
      pcm[i] = (math.sin(2 * math.pi * 200 * i / rate) * 12000).round();
    }
    final env = envelope(pcm.buffer.asUint8List(), rate);
    expect(env, hasLength(5));
    expect(env.first, 0);
    expect(env.last, greaterThan(0.8));
  });

  test('the meter is silent unless started', () {
    final m = VoiceMeter();
    expect(m.level, 0);
    m.start([1, 1, 1]);
    expect(m.level, 1);
    m.stop();
    expect(m.level, 0);
  });
}
