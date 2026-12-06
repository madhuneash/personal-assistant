/// Voices Assistant knows: add a guest from this phone, add the owner's voice as this phone hears it, remove guests.
///
/// Opened only after the owner's password in this app session. Recordings are sent to the PC, turned into
/// voiceprints there and discarded; nothing is saved on the phone.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:record/record.dart';

import 'chat/chat_view.dart';
import 'mic.dart';

const _recordSeconds = 30;
const _minSeconds = 15;

class VoicesApi {
  VoicesApi(this.gateway, this.token, this.key);
  final Uri gateway;
  final String token, key;

  Future<(int, Map<String, dynamic>)> _send(String method, String path,
      {Map<String, String>? query, Uint8List? body}) async {
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 15);
    try {
      final request = await client.openUrl(method, gateway.replace(path: path, queryParameters: query));
      request.headers
        ..set('Authorization', 'Bearer $token')
        ..set('X-Assistant-Key', key);
      if (body != null) {
        request.headers.contentType = ContentType.binary;
        request.contentLength = body.length;
        request.add(body);
      }
      final response = await request.close().timeout(const Duration(seconds: 90));
      final text = await utf8.decodeStream(response);
      final json = text.isEmpty ? <String, dynamic>{} : jsonDecode(text) as Map<String, dynamic>;
      return (response.statusCode, json);
    } finally {
      client.close();
    }
  }

  Future<Map<String, dynamic>> list() async {
    final (status, json) = await _send('GET', '/voices');
    if (status != 200) throw Exception(json['detail'] ?? 'Could not load the voices.');
    return json;
  }

  Future<String> addGuest(String name, Uint8List pcm) async {
    final (status, json) = await _send('POST', '/voices/guest',
        query: {'name': name, 'consent': 'true', 'adult': 'true'}, body: pcm);
    if (status != 200) return '${json['detail'] ?? 'Not saved.'}';
    return json['message'] as String;
  }

  /// Whether the owner has taught Assistant their voice on a phone yet (needs only the pairing).
  static Future<bool> ownerOnPhone(Uri gateway, String token) async {
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 10);
    try {
      final request = await client.getUrl(gateway.replace(path: '/voices/status'));
      request.headers.set('Authorization', 'Bearer $token');
      final response = await request.close().timeout(const Duration(seconds: 15));
      final json = jsonDecode(await utf8.decodeStream(response)) as Map<String, dynamic>;
      return response.statusCode != 200 || json['recognition'] != true || json['owner_on_phone'] == true;
    } catch (_) {
      return true; // unknown: don't nag
    } finally {
      client.close();
    }
  }

  Future<String> addMe(Uint8List pcm) async {
    final (status, json) = await _send('POST', '/voices/me', body: pcm);
    if (status != 200) return '${json['detail'] ?? 'Not saved.'}';
    return json['message'] as String;
  }

  Future<bool> remove(String name) async {
    final (status, _) = await _send('DELETE', '/voices/${Uri.encodeComponent(name)}');
    return status == 200;
  }
}

class VoicesScreen extends StatefulWidget {
  const VoicesScreen({super.key, required this.api, this.teach = false});
  final VoicesApi api;

  /// Go straight to recording the owner's voice on this phone.
  final bool teach;

  @override
  State<VoicesScreen> createState() => _VoicesScreenState();
}

class _VoicesScreenState extends State<VoicesScreen> {
  List<Map<String, dynamic>> people = [];
  String notice = '', passage = '', message = '';
  bool loading = true;

  @override
  void initState() {
    super.initState();
    _load().then((_) {
      if (widget.teach && passage.isNotEmpty && mounted) _record(guest: false);
    });
  }

  Future<void> _load() async {
    setState(() => loading = true);
    try {
      final json = await widget.api.list();
      setState(() {
        people = [for (final p in json['people'] as List) p as Map<String, dynamic>];
        notice = json['notice'] as String;
        passage = json['passage'] as String;
        message = '';
      });
    } catch (e) {
      setState(() => message = '$e'.replaceFirst('Exception: ', ''));
    } finally {
      if (mounted) setState(() => loading = false);
    }
  }

  Future<void> _remove(String name) async {
    final sure = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text('Remove $name?'),
        content: const Text('Assistant will forget this voice. They can be added again later.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(context, true), child: const Text('Remove')),
        ],
      ),
    );
    if (sure != true) return;
    final ok = await widget.api.remove(name);
    setState(() => message = ok ? 'Removed $name.' : 'Could not remove $name.');
    _load();
  }

  Future<void> _record({required bool guest}) async {
    final result = await Navigator.push<String>(
      context,
      MaterialPageRoute(builder: (_) => RecordVoiceScreen(api: widget.api, guest: guest, notice: notice, passage: passage)),
    );
    if (result != null) setState(() => message = result);
    _load();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Voices Assistant knows')),
        body: loading
            ? const Center(child: CircularProgressIndicator())
            : ListView(padding: const EdgeInsets.all(16), children: [
                if (message.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 12),
                    child: Text(message, style: const TextStyle(color: AppColors.gold)),
                  ),
                for (final p in people)
                  ListTile(
                    leading: Icon(p['role'] == 'admin' ? Icons.shield_outlined : Icons.person_outline),
                    title: Text(p['name'] as String),
                    subtitle: Text(p['role'] == 'admin' ? 'Owner · private data' : 'Guest · general answers only'),
                    trailing: p['role'] == 'guest'
                        ? IconButton(
                            icon: const Icon(Icons.delete_outline),
                            tooltip: 'Remove',
                            onPressed: () => _remove(p['name'] as String),
                          )
                        : null,
                  ),
                const SizedBox(height: 16),
                FilledButton.icon(
                  onPressed: passage.isEmpty ? null : () => _record(guest: true),
                  icon: const Icon(Icons.person_add_alt),
                  label: const Text('Add a guest voice'),
                ),
                const SizedBox(height: 8),
                OutlinedButton.icon(
                  onPressed: passage.isEmpty ? null : () => _record(guest: false),
                  icon: const Icon(Icons.record_voice_over_outlined),
                  label: const Text('Teach Assistant my voice on this phone'),
                ),
                const SizedBox(height: 12),
                const Text(
                  'Guests get general answers only, never your private data. Adding your own voice from this '
                  'phone helps Assistant recognise you through the phone microphone.',
                  style: TextStyle(color: AppColors.meta, fontSize: 13),
                ),
              ]),
      );
}

