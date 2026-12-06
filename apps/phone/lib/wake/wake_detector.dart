/// On-phone wake word: hears "hello assistant" with no network.
///
/// Speech-to-text (Whisper tiny.en, sherpa-onnx) runs on short bursts of speech in a background isolate, the
/// same approach as the laptop. Privacy: a burst and its text that are not the wake phrase are dropped at once,
/// never shown, logged, saved or sent. Only a burst that opens with the phrase is handed to the caller.
///
/// Reusable: give it PCM16 16 kHz mono microphone bytes with [feed] and listen to [hits].
library;

import 'dart:async';
import 'dart:collection';
import 'dart:io';
import 'dart:isolate';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:path_provider/path_provider.dart';
import 'package:sherpa_onnx/sherpa_onnx.dart' as sherpa;

import 'wake_match.dart';

class WakeHit {
  const WakeHit(this.remainder, this.audio, [this.endAt = 0]);

  /// What was said after the phrase in the same breath ("what time is it"), or empty.
  final String remainder;

  /// The whole burst, phrase included, PCM16 16 kHz mono.
  final Int16List audio;

  /// Where the burst ended in everything fed so far (samples); [WakeDetector.since] gives what came after.
  final int endAt;
}

class WakeDetector {
  WakeDetector({this.phrases = defaultWakePhrases, this.assetDir = 'assets/wake', this.threads = 2});

  final List<String> phrases;
  final String assetDir;
  final int threads;

  static const _files = ['tiny.en-encoder.int8.onnx', 'tiny.en-decoder.int8.onnx', 'tiny.en-tokens.txt'];
  static const _modelVersion = 'whisper-tiny-en-int8-2024-07-13.ok'; // change when the model files change
  static const _maxWaiting = 2; // bursts queued while one is being read; older ones are dropped

  final _hits = StreamController<WakeHit>.broadcast();
  final _cutter = BurstCutter();
  final _waiting = ListQueue<(Int16List, int)>(); // a burst and where it ended
  final _tape = ListQueue<(int, Int16List)>(); // the last few seconds of raw audio, by start position
  int _taped = 0;
  static const _tapeSamples = sampleRate * 20;

  /// While true, [feed] only keeps the audio for [since]: no wake word is looked for.
  bool holding = false;

  /// dB over the room that counts as speech (the sensitivity setting).
  set marginDb(double v) => _cutter.marginDb = v;
  Isolate? _isolate;
  SendPort? _worker;
  ReceivePort? _inbox;
  Completer<String>? _reply;
  bool _busy = false, _closed = false;
  int _epoch = 0; // bumps on reset, so a burst in flight from before is ignored

  /// Fires when the wake phrase opens a burst of speech.
  Stream<WakeHit> get hits => _hits.stream;

  bool get ready => _worker != null;

  /// Room level heard so far, in dB.
  double get roomDb => _cutter.roomDb;

  /// Copy the model out of the app bundle (first run only) and start the background isolate.
  Future<void> start() async {
    if (_worker != null) return;
    final dir = Directory('${(await getApplicationSupportDirectory()).path}/wake');
    await dir.create(recursive: true);
    final marker = File('${dir.path}/$_modelVersion');
    if (!await marker.exists()) {
      for (final name in _files) {
        final data = await rootBundle.load('$assetDir/$name');
        final part = File('${dir.path}/$name.part');
        await part.writeAsBytes(data.buffer.asUint8List(data.offsetInBytes, data.lengthInBytes), flush: true);
        await part.rename('${dir.path}/$name');
      }
      await marker.writeAsString('ok', flush: true); // written last: a cut-short copy is redone
    }
    final inbox = ReceivePort();
    final ready = Completer<SendPort>();
    inbox.listen((message) {
      if (message is SendPort) {
        ready.complete(message);
      } else if (message is String) {
        _reply?.complete(message);
      } else if (message is List && !ready.isCompleted) {
        ready.completeError(StateError('${message.first}'));
      }
    });
    _inbox = inbox;
    _isolate = await Isolate.spawn(_run, [inbox.sendPort, dir.path, threads], errorsAreFatal: false);
    _worker = await ready.future.timeout(const Duration(seconds: 60));
  }

