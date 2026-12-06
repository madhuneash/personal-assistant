/// How loud Assistant's voice is right now, so the Assistant picture can move with it while he speaks.
library;

import 'dart:math' as math;
import 'dart:typed_data';

const meterFrameMs = 40;

/// Loudness of PCM16 speech, 0 (quiet) to 1 (loud), one value per [meterFrameMs].
List<double> envelope(Uint8List pcm, int rate) {
  final data = ByteData.sublistView(pcm);
  final n = pcm.length ~/ 2;
  final per = math.max(1, rate * meterFrameMs ~/ 1000);
  final out = <double>[];
  for (var start = 0; start < n; start += per) {
    final end = math.min(n, start + per);
    var sum = 0.0;
    for (var i = start; i < end; i++) {
      final v = data.getInt16(i * 2, Endian.little) / 32768.0;
      sum += v * v;
    }
    final db = 20 * math.log(math.sqrt(sum / (end - start)) + 1e-9) / math.ln10;
    out.add(((db + 48) / 36).clamp(0.0, 1.0)); // -48 dB and below is silence, -12 dB is full
  }
  return out;
}

/// Follows the piece of speech being played: [start] it as playback begins, read [level] any time.
class VoiceMeter {
  List<double> _env = const [];
  Stopwatch? _clock;

  void start(List<double> env) {
    _env = env;
    _clock = Stopwatch()..start();
  }

  void stop() => _clock = null;

  double get level {
    final c = _clock;
    if (c == null) return 0;
    final i = c.elapsedMilliseconds ~/ meterFrameMs;
    return i < _env.length ? _env[i] : 0;
  }
}
