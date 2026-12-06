import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:assistant_phone/protocol.dart';
import 'package:assistant_phone/wake/wake_match.dart';

Uint8List _bytes(Int16List x) => x.buffer.asUint8List();

Int16List _noise(int frames, double amp, int seed) {
  final r = math.Random(seed);
  return Int16List.fromList(
      List.generate(frames * frameSamples, (_) => ((r.nextDouble() * 2 - 1) * amp).round()));
}

Int16List _speech(int frames) => Int16List.fromList(
    List.generate(frames * frameSamples, (i) => (math.sin(2 * math.pi * 220 * i / sampleRate) * 6000).round()));

void main() {
  group('matchWake (same cases as the laptop)', () {
    test('phrase at the start wakes, with what followed', () {
      expect(matchWake('Hello Assistant.', defaultWakePhrases), '');
      expect(matchWake('Hello, Assistant, what time is it?', defaultWakePhrases), 'what time is it?');
      expect(matchWake('hello assistance', defaultWakePhrases), '');
      expect(matchWake("Hello Assistant's", defaultWakePhrases), '');
    });

    test('talking about it does not wake', () {
      expect(matchWake('I told him hello Assistant is the wake word.', defaultWakePhrases), isNull);
      expect(matchWake('Assistant was a Norse god.', defaultWakePhrases), isNull);
      expect(matchWake('Hello Robin, come and eat.', defaultWakePhrases), isNull);
      expect(matchWake('', defaultWakePhrases), isNull);
      expect(matchWake('Hello', defaultWakePhrases), isNull);
    });

    test('anywhere finds it mid-sentence', () {
      expect(matchWake('I told him hello Assistant stop', defaultWakePhrases, anywhere: true), 'stop');
    });
  });

  test('levels and room floor', () {
    expect(levelDb(Int16List(100)), lessThan(-150));
    expect(levelDb(Int16List.fromList(List.filled(100, 32767))), closeTo(0, 0.01));
    expect(noiseFloor([]), -55);
    expect(noiseFloor([-200, -200]), -55); // digital silence is ignored
    expect(noiseFloor([-80, -80]), -65); // clamped
    expect(noiseFloor([-50, -40, -60, -45, -55]), closeTo(-54, 0.01)); // numpy.percentile gives the same
  });

  group('BurstCutter', () {
    test('one burst per utterance, with a little audio from before it', () {
      final cut = BurstCutter();
      final room = _noise(30, 30, 1);
      expect(cut.add(_bytes(room)), isEmpty);
      expect(cut.add(_bytes(_speech(12))), isEmpty); // still talking
      final bursts = cut.add(_bytes(_noise(10, 30, 2)));
      expect(bursts, hasLength(1));
      // 5 frames of pre-roll + 12 of speech + 0.6 s of silence (8 frames)
      expect(bursts.single.length, (5 + 12 + 8) * frameSamples);
    });

    test('odd chunk sizes are re-cut into frames', () {
      final cut = BurstCutter();
      final all = _bytes(Int16List.fromList([..._noise(30, 30, 1), ..._speech(12), ..._noise(10, 30, 2)]));
      final bursts = <Int16List>[];
      for (var i = 0; i < all.length; i += 777) {
        bursts.addAll(cut.add(Uint8List.sublistView(all, i, math.min(i + 777, all.length))));
      }
      expect(bursts, hasLength(1));
    });

    test('clicks shorter than 0.3 s are not read', () {
      final cut = BurstCutter();
      cut.add(_bytes(_noise(30, 30, 1)));
      cut.add(_bytes(_speech(2)));
      expect(cut.add(_bytes(_noise(10, 30, 3))), isEmpty);
    });

    test('a long burst is cut at 12 s', () {
      final cut = BurstCutter();
      cut.add(_bytes(_noise(30, 30, 1)));
      expect(cut.add(_bytes(_speech(160))), hasLength(1));
    });

    test('reset drops a partial burst', () {
      final cut = BurstCutter();
      cut.add(_bytes(_noise(30, 30, 1)));
      cut.add(_bytes(_speech(12)));
      cut.reset();
      expect(cut.add(_bytes(_noise(10, 30, 2))), isEmpty);
    });
  });

  test('tone is a WAV of the right length', () {
    final t = tone(880, 120);
    expect(String.fromCharCodes(t.sublist(0, 4)), 'RIFF');
    expect(t.length, 44 + 16000 * 120 ~/ 1000 * 2);
  });

  test('follow-up wait counts down from the last reply, at least 1 s', () {
    final t = DateTime(2026, 12, 5, 12);
    expect(followWait(t, t), 60);
    expect(followWait(t, t.add(const Duration(seconds: 45))), 15);
    expect(followWait(t, t.add(const Duration(minutes: 5))), 1);
  });
}
