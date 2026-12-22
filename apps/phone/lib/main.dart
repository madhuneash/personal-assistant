import 'dart:async';
import 'dart:collection';
import 'dart:convert';
import 'dart:io';

import 'package:audioplayers/audioplayers.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:path_provider/path_provider.dart';
import 'package:record/record.dart';

import 'alerts_background.dart';
import 'chat/chat_view.dart';
import 'chat/history.dart';
import 'inbox_screen.dart';
import 'mic.dart';
import 'protocol.dart';
import 'voice_meter.dart';
import 'voices_screen.dart';
import 'wake/wake.dart';

/// How quiet a voice still counts. Low suits noisy places: it needs a closer voice and ignores more background.
const _sensitivities = {
  'low': ('Low', 'Noisy places: only a clear, close voice counts; background talk is ignored', 14.0),
  'normal': ('Normal', 'Most rooms', 9.0),
  'high': ('High', 'Quiet rooms or a soft voice: picks up speech from further away', 6.0),
};

void main() => runApp(MaterialApp(
      title: 'Assistant',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorSchemeSeed: AppColors.gold,
        brightness: Brightness.dark,
        scaffoldBackgroundColor: AppColors.background,
        appBarTheme: const AppBarTheme(backgroundColor: AppColors.bar, foregroundColor: Colors.white),
      ),
      home: const Home(),
    ));

const _storage = FlutterSecureStorage(); // Android Keystore / iOS Keychain

class Home extends StatefulWidget {
  const Home({super.key});
  @override
  State<Home> createState() => _HomeState();
}

class _HomeState extends State<Home> {
  Uri? gateway;
  String? token;
  bool loaded = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final url = await _storage.read(key: 'gateway');
    final t = await _storage.read(key: 'token');
    setState(() {
      gateway = url == null ? null : Uri.parse(url);
      token = t;
      loaded = true;
    });
  }

  Future<void> _unpair() async {
    await _storage.deleteAll();
    setState(() => token = null);
  }

  @override
  Widget build(BuildContext context) {
    if (!loaded) return const Scaffold();
    if (gateway == null || token == null) {
      return PairScreen(onPaired: (g, t) => setState(() {
            gateway = g;
            token = t;
          }));
    }
    return TalkScreen(gateway: gateway!, token: token!, onUnpair: _unpair);
  }
}

class PairScreen extends StatefulWidget {
  const PairScreen({super.key, required this.onPaired});
  final void Function(Uri gateway, String token) onPaired;
  @override
  State<PairScreen> createState() => _PairScreenState();
}

class _PairScreenState extends State<PairScreen> {
  final address = TextEditingController();
  final code = TextEditingController();
  String message = '';
  bool busy = false;

  Future<void> _pair() async {
    final gateway = parseGateway(address.text);
    if (gateway == null || code.text.trim().length != 8) {
      setState(() => message = 'Enter the https address and the 8-digit code.');
      return;
    }
    setState(() {
      busy = true;
      message = '';
    });
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 15);
    try {
      final request = await client.postUrl(gateway.replace(path: '/pair'));
      request.headers.contentType = ContentType.json;
      request.write(jsonEncode({'code': code.text.trim(), 'name': Platform.operatingSystem}));
      final response = await request.close().timeout(const Duration(seconds: 20));
      final body = await utf8.decodeStream(response);
      if (response.statusCode != 200) {
        setState(() => message = 'Code not accepted. Get a new one on the PC.');
        return;
      }
      final token = (jsonDecode(body) as Map<String, dynamic>)['token'] as String;
      await _storage.write(key: 'gateway', value: gateway.toString());
      await _storage.write(key: 'token', value: token);
      widget.onPaired(gateway, token);
    } catch (_) {
      setState(() => message = 'Cannot reach Assistant. Is Tailscale on?');
    } finally {
      client.close();
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Pair with Assistant')),
        body: ListView(padding: const EdgeInsets.all(24), children: [
          const Center(child: AppEmblem(size: 180)),
          const SizedBox(height: 24),
          TextField(
            controller: address,
            keyboardType: TextInputType.url,
            autocorrect: false,
            decoration: const InputDecoration(labelText: 'PC address (https://…ts.net)'),
          ),
          TextField(
            controller: code,
            keyboardType: TextInputType.number,
            maxLength: 8,
            decoration: const InputDecoration(labelText: 'Pairing code'),
          ),
          FilledButton(onPressed: busy ? null : _pair, child: const Text('Pair')),
          Padding(padding: const EdgeInsets.only(top: 16), child: Text(message)),
        ]),
      );
}

/// idle: nothing on (hands-free off). waiting: mic on, listening on the phone for "hello Assistant".
enum Phase { idle, preparing, waiting, connecting, listening, thinking, speaking }

const _idleS = 60.0; // a conversation ends after this long with nothing said (as on the laptop)
const _maxConversation = Duration(minutes: 10);