/// One recording: the notice and consent for a guest, then the passage read aloud for 30 seconds.
class RecordVoiceScreen extends StatefulWidget {
  const RecordVoiceScreen({super.key, required this.api, required this.guest, required this.notice, required this.passage});
  final VoicesApi api;
  final bool guest;
  final String notice, passage;

  @override
  State<RecordVoiceScreen> createState() => _RecordVoiceScreenState();
}

class _RecordVoiceScreenState extends State<RecordVoiceScreen> {
  final recorder = AudioRecorder();
  final name = TextEditingController();
  final audio = BytesBuilder(copy: false);
  StreamSubscription<Uint8List>? sub;
  Timer? timer;
  bool adult = false, agreed = false, recording = false, sending = false;
  int seconds = 0;
  String problem = '';

  bool get ready => !widget.guest || (name.text.trim().isNotEmpty && adult && agreed);

  @override
  void dispose() {
    timer?.cancel();
    sub?.cancel();
    recorder.dispose();
    name.dispose();
    super.dispose();
  }

  Future<void> _start() async {
    if (!await recorder.hasPermission()) {
      setState(() => problem = 'Microphone permission is needed.');
      return;
    }
    audio.clear();
    final stream = await recorder.startStream(micConfig); // the same microphone setup as talking
    sub = stream.listen(audio.add);
    setState(() {
      recording = true;
      seconds = 0;
      problem = '';
    });
    timer = Timer.periodic(const Duration(seconds: 1), (_) {
      setState(() => seconds++);
      if (seconds >= _recordSeconds) _finish();
    });
  }

  Future<void> _finish() async {
    timer?.cancel();
    await sub?.cancel();
    sub = null;
    await recorder.stop();
    setState(() {
      recording = false;
      sending = true;
    });
    final pcm = audio.takeBytes(); // sent once, then dropped; never written on the phone
    try {
      final result = widget.guest ? await widget.api.addGuest(name.text.trim(), pcm) : await widget.api.addMe(pcm);
      if (mounted) Navigator.pop(context, result);
    } catch (_) {
      if (mounted) {
        setState(() {
          sending = false;
          problem = 'Cannot reach Assistant. Nothing was saved.';
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: Text(widget.guest ? 'Add a guest voice' : 'Your voice on this phone')),
        body: ListView(padding: const EdgeInsets.all(20), children: [
          if (widget.guest) ...[
            TextField(
              controller: name,
              enabled: !recording && !sending,
              textCapitalization: TextCapitalization.words,
              decoration: const InputDecoration(labelText: "Guest's first name"),
              onChanged: (_) => setState(() {}),
            ),
            const SizedBox(height: 16),
            const Text('Read this to the guest, or let them read it:', style: TextStyle(color: AppColors.meta)),
            const SizedBox(height: 6),
            Text(widget.notice, style: const TextStyle(height: 1.4)),
            CheckboxListTile(
              value: adult,
              onChanged: recording ? null : (v) => setState(() => adult = v ?? false),
              title: const Text('They are an adult'),
              contentPadding: EdgeInsets.zero,
            ),
            CheckboxListTile(
              value: agreed,
              onChanged: recording ? null : (v) => setState(() => agreed = v ?? false),
              title: const Text('They heard the notice and agree'),
              contentPadding: EdgeInsets.zero,
            ),
          ],
          const SizedBox(height: 12),
          Text(widget.guest ? 'They read this aloud in a normal voice:' : 'Read this aloud in your normal voice:',
              style: const TextStyle(color: AppColors.meta)),
          const SizedBox(height: 6),
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              border: Border.all(color: AppColors.gold.withValues(alpha: 0.4)),
              borderRadius: BorderRadius.circular(12),
            ),
            child: Text(widget.passage, style: const TextStyle(fontSize: 17, height: 1.5)),
          ),
          const SizedBox(height: 20),
          if (sending)
            const Center(child: CircularProgressIndicator())
          else if (recording)
            Column(children: [
              Text('Recording… ${_recordSeconds - seconds} s left',
                  style: const TextStyle(color: AppColors.gold, fontSize: 16)),
              const SizedBox(height: 8),
              LinearProgressIndicator(value: seconds / _recordSeconds),
              const SizedBox(height: 12),
              TextButton(
                onPressed: seconds >= _minSeconds ? _finish : null,
                child: const Text('Finished reading'),
              ),
            ])
          else
            FilledButton.icon(
              onPressed: ready ? _start : null,
              icon: const Icon(Icons.mic),
              label: const Text('Start recording (30 s)'),
            ),
          if (problem.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: Text(problem, style: const TextStyle(color: Color(0xFFFFB4AB))),
            ),
        ]),
      );
}
