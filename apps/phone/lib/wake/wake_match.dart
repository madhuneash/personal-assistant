/// Pure parts of the on-phone wake word: phrase matching, loudness and cutting speech into bursts.
/// No plugins, so it runs in plain `flutter test`. Ported from the laptop (`sidecars/laptop-voice/wake_stt.py`
/// and `voice_assistant.py`); keep the two in step.
library;

import 'dart:collection';
import 'dart:math' as math;
import 'dart:typed_data';

const sampleRate = 16000;
const frameSamples = 1280; // 80 ms

/// Ways speech-to-text writes "hello assistant" (same list as the laptop's `wake.also`).
const defaultWakePhrases = ['hello assistant', 'hello assistance', "hello assistant's"];

final _word = RegExp(r"[A-Za-z']+");
const _trim = ' ,.!?;:-';

/// Null if [text] has no wake phrase, else whatever was said after it (may be empty).
///
/// Normally the phrase must open the utterance, so talking *about* it does not wake. [anywhere] allows it
/// anywhere, for interrupting.
String? matchWake(String text, List<String> phrases, {bool anywhere = false}) {
  final tokens = _word.allMatches(text).toList();
  final words = [for (final m in tokens) m.group(0)!.toLowerCase()];
  for (final phrase in phrases) {
    final want = phrase.toLowerCase().split(RegExp(r'\s+')).where((w) => w.isNotEmpty).toList();
    final starts = anywhere ? words.length - want.length + 1 : math.min(1, words.length);
    for (var start = 0; start < starts; start++) {
      if (start + want.length > words.length) break;
      var same = true;
      for (var i = 0; i < want.length; i++) {
        if (words[start + i] != want[i]) {
          same = false;
          break;
        }
      }
      if (same) {
        var rest = text.substring(tokens[start + want.length - 1].end);
        var i = 0;
        while (i < rest.length && _trim.contains(rest[i])) {
          i++;
        }
        rest = rest.substring(i).trim();
        return rest;
      }
    }
  }
  return null;
}

/// Loudness of PCM16 samples in dB relative to full scale.
double levelDb(Int16List frame) {
  if (frame.isEmpty) return -180;
  var sum = 0.0;
  for (final s in frame) {
    final x = s / 32768.0;
    sum += x * x;
  }
  return 20 * math.log(math.sqrt(sum / frame.length) + 1e-9) / math.ln10;
}

/// Room level from recent frames: the 30th percentile, ignoring digital silence, clamped to a sane range.
double noiseFloor(Iterable<double> levels) {
  final real = levels.where((v) => v > -90).toList()..sort();
  if (real.isEmpty) return -55;
  final pos = (real.length - 1) * 0.3;
  final lo = pos.floor(), hi = pos.ceil();
  final p = real[lo] + (real[hi] - real[lo]) * (pos - lo);
  return p.clamp(-65.0, -30.0);
}

/// Cuts a stream of PCM16 microphone audio into bursts of speech, each ending after a short silence.
///
/// Feed it any chunk size; it works in 80 ms frames. Only loudness numbers are kept between bursts.
class BurstCutter {
  BurstCutter({
    this.marginDb = 9.0,
    this.endSilenceS = 0.6,
    this.minSpeechS = 0.3,
    this.maxBurstS = 12.0,
    this.preRollFrames = 5,
  });

  /// dB over the room for speech to count; higher ignores more background talk (the sensitivity setting).
  double marginDb;
  final double endSilenceS, minSpeechS, maxBurstS;
  final int preRollFrames;

  /// Samples consumed since the start, carried over resets, so a burst's end can be found in the raw audio.
  int consumed = 0;

  /// For each burst the last [add] returned, [consumed] at its end.
  final List<int> ends = [];

  final _levels = ListQueue<double>(); // last 8 s of loudness; pauses give the room level
  final _pre = ListQueue<Int16List>();
  final _frames = <Int16List>[];
  final _carry = BytesBuilder(copy: false);
  double _speechS = 0, _silentS = 0;

  /// Drop any partial burst and buffered audio (keeps the room level).
  void reset() {
    _pre.clear();
    _frames.clear();
    consumed += _carry.length ~/ 2; // dropped, but still part of the raw audio
    _carry.clear();
    _speechS = _silentS = 0;
  }

  /// Room level as measured so far.
  double get roomDb => noiseFloor(_levels);

  /// Feed raw little-endian PCM16 bytes; returns any bursts of speech that finished.
  List<Int16List> add(Uint8List pcm) {
    _carry.add(pcm);
    final all = _carry.takeBytes();
    const frameBytes = frameSamples * 2;
    final whole = all.length - all.length % frameBytes;
    final out = <Int16List>[];
    ends.clear();
    for (var at = 0; at < whole; at += frameBytes) {
      final frame = Int16List(frameSamples);
      frame.buffer.asUint8List().setRange(0, frameBytes, all, at);
      consumed += frameSamples;
      final burst = _feed(frame);
      if (burst != null) {
        out.add(burst);
        ends.add(consumed);
      }
    }
    if (whole < all.length) _carry.add(Uint8List.sublistView(all, whole));
    return out;
  }

  Int16List? _feed(Int16List frame) {
    const secs = frameSamples / sampleRate;
    final level = levelDb(frame);
    _levels.addLast(level);
    if (_levels.length > 100) _levels.removeFirst();
    final loud = level > noiseFloor(_levels) + marginDb;
    if (_frames.isEmpty) {
      if (!loud) {
        _pre.addLast(frame);
        if (_pre.length > preRollFrames) _pre.removeFirst();
        return null;
      }
      _frames
        ..addAll(_pre)
        ..add(frame);
      _pre.clear();
      _speechS = secs;
      _silentS = 0;
      return null;
    }
    _frames.add(frame);
    if (loud) {
      _speechS += secs;
      _silentS = 0;
    } else {
      _silentS += secs;
    }
    if (_silentS < endSilenceS && _frames.length * frameSamples < maxBurstS * sampleRate) return null;
    final spoke = _speechS;
    final audio = Int16List(_frames.length * frameSamples);
    for (var i = 0; i < _frames.length; i++) {
      audio.setRange(i * frameSamples, (i + 1) * frameSamples, _frames[i]);
    }
    _frames.clear();
    _speechS = _silentS = 0;
    return spoke < minSpeechS ? null : audio;
  }
}
