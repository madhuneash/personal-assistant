import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:assistant_phone/wake/wake.dart';

Int16List _tone(int frames, int amp) => Int16List.fromList(
    List.generate(frames * frameSamples, (i) => (math.sin(2 * math.pi * 220 * i / sampleRate) * amp).round()));

Uint8List _bytes(Int16List x) => x.buffer.asUint8List();

void main() {
  test('a burst says where it ended in the raw audio', () {
    final cut = BurstCutter();
    final room = _tone(30, 30), speech = _tone(12, 6000), after = _tone(10, 30);
    cut.add(_bytes(room));
    cut.add(_bytes(speech));
    expect(cut.add(_bytes(after)), hasLength(1));
    expect(cut.ends.single, (30 + 12 + 8) * frameSamples); // 0.6 s (8 frames) of silence closes it
  });

  test('what you say right after "Hello Assistant" is kept while it is being recognised', () {
    final wake = WakeDetector(); // the model is never loaded here: only the tape is used
    final before = _tone(30, 30), phrase = _tone(12, 6000), pause = _tone(8, 30);
    wake.feed(_bytes(before));
    wake.feed(_bytes(phrase));
    wake.feed(_bytes(pause)); // the burst ends here
    final endAt = (30 + 12 + 8) * frameSamples;
    wake.holding = true; // recognised: keep recording, look for nothing
    final question = _tone(20, 5000);
    wake.feed(_bytes(question));
    final kept = wake.since(endAt);
    expect(kept.length, question.length);
    expect(kept[100], question[100]);
    wake.holding = false;
    wake.reset();
    wake.feed(_bytes(_tone(5, 30)));
    expect(wake.since(endAt + question.length).length, 5 * frameSamples); // positions stay in step
  });
}