class TalkScreen extends StatefulWidget {
  const TalkScreen({super.key, required this.gateway, required this.token, required this.onUnpair});
  final Uri gateway;
  final String token;
  final Future<void> Function() onUnpair;
  @override
  State<TalkScreen> createState() => _TalkScreenState();
}

class _TalkScreenState extends State<TalkScreen> with WidgetsBindingObserver {
  final recorder = AudioRecorder();
  final player = AudioPlayer();
  final beeper = AudioPlayer();
  final queue = Queue<(List<int>, int)>();
  final wake = WakeDetector();
  WebSocket? socket;
  StreamSubscription<List<int>>? mic;
  Future<void> _micQueue = Future.value();
  DateTime lastMicData = DateTime.now();
  late final Timer micWatch;
  StreamSubscription<WakeHit>? hits;
  Chunker chunks = Chunker();
  Phase phase = Phase.idle;
  String error = '';
  final history = ChatHistory(); // in memory until the app is closed, never saved
  final voice = VoiceMeter(); // moves the Assistant picture while he speaks
  ChatMessage? answer; // Assistant's reply bubble while it streams in
  int? audioRate;
  bool playing = false, replyDone = true;
  bool handsFree = true, onScreen = true;
  bool away = false; // on another screen (voices): the mic is theirs
  String sensitivity = 'normal';
  bool speech = true; // Assistant speaks every reply unless this is switched off
  bool teachMe = false; // the owner has not taught Assistant their voice on a phone yet
  String? unlockKey; // the owner's password was given since the app was opened; memory only
  Completer<String?>? unlockReply;
  final textBox = TextEditingController();
  // conversation: open after the wake phrase (or a tap in hands-free mode) until goodbye, silence or the cap
  bool talking = false, byeSaid = false;
  DateTime lastHeard = DateTime.now(), endsAt = DateTime.now();
  // paused: mic off and Assistant quiet; a reply on its way still arrives and waits. Carries on from where it was.
  bool paused = false;
  Phase pausedIn = Phase.idle;
  Duration pausedLeft = Duration.zero; // of the conversation's 10 minutes
  // the screen stays on during a conversation and for a minute after, so you can read the reply
  // stock alerts from the PC's hourly watchlist check: fetched on open, on return and every 10 minutes
  List<Map<String, dynamic>> inboxItems = [];
  int unread = 0;
  Timer? inboxTimer;
  bool inboxOpen = false;
  static const _screen = MethodChannel('assistant/screen');
  bool screenKept = false;
  Timer? screenRelease;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    player.onPlayerComplete.listen((_) {
      playing = false;
      voice.stop();
      _playNext();
    });
    hits = wake.hits.listen(_onWake);
    micWatch = Timer.periodic(const Duration(seconds: 1), (_) => _checkMic());
    _forgetOldChat();
    _checkTeach();
    _checkInbox();
    openInboxRequests.addListener(_openInbox); // a tapped notification opens the inbox (also one that opened the app)
    startAlerts();
    inboxTimer = Timer.periodic(const Duration(minutes: 10), (_) {
      if (onScreen) _checkInbox();
    });
    _storage.read(key: 'speech').then((v) {
      if (v == 'off') setState(() => speech = false);
    });
    _storage.read(key: 'sensitivity').then((v) {
      if (_sensitivities.containsKey(v)) setState(() => sensitivity = v!);
      wake.marginDb = _sensitivities[sensitivity]!.$3;
    });
    _storage.read(key: 'handsfree').then((v) {
      handsFree = v != 'off';
      _startWaiting();
    });
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    inboxTimer?.cancel();
    openInboxRequests.removeListener(_openInbox);
    micWatch.cancel();
    screenRelease?.cancel();
    hits?.cancel();
    mic?.cancel();
    socket?.close();
    textBox.dispose();
    recorder.dispose();
    player.dispose();
    beeper.dispose();
    wake.dispose();
    super.dispose();
  }

  /// The mic never stays on when the app leaves the screen: no wake word, no listening. The session stays:
  /// the chat and the unlock last until the app is closed, and a conversation is paused, not ended.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused || state == AppLifecycleState.hidden) {
      if (!onScreen) return;
      onScreen = false;
      if (_canPause) {
        _pause();
      } else if (!paused) {
        _stopAll();
      }
    } else if (state == AppLifecycleState.resumed && !onScreen) {
      onScreen = true;
      _startWaiting(); // not while paused: the play button carries on
      _checkInbox();
    }
  }

  bool get _canPause =>
      !paused && (phase == Phase.listening || phase == Phase.thinking || phase == Phase.speaking);

  /// Pause the conversation: the mic goes off and Assistant stops speaking mid-sentence. A question already asked
  /// is still answered; the reply waits until you carry on.
  Future<void> _pause() async {
    if (!_canPause) return;
    pausedIn = phase;
    pausedLeft = endsAt.difference(DateTime.now());
    setState(() => paused = true);
    if (phase == Phase.listening) {
      // nothing asked yet: the PC stops waiting for speech, and listening starts again on carrying on
      replyDone = true;
      if (socket?.readyState == WebSocket.open) socket!.add(jsonEncode({'type': 'stop'}));
    }
    voice.stop();
    _keepScreen(false);
    try {
      if (playing) await player.pause();
    } catch (_) {}
    try {
      await _stopMic();
    } catch (_) {}
  }

  /// Carry on from where the conversation was paused.
  Future<void> _resume() async {
    if (!paused) return;
    setState(() {
      paused = false;
      error = '';
    });
    lastHeard = DateTime.now();
    endsAt = lastHeard.add(pausedLeft < const Duration(minutes: 1) ? const Duration(minutes: 1) : pausedLeft);
    if (pausedIn == Phase.listening) return _listen(follow: talking);
    if (playing) {
      _set(Phase.speaking);
      try {
        await player.resume();
      } catch (_) {
        playing = false;
        _playNext();
      }
      return;
    }
    if (queue.isNotEmpty) return _playNext();
    if (replyDone) return _afterReply(); // the reply came while paused: on to your next question
    _set(Phase.thinking); // still on its way
  }

  /// Earlier versions saved the chat to a file; remove it if it is still there.
  Future<void> _forgetOldChat() async {
    try {
      final old = File('${(await getApplicationSupportDirectory()).path}/chat.json');
      if (await old.exists()) await old.delete();
    } catch (_) {}
  }

  void _closeAnswer() => answer = null;

  void _clearChat() => setState(() {
        answer = null;
        history.clear();
      });

  void _set(Phase p, {String? problem}) {
    if (!mounted) return;
    setState(() {
      phase = p;
      if (problem != null) error = problem;
    });
    _keepScreen(p != Phase.idle && p != Phase.waiting);
  }

  /// Screen on while Assistant is listening, thinking or speaking; it may sleep again a minute after.
  void _keepScreen(bool busy) {
    if (busy) {
      screenRelease?.cancel();
      screenRelease = null;
      if (!screenKept) {
        screenKept = true;
        _screen.invokeMethod('keepOn', true).catchError((_) {});
      }
    } else if (screenKept && screenRelease == null) {
      screenRelease = Timer(const Duration(minutes: 1), () {
        screenRelease = null;
        screenKept = false;
        _screen.invokeMethod('keepOn', false).catchError((_) {});
      });
    }
  }

  // ---------------------------------------------------------------- microphone

  /// One mic stream; where its audio goes depends on the phase. During a conversation it stays on, also while
  /// Assistant thinks and speaks, but only audio heard while listening is sent: Assistant never hears himself, and there
  /// is no switching on and off between your questions (which lost words and cut follow-ups short).
  Future<bool> _micOn() => _micStep(() async {
        if (mic != null) return true; // onDone and the watchdog notice a stream that died
        if (!await recorder.hasPermission()) {
          _set(Phase.idle, problem: 'Microphone permission is needed to talk.');
          return false;
        }
        final stream = await recorder.startStream(micConfig);
        debugPrint('assistant: mic on ($phase)'); // events only, never audio or words
        lastMicData = DateTime.now();
        late final StreamSubscription<List<int>> sub;
        sub = stream.listen(_onMic, onDone: () {
          if (mic == sub) mic = null; // ended without us: the next _micOn starts a fresh one
        });
        mic = sub;
        return true;
      });

  /// Mic on and off run one at a time. Overlapping, a slow "off" could stop the recording a newer "on" had
  /// just started, leaving the screen on "Listening…" with no sound going anywhere.
  Future<T> _micStep<T>(Future<T> Function() step) {
    // a plugin call that never returns must not block every later mic step (and the stop button) forever
    final result = _micQueue.then((_) => step().timeout(const Duration(seconds: 4)));
    _micQueue = result.then((_) {}, onError: (_) {});
    return result;
  }

  Future<void> _micOff() async {
    final m = mic;
    mic = null;
    if (m != null) debugPrint('assistant: mic off ($phase)');
    await m?.cancel();
    if (await recorder.isRecording()) await recorder.stop();
  }

  /// If the mic should be on but no sound has arrived for a while, start it again.
  void _checkMic() {
    if (!mounted || !onScreen || paused || (phase != Phase.listening && phase != Phase.waiting)) return;
    if (DateTime.now().difference(lastMicData) < const Duration(seconds: 2)) return;
    lastMicData = DateTime.now(); // one restart at a time
    debugPrint('assistant: no sound for 2 s, restarting the mic');
    _micStep(_micOff).then((_) async {
      if (phase == Phase.listening || phase == Phase.waiting) await _micOn();
    });
  }

  void _onMic(List<int> data) {
    lastMicData = DateTime.now();
    final bytes = data is Uint8List ? data : Uint8List.fromList(data);
    if (phase == Phase.waiting || wake.holding) {
      wake.feed(bytes); // stays on the phone; only the wake phrase (and what follows it) gets through
    } else if (phase == Phase.listening) {
      final ws = socket;
      for (final c in chunks.add(bytes)) {
        if (ws?.readyState == WebSocket.open) ws!.add(c);
      }
    }
  }

  Future<void> _stopMic() async {
    await _micStep(_micOff);
    wake.holding = false;
    wake.reset();
  }

  Future<void> _beep(int hz) async {
    try {
      await beeper.play(BytesSource(tone(hz, 120), mimeType: 'audio/wav'));
      await beeper.onPlayerComplete.first.timeout(const Duration(seconds: 1));
    } catch (_) {}
  }

  // ---------------------------------------------------------------- wake word

  Future<void> _setHandsFree(bool on) async {
    await _storage.write(key: 'handsfree', value: on ? 'on' : 'off');
    setState(() => handsFree = on);
    if (on) {
      if (phase == Phase.idle) _startWaiting();
    } else if (phase == Phase.waiting || phase == Phase.preparing) {
      await _stopMic();
      _set(Phase.idle);
    }
  }

  /// Hands-free: listen on the phone for "hello Assistant" while the app is on screen.
  Future<void> _startWaiting() async {
    if (!handsFree || !onScreen || !mounted || talking || away || paused) return;
    if (phase != Phase.idle && phase != Phase.waiting) return;
    if (!wake.ready) {
      _set(Phase.preparing);
      try {
        await wake.start();
      } catch (_) {
        handsFree = false;
        _set(Phase.idle, problem: 'The wake word could not start on this phone. Tap to talk instead.');
        return;
      }
      if (!handsFree || !onScreen || phase != Phase.preparing) return;
    }
    wake.reset();
    _set(Phase.waiting);
    if (!await _micOn()) return;
  }

  /// The mic stays on: whatever you say right after "Hello Assistant" is kept and sent with it, so the start of
  /// your question is not lost while the phrase is being recognised and the PC is reached.
  Future<void> _onWake(WakeHit hit) async {
    if (phase != Phase.waiting) return;
    wake.holding = true;
    _openConversation();
    setState(() => error = '');
    _set(Phase.connecting);
    HapticFeedback.mediumImpact(); // felt, not heard: a beep would end up in the recording and the voice check
    try {
      final ws = await _connect();
      if (phase != Phase.connecting || !wake.holding) return; // stopped meanwhile
      final after = wake.since(hit.endAt);
      ws.add(jsonEncode({
        'type': 'start',
        'wake': true,
        'wake_s': hit.audio.length / 16000, // the phrase: not a pause in your question
        if (hit.remainder.isNotEmpty) 'said': true, // the question had already begun
        'sensitivity': sensitivity,
        if (!speech) 'speak': false,
      }));
      replyDone = false;
      chunks = Chunker();
      for (final part in [hit.audio, after]) {
        for (final c in chunks.add(part.buffer.asUint8List(part.offsetInBytes, part.lengthInBytes))) {
          ws.add(c);
        }
      }
      wake.holding = false;
      wake.reset();
      _set(Phase.listening); // from here the mic streams live; the PC says when you have finished
    } catch (_) {
      await _stopAll();
      _set(Phase.idle, problem: 'Cannot reach Assistant. Is Tailscale on and the PC awake?');
      _startWaiting();
    }
  }

  // ---------------------------------------------------------------- conversation

  void _openConversation() {
    talking = true;
    byeSaid = false;
    lastHeard = DateTime.now();
    endsAt = lastHeard.add(_maxConversation);
  }

  Future<void> _endConversation({bool sound = true}) async {
    final was = talking;
    talking = false;
    byeSaid = false;
    await _stopMic();
    _set(Phase.idle);
    if (was && sound && onScreen) await _beep(440);
    _startWaiting();
  }

  /// Interrupt everything; hands-free goes back to waiting for the wake word. Everything visible stops at once;
  /// only then is the mic switched off, so a slow mic can never make the stop button seem dead.
  Future<void> _stopAll() async {
    paused = false;
    queue.clear();
    playing = false;
    replyDone = true;
    talking = false;
    byeSaid = false;
    _closeAnswer();
    voice.stop();
    if (socket?.readyState == WebSocket.open) socket!.add(jsonEncode({'type': 'stop'}));
    _set(Phase.idle);
    wake.holding = false;
    try {
      await player.stop();
    } catch (_) {}
    try {
      await _stopMic();
    } catch (_) {}
  }

  Future<void> _stopPressed() async {
    await _stopAll();
    _startWaiting();
  }

  Future<WebSocket> _connect() async {
    if (socket?.readyState == WebSocket.open) return socket!;
    final ws = await WebSocket.connect(
      widget.gateway.replace(scheme: 'wss', path: '/talk').toString(),
      headers: {'Authorization': 'Bearer ${widget.token}'},
    ).timeout(const Duration(seconds: 20));
    ws.listen(_onMessage, onDone: () => _lost(ws), onError: (_) => _lost(ws), cancelOnError: true);
    return socket = ws;
  }

  void _lost(WebSocket ws) {
    if (socket != ws) return;
    socket = null;
    if (paused) {
      // the next turn connects again; only an answer still on its way is lost
      if (!replyDone && mounted) {
        replyDone = true;
        setState(() => error = 'The connection dropped while paused, so that answer was lost. Ask again.');
      }
      return;
    }
    if (phase != Phase.idle && phase != Phase.waiting && !playing) {
      _stopAll().then((_) {
        _set(Phase.idle, problem: 'Connection lost. If this repeats, unpair and pair again.');
        _startWaiting();
      });
    }
  }

  /// Open the mic and stream to the PC, which says when you have finished.
  Future<void> _listen({required bool follow}) async {
    _set(Phase.connecting);
    try {
      final ws = await _connect();
      if (phase != Phase.connecting) return; // stopped while connecting
      ws.add(jsonEncode({
        'type': 'start',
        'sensitivity': sensitivity,
        if (!speech) 'speak': false,
        if (follow) 'follow': true,
        if (follow) 'wait_s': followWait(lastHeard, DateTime.now(), idleS: _idleS),
      }));
      replyDone = false;
      chunks = Chunker();
      _set(Phase.listening);
      if (!await _micOn()) await _endConversation(sound: false);
    } catch (_) {
      await _stopAll();
      _set(Phase.idle, problem: 'Cannot reach Assistant. Is Tailscale on and the PC awake?');
      _startWaiting();
    }
  }

  /// The mic button: start talking (a whole conversation in hands-free mode).
  Future<void> _talk() async {
    if (phase == Phase.connecting || phase == Phase.preparing) return;
    await _stopAll();
    setState(() => error = '');
    if (handsFree) _openConversation();
    await _listen(follow: false);
  }

  /// Typed chat: answered in text only. It reaches your private data only after your password this session.
  Future<void> _sendText() async {
    final text = textBox.text.trim();
    if (text.isEmpty || phase == Phase.connecting) return;
    textBox.clear();
    await _stopAll();
    setState(() {
      error = '';
      history.add(fromMe: true, text: text);
      answer = null;
    });
    _set(Phase.connecting);
    try {
      final ws = await _connect();
      replyDone = false;
      ws.add(jsonEncode({
        'type': 'text',
        'text': text,
        if (unlockKey != null) 'key': unlockKey,
        if (!speech) 'speak': false,
      }));
      _set(Phase.thinking);
    } catch (_) {
      _set(Phase.idle, problem: 'Cannot reach Assistant. Is Tailscale on and the PC awake?');
      _startWaiting();
    }
  }

  /// Ask for the owner's password once per app session. Only the PC checks it (Argon2id); nothing is stored here.
  Future<bool> _askPassword() async {
    if (unlockKey != null) return true;
    final field = TextEditingController();
    final password = await showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Your password'),
        content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Text('Typed chat reaches your private data only after this. Asked once each time you open Assistant.',
              style: TextStyle(color: AppColors.meta, fontSize: 13)),
          TextField(
            controller: field,
            obscureText: true,
            autofocus: true,
            enableSuggestions: false,
            autocorrect: false,
            onSubmitted: (v) => Navigator.pop(context, v),
          ),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(context, field.text), child: const Text('Unlock')),
        ],
      ),
    );
    field.dispose();
    if (password == null || password.isEmpty) return false;
    try {
      final ws = await _connect();
      final reply = unlockReply = Completer<String?>();
      ws.add(jsonEncode({'type': 'unlock', 'password': password}));
      final problem = await reply.future.timeout(const Duration(seconds: 20));
      if (!mounted) return false;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(problem ?? 'Unlocked until you close the app.'), duration: const Duration(seconds: 2)));
      setState(() {});
      return problem == null;
    } catch (_) {
      if (mounted) setState(() => error = 'Cannot reach Assistant to check the password.');
      return false;
    } finally {
      unlockReply = null;
    }
  }

  void _lock() {
    final key = unlockKey;
    if (key == null) return;
    unlockKey = null;
    if (socket?.readyState == WebSocket.open) socket!.add(jsonEncode({'type': 'lock', 'key': key}));
    if (mounted) setState(() {});
  }

  /// Speech on: every reply is spoken (typed ones too). Off: replies are shown only, and stop talking at once.
  Future<void> _setSpeech(bool on) async {
    await _storage.write(key: 'speech', value: on ? 'on' : 'off');
    setState(() => speech = on);
    if (on) return;
    queue.clear();
    playing = false;
    voice.stop();
    await player.stop();
    if (replyDone && phase == Phase.speaking) _afterReply();
  }

  Future<void> _chooseSensitivity() async {
    final chosen = await showDialog<String>(
      context: context,
      builder: (context) => SimpleDialog(
        title: const Text('Voice sensitivity'),
        children: [
          for (final e in _sensitivities.entries)
            ListTile(
              leading: Icon(e.key == sensitivity ? Icons.radio_button_checked : Icons.radio_button_unchecked,
                  color: AppColors.gold),
              title: Text(e.value.$1),
              subtitle: Text(e.value.$2),
              onTap: () => Navigator.pop(context, e.key),
            ),
        ],
      ),
    );
    if (chosen == null) return;
    await _storage.write(key: 'sensitivity', value: chosen);
    wake.marginDb = _sensitivities[chosen]!.$3;
    setState(() => sensitivity = chosen);
  }

  Future<void> _openVoices({bool teach = false}) async {
    if (!await _askPassword() || !mounted) return;
    away = true;
    await _stopAll(); // the recording screen needs the mic
    if (!mounted) return;
    await Navigator.push(context, MaterialPageRoute(
        builder: (_) => VoicesScreen(api: VoicesApi(widget.gateway, widget.token, unlockKey!), teach: teach)));
    away = false;
    _checkTeach();
    _startWaiting();
  }

  Future<void> _checkInbox() async {
    try {
      final items = await InboxApi.fetch(widget.gateway, widget.token);
      final seen = await _storage.read(key: 'inbox_seen');
      if (mounted) {
        setState(() {
          inboxItems = items;
          unread = unreadCount(items, seen);
        });
      }
    } catch (_) {
      // the PC is away: keep what we had; the badge catches up next time
    }
  }

  Future<void> _openInbox() async {
    if (inboxOpen) return;
    inboxOpen = true;
    await _checkInbox(); // a notification may be newer than the last check
    if (inboxItems.isNotEmpty) {
      await _storage.write(key: 'inbox_seen', value: inboxItems.first['id'] as String);
      await checkAndNotify(items: inboxItems, show: false); // seen here: no pop-up for these later
    }
    if (!mounted) {
      inboxOpen = false;
      return;
    }
    setState(() => unread = 0);
    await Navigator.push(context, MaterialPageRoute(
        builder: (_) => InboxScreen(gateway: widget.gateway, token: widget.token, items: inboxItems)));
    inboxOpen = false;
    _checkInbox();
  }

  /// Assistant knows the owner's voice from the PC microphone; through the phone it sounds different, so offer
  /// (until done or dismissed) to teach it the phone's version once.
  Future<void> _checkTeach() async {
    if (await _storage.read(key: 'teach_dismissed') == 'yes') return;
    final done = await VoicesApi.ownerOnPhone(widget.gateway, widget.token);
    if (mounted) setState(() => teachMe = !done);
  }

  Widget _teachCard() => Container(
        margin: const EdgeInsets.fromLTRB(16, 4, 16, 2),
        padding: const EdgeInsets.fromLTRB(14, 8, 4, 8),
        decoration: BoxDecoration(
          color: AppColors.mine.withValues(alpha: 0.9),
          border: Border.all(color: AppColors.gold.withValues(alpha: 0.45)),
          borderRadius: BorderRadius.circular(14),
        ),
        child: Row(children: [
          const Expanded(
            child: Text('Teach Assistant your voice on this phone (30 s), so it knows it is you here as on the PC.',
                style: TextStyle(fontSize: 13.5, height: 1.3)),
          ),
          TextButton(onPressed: () => _openVoices(teach: true), child: const Text('Teach')),
          IconButton(
            icon: const Icon(Icons.close, size: 18),
            tooltip: 'Not now',
            onPressed: () {
              _storage.write(key: 'teach_dismissed', value: 'yes');
              setState(() => teachMe = false);
            },
          ),
        ]),
      );

  /// After a reply has been spoken: listen for a follow-up, or end the conversation.
  Future<void> _afterReply() async {
    if (paused) return; // carrying on does this
    if (!talking) {
      _set(Phase.idle);
      _startWaiting();
      return;
    }
    lastHeard = DateTime.now();
    if (byeSaid || DateTime.now().isAfter(endsAt)) {
      await _endConversation(sound: !byeSaid); // the goodbye was already spoken
      return;
    }
    await _listen(follow: true);
  }

  void _onMessage(dynamic data) {
    if (data is List<int>) {
      final rate = audioRate;
      if (rate != null && !replyDone && speech) {
        queue.add((data, rate));
        _playNext();
      }
      return;
    }
    final m = jsonDecode(data as String) as Map<String, dynamic>;
    if (m['type'] == 'unlocked' || m['type'] == 'unlock_failed') {
      if (m['type'] == 'unlocked') unlockKey = m['key'] as String;
      unlockReply?.complete(m['type'] == 'unlocked' ? null : m['message'] as String);
      return;
    }
    if (m['type'] == 'locked') {
      // the PC's unlock ended (after 12 hours, or the PC restarted): this reply comes as to a guest
      setState(() {
        unlockKey = null;
        error = 'Your unlock ended, so Assistant answered as a guest. Tap the lock to unlock again.';
      });
      return;
    }
    if (replyDone && m['type'] != 'stopped') return; // late messages from a stopped turn
    if (paused && (m['type'] == 'idle' || m['type'] == 'empty')) {
      replyDone = true; // nothing was asked: listen again on carrying on
      pausedIn = Phase.listening;
      return;
    }
    switch (m['type']) {
      case 'endpoint': // you have finished: the mic stays on, but nothing more is sent
        _set(Phase.thinking);
      case 'idle': // nobody spoke in time
        replyDone = true;
        if (talking) {
          _endConversation();
        } else {
          _stopMic();
          _set(Phase.idle, problem: 'No speech heard.');
          _startWaiting();
        }
      case 'empty': // sound, but no words
        replyDone = true;
        if (talking && DateTime.now().difference(lastHeard).inSeconds < _idleS) {
          _listen(follow: true);
        } else if (talking) {
          _endConversation();
        } else {
          _set(Phase.idle, problem: 'I could not make out any words.');
          _startWaiting();
        }
      case 'transcript':
        setState(() {
          error = '';
          history.add(fromMe: true, text: m['text'] as String);
          answer = null;
        });
      case 'bye':
        byeSaid = true;
      case 'reply': // the whole reply so far, growing as Assistant writes it
        setState(() {
          final text = m['text'] as String;
          final a = answer;
          if (a == null) {
            answer = history.add(fromMe: false, text: text);
          } else {
            a.text = text;
          }
        });
      case 'audio':
        audioRate = m['rate'] as int;
      case 'done':
        replyDone = true;
        _closeAnswer();
        if (!playing && queue.isEmpty) _afterReply();
      case 'error':
        replyDone = true;
        _stopAll().then((_) {
          _set(Phase.idle, problem: m['message'] as String);
          _startWaiting();
        });
    }
  }

  Future<void> _playNext() async {
    if (playing || paused) return; // paused: the reply's audio waits in the queue
    if (queue.isEmpty) {
      if (replyDone && phase == Phase.speaking) _afterReply();
      return;
    }
    playing = true;
    final (pcm, rate) = queue.removeFirst();
    _set(Phase.speaking);
    final bytes = Uint8List.fromList(pcm);
    final env = envelope(bytes, rate);
    await player.play(BytesSource(wav(bytes, rate), mimeType: 'audio/wav'));
    if (playing) voice.start(env); // from when the sound starts, so the picture moves in time with it
  }

  @override
  Widget build(BuildContext context) {
    final listening = phase == Phase.listening && !paused;
    final waiting = phase == Phase.waiting;
    final busy = phase != Phase.idle && phase != Phase.waiting;
    final quiet = history.messages.isEmpty && !busy; // nothing yet: a bigger Assistant in the middle
    return Scaffold(
      appBar: AppBar(
        title: const Text('Assistant', style: TextStyle(letterSpacing: 1.5, fontWeight: FontWeight.w600)),
        actions: [
          Tooltip(
            message: 'Hands-free: listen for "Hello Assistant" while the app is open',
            child: Row(children: [
              const Icon(Icons.hearing, size: 20),
              Switch(value: handsFree, onChanged: _setHandsFree),
            ]),
          ),
          IconButton(
            tooltip: speech ? "Assistant's voice is on · tap to mute" : "Assistant's voice is off · tap to hear replies",
            icon: Icon(speech ? Icons.volume_up_rounded : Icons.volume_off_rounded,
                color: speech ? AppColors.gold : AppColors.meta),
            onPressed: () => _setSpeech(!speech),
          ),
          IconButton(
            tooltip: unread == 0 ? 'Stock alerts' : '$unread new stock alert${unread == 1 ? '' : 's'}',
            icon: Badge(
              isLabelVisible: unread > 0,
              label: Text('$unread'),
              backgroundColor: AppColors.gold,
              textColor: AppColors.background,
              child: const Icon(Icons.show_chart_rounded),
            ),
            onPressed: _openInbox,
          ),
          IconButton(
            tooltip: unlockKey == null ? 'Unlock typed chat with your password' : 'Unlocked · tap to lock',
            icon: Icon(unlockKey == null ? Icons.lock_outline : Icons.lock_open, color: unlockKey == null ? null : AppColors.gold),
            onPressed: () => unlockKey == null ? _askPassword() : _lock(),
          ),
          PopupMenuButton<String>(
            onSelected: (v) async {
              if (v == 'clear') {
                _clearChat();
              } else if (v == 'sensitivity') {
                _chooseSensitivity();
              } else if (v == 'voices') {
                _openVoices();
              } else if (v == 'unpair') {
                await _stopAll();
                await widget.onUnpair();
              }
            },
            itemBuilder: (context) => [
              PopupMenuItem(value: 'sensitivity', child: Text('Voice sensitivity: ${_sensitivities[sensitivity]!.$1}')),
              const PopupMenuItem(value: 'voices', child: Text('Voices Assistant knows')),
              const PopupMenuItem(value: 'clear', child: Text('Clear this chat')),
              const PopupMenuItem(value: 'unpair', child: Text('Unpair this phone')),
            ],
          ),
        ],
      ),
      body: AppWallpaper(
        child: SafeArea(
          top: false,
          child: Column(children: [
            if (quiet) const Spacer(),
            TweenAnimationBuilder<double>(
              tween: Tween(end: quiet ? 220 : 120),
              duration: const Duration(milliseconds: 450),
              curve: Curves.easeInOut,
              builder: (context, size, _) => AppEmblem(size: size, glow: waiting || listening, voice: voice),
            ),
            Text(_hint(),
                textAlign: TextAlign.center,
                style: TextStyle(
                  color: phase == Phase.speaking ? AppColors.gold : AppColors.meta,
                  fontSize: 15,
                  letterSpacing: 0.3,
                )),
            if (quiet) ...[
              const SizedBox(height: 6),
              const Text('This chat is never saved; it clears when you close the app.',
                  style: TextStyle(color: AppColors.meta, fontSize: 12.5)),
              const Spacer(),
            ] else
              Expanded(
                child: ChatList(
                  messages: history.messages,
                  typing: phase == Phase.thinking && answer == null,
                  listening: listening,
                ),
              ),
            if (teachMe) _teachCard(),
            if (error.isNotEmpty)
              Container(
                margin: const EdgeInsets.fromLTRB(16, 4, 16, 6),
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                decoration: BoxDecoration(color: const Color(0xFF3A1D1D), borderRadius: BorderRadius.circular(8)),
                child: Text(error, style: const TextStyle(color: Color(0xFFFFB4AB))),
              ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 6, 8, 0),
              child: Row(children: [
                Expanded(
                  child: TextField(
                    controller: textBox,
                    minLines: 1,
                    maxLines: 4,
                    maxLength: 2000,
                    textInputAction: TextInputAction.send,
                    onSubmitted: (_) => _sendText(),
                    decoration: InputDecoration(
                      hintText: unlockKey == null ? 'Type to Assistant (as a guest)' : 'Type to Assistant',
                      counterText: '',
                      isDense: true,
                      filled: true,
                      fillColor: AppColors.mine.withValues(alpha: 0.85),
                      border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(22),
                        borderSide: BorderSide(color: AppColors.gold.withValues(alpha: 0.35)),
                      ),
                    ),
                  ),
                ),
                IconButton(
                  icon: const Icon(Icons.send_rounded, color: AppColors.gold),
                  tooltip: 'Send',
                  onPressed: _sendText,
                ),
              ]),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 14),
              // the mic to start; while anything is going on, stop, which ends it all at once. Beside it during a
              // conversation, pause and carry on later; an empty space on the other side keeps the mic centred.
              child: Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                const SizedBox.square(dimension: 52),
                const SizedBox(width: 22),
                SizedBox.square(
                  dimension: 68,
                  child: FilledButton(
                    style: FilledButton.styleFrom(
                      shape: const CircleBorder(),
                      padding: EdgeInsets.zero,
                      backgroundColor: busy ? Colors.redAccent : AppColors.gold,
                      foregroundColor: const Color(0xFF14110A),
                    ),
                    onPressed: busy ? _stopPressed : _talk,
                    child: Icon(busy ? Icons.stop_rounded : Icons.mic, size: 30, semanticLabel: busy ? 'Stop' : 'Talk'),
                  ),
                ),
                const SizedBox(width: 22),
                SizedBox.square(
                  dimension: 52,
                  child: paused || _canPause
                      ? OutlinedButton(
                          style: OutlinedButton.styleFrom(
                            shape: const CircleBorder(),
                            padding: EdgeInsets.zero,
                            side: const BorderSide(color: AppColors.gold, width: 1.5),
                            foregroundColor: AppColors.gold,
                            backgroundColor: paused ? AppColors.gold.withValues(alpha: 0.18) : null,
                          ),
                          onPressed: paused ? _resume : _pause,
                          child: Icon(paused ? Icons.play_arrow_rounded : Icons.pause_rounded,
                              size: 28, semanticLabel: paused ? 'Carry on' : 'Pause'),
                        )
                      : null,
                ),
              ]),
            ),
          ]),
        ),
      ),
    );
  }

  String _hint() => paused
      ? (replyDone || pausedIn == Phase.listening ? 'Paused · tap ▶ to carry on' : 'Paused · Assistant is still answering; tap ▶ to hear it')
      : switch (phase) {
        Phase.idle => handsFree ? 'Tap the mic to talk' : 'Hands-free is off · tap the mic to talk',
        Phase.preparing => 'Getting ready…',
        Phase.waiting => 'Say "Hello Assistant"',
        Phase.connecting => 'Connecting…',
        Phase.listening => talking ? 'Listening… say goodbye or tap stop to end' : 'Listening…',
        Phase.thinking => 'Thinking…',
        Phase.speaking => 'Assistant is speaking',
      };
}
