import 'dart:math' as math;
import 'dart:typed_data';

/// Accept only an HTTPS gateway address; returns it without path or trailing slash.
Uri? parseGateway(String input) {
  var text = input.trim();
  if (text.isEmpty) return null;
  if (!text.contains('://')) text = 'https://$text';
  final uri = Uri.tryParse(text);
  if (uri == null || uri.scheme != 'https' || uri.host.isEmpty) return null;
  return Uri(scheme: 'https', host: uri.host, port: uri.hasPort ? uri.port : null);
}

/// Wrap mono PCM16 in a WAV header so the platform player accepts it.
Uint8List wav(Uint8List pcm, int rate) {
  final header = ByteData(44);
  void tag(int at, String s) {
    for (var i = 0; i < 4; i++) {
      header.setUint8(at + i, s.codeUnitAt(i));
    }
  }

  tag(0, 'RIFF');
  header.setUint32(4, 36 + pcm.length, Endian.little);
  tag(8, 'WAVE');
  tag(12, 'fmt ');
  header.setUint32(16, 16, Endian.little);
  header.setUint16(20, 1, Endian.little); // PCM
  header.setUint16(22, 1, Endian.little); // mono
  header.setUint32(24, rate, Endian.little);
  header.setUint32(28, rate * 2, Endian.little);
  header.setUint16(32, 2, Endian.little);
  header.setUint16(34, 16, Endian.little);
  tag(36, 'data');
  header.setUint32(40, pcm.length, Endian.little);
  return Uint8List.fromList([...header.buffer.asUint8List(), ...pcm]);
}

/// Re-cut microphone chunks into even-sized pieces the gateway accepts.
class Chunker {
  static const maxBytes = 3200; // 100 ms at 16 kHz
  final _rest = <int>[];

  Iterable<Uint8List> add(Uint8List data) {
    _rest.addAll(data);
    final out = <Uint8List>[];
    while (_rest.length >= 2) {
      final take = _rest.length > maxBytes ? maxBytes : _rest.length & ~1;
      out.add(Uint8List.fromList(_rest.sublist(0, take)));
      _rest.removeRange(0, take);
    }
    return out;
  }
}

/// A short sine beep as WAV (the wake and end-of-conversation sounds).
Uint8List tone(int hz, int ms, {int rate = 16000}) {
  final n = rate * ms ~/ 1000;
  final pcm = Int16List(n);
  final fade = rate ~/ 200; // 5 ms in and out, no clicks
  for (var i = 0; i < n; i++) {
    final edge = i < fade ? i / fade : (n - i < fade ? (n - i) / fade : 1.0);
    pcm[i] = (math.sin(2 * math.pi * hz * i / rate) * 8000 * edge).round();
  }
  return wav(pcm.buffer.asUint8List(), rate);
}

/// Seconds to wait for a follow-up: the conversation idle limit less the time since the last reply ended.
double followWait(DateTime lastHeard, DateTime now, {double idleS = 60}) {
  final left = idleS - now.difference(lastHeard).inMilliseconds / 1000;
  return left < 1 ? 1 : left;
}