  /// Feed raw PCM16 microphone bytes.
  void feed(Uint8List pcm) {
    if (_closed) return;
    final samples = Int16List(pcm.length ~/ 2);
    samples.buffer.asUint8List().setRange(0, samples.lengthInBytes, pcm);
    _tape.addLast((_taped, samples));
    _taped += samples.length;
    while (_tape.isNotEmpty && _tape.first.$1 + _tape.first.$2.length < _taped - _tapeSamples) {
      _tape.removeFirst();
    }
    if (holding) {
      _cutter.consumed += samples.length; // keep positions in step with the tape
      return;
    }
    final bursts = _cutter.add(pcm);
    for (var i = 0; i < bursts.length; i++) {
      _waiting.addLast((bursts[i], _cutter.ends[i]));
      while (_waiting.length > _maxWaiting) {
        _waiting.removeFirst();
      }
    }
    _next();
  }

  /// Forget any partial or queued speech (call when the mic is used for something else).
  void reset() {
    _cutter.reset();
    _cutter.consumed = _taped; // all audio so far is behind us
    _waiting.clear();
    _epoch++;
  }

  /// Everything fed after [position] (samples), up to the last 20 seconds.
  Int16List since(int position) {
    final out = BytesBuilder(copy: false);
    for (final (start, data) in _tape) {
      final end = start + data.length;
      if (end <= position) continue;
      final from = position > start ? position - start : 0;
      out.add(data.buffer.asUint8List(data.offsetInBytes + from * 2, (data.length - from) * 2));
    }
    final bytes = out.takeBytes();
    return bytes.buffer.asInt16List(bytes.offsetInBytes, bytes.length ~/ 2);
  }

  Future<void> _next() async {
    if (_busy || _waiting.isEmpty || _worker == null) return;
    _busy = true;
    final (burst, endAt) = _waiting.removeFirst();
    final epoch = _epoch;
    try {
      _reply = Completer<String>();
      _worker!.send(TransferableTypedData.fromList([burst]));
      final text = await _reply!.future.timeout(const Duration(seconds: 20));
      if (epoch != _epoch || _closed) return;
      final rest = matchWake(text, phrases);
      if (rest != null) _hits.add(WakeHit(rest, burst, endAt));
      // anything else goes out of scope here, never kept
    } catch (_) {
      // a slow or failed read just misses this burst
    } finally {
      _reply = null;
      _busy = false;
      if (!_closed) _next();
    }
  }

  Future<void> dispose() async {
    _closed = true;
    reset();
    _worker?.send(null);
    _isolate?.kill(priority: Isolate.beforeNextEvent);
    _inbox?.close();
    _isolate = null;
    _worker = null;
    await _hits.close();
  }
}

/// Background isolate: loads the model once, then turns each burst into text.
void _run(List<Object> args) {
  final out = args[0] as SendPort;
  final dir = args[1] as String;
  final threads = args[2] as int;
  final sherpa.OfflineRecognizer recognizer;
  try {
    sherpa.initBindings();
    recognizer = sherpa.OfflineRecognizer(sherpa.OfflineRecognizerConfig(
      model: sherpa.OfflineModelConfig(
        whisper: sherpa.OfflineWhisperModelConfig(
          encoder: '$dir/tiny.en-encoder.int8.onnx',
          decoder: '$dir/tiny.en-decoder.int8.onnx',
        ),
        tokens: '$dir/tiny.en-tokens.txt',
        numThreads: threads,
        debug: false,
      ),
    ));
  } catch (e) {
    out.send(['$e']);
    return;
  }
  final inbox = ReceivePort();
  out.send(inbox.sendPort);
  inbox.listen((message) {
    if (message == null) {
      recognizer.free();
      inbox.close();
      return;
    }
    final pcm = (message as TransferableTypedData).materialize().asInt16List();
    final samples = Float32List(pcm.length);
    for (var i = 0; i < pcm.length; i++) {
      samples[i] = pcm[i] / 32768.0;
    }
    final stream = recognizer.createStream();
    try {
      stream.acceptWaveform(samples: samples, sampleRate: sampleRate);
      recognizer.decode(stream);
      out.send(recognizer.getResult(stream).text);
    } catch (_) {
      out.send('');
    } finally {
      stream.free();
    }
  });
}
