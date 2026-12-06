/// The Assistant look: a starry backdrop, the Assistant picture that moves with his voice, and a simple transcript.
library;

import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../voice_meter.dart';
import 'history.dart';

class AppColors {
  static const background = Color(0xFF0A1220);
  static const bar = Color(0xFF0F1A2B);
  static const mine = Color(0xFF16233A);
  static const gold = Color(0xFFD9A84E);
  static const assistantText = Color(0xFFF2E7D0);
  static const meta = Color(0xFF8E9AAF);
}

/// The starry sky behind everything.
class AppWallpaper extends StatelessWidget {
  const AppWallpaper({super.key, required this.child});
  final Widget child;

  @override
  Widget build(BuildContext context) => Stack(fit: StackFit.expand, children: [
        Image.asset('assets/art/sky.png', fit: BoxFit.cover),
        Container(color: Colors.black.withValues(alpha: 0.35)),
        child,
      ]);
}

/// The Assistant picture, always still. While he speaks, gold rings spread out from it with his voice.
class AppEmblem extends StatefulWidget {
  const AppEmblem({super.key, this.size = 200, this.glow = false, this.voice});
  final double size;

  /// Brighter halo, e.g. while waiting for "Hello Assistant" or listening.
  final bool glow;

  /// Assistant's voice level; null for a still picture that only breathes.
  final VoiceMeter? voice;

  @override
  State<AppEmblem> createState() => _AppEmblemState();
}

class _AppEmblemState extends State<AppEmblem> with SingleTickerProviderStateMixin {
  late final AnimationController tick = AnimationController(vsync: this, duration: const Duration(seconds: 1))
    ..addListener(_step)
    ..repeat();
  final clock = Stopwatch()..start();
  double level = 0; // smoothed: quick to rise, slower to fall, like a speaker cone

  void _step() {
    final target = widget.voice?.level ?? 0;
    level += (target - level) * (target > level ? 0.55 : 0.18);
  }

  @override
  void dispose() {
    tick.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final size = widget.size;
    final corner = size * 0.162; // the picture's own rounded corners
    return AnimatedBuilder(
      animation: tick,
      builder: (context, child) {
        return CustomPaint(
          painter: _Rings(level: level, phase: clock.elapsedMilliseconds / 1200, size: size, corner: corner),
          child: child,
        );
      },
      // the picture itself never moves
      child: SizedBox.square(
        dimension: size * 1.45,
        child: Center(
          child: Container(
            width: size,
            height: size,
            decoration: BoxDecoration(borderRadius: BorderRadius.circular(corner), boxShadow: [
              BoxShadow(
                color: AppColors.gold.withValues(alpha: widget.glow ? 0.4 : 0.22),
                blurRadius: size * 0.15,
                spreadRadius: size * 0.01,
              ),
            ]),
            child: Image.asset('assets/art/medallion.png', filterQuality: FilterQuality.medium),
          ),
        ),
      ),
    );
  }
}

/// Gold rings spreading out from the picture while Assistant speaks, stronger when he is louder.
class _Rings extends CustomPainter {
  _Rings({required this.level, required this.phase, required this.size, required this.corner});
  final double level, phase, size, corner;

  @override
  void paint(Canvas canvas, Size box) {
    if (level < 0.02) return;
    final c = box.center(Offset.zero);
    for (var k = 0; k < 3; k++) {
      final p = (phase + k / 3) % 1;
      final s = size * (1.02 + 0.4 * p);
      final paint = Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2.5 * (1 - p) + 0.5
        ..color = AppColors.gold.withValues(alpha: (1 - p) * 0.7 * level);
      canvas.drawRRect(
          RRect.fromRectAndRadius(Rect.fromCenter(center: c, width: s, height: s), Radius.circular(corner * s / size)),
          paint);
    }
  }

  @override
  bool shouldRepaint(_Rings old) => true;
}

/// This session's conversation, newest at the bottom.
class ChatList extends StatelessWidget {
  const ChatList({super.key, required this.messages, this.typing = false, this.listening = false});

  final List<ChatMessage> messages;

  /// Assistant is thinking: show his dots.
  final bool typing;

  /// The mic is streaming to Assistant.
  final bool listening;

  @override
  Widget build(BuildContext context) {
    final extra = <Widget>[
      if (typing) const _Thinking(),
      if (listening) const _Listening(),
    ];
    // reversed, so it starts at the bottom and stays there as messages arrive
    return ListView.builder(
      reverse: true,
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 8),
      itemCount: extra.length + messages.length,
      itemBuilder: (context, i) {
        if (i < extra.length) return extra[i];
        final m = messages[messages.length - 1 - (i - extra.length)];
        return m.fromMe ? _Yours(m.text) : _Assistants(m.text);
      },
    );
  }
}

void _copy(BuildContext context, String text) {
  Clipboard.setData(ClipboardData(text: text));
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(const SnackBar(content: Text('Copied'), duration: Duration(seconds: 1)));
}

/// What you said: a navy card with a thin gold edge, on the right.
class _Yours extends StatelessWidget {
  const _Yours(this.text);
  final String text;

  @override
  Widget build(BuildContext context) => Align(
        alignment: Alignment.centerRight,
        child: Padding(
          padding: const EdgeInsets.only(top: 12, left: 56),
          child: GestureDetector(
            onLongPress: () => _copy(context, text),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
              decoration: BoxDecoration(
                color: AppColors.mine.withValues(alpha: 0.9),
                border: Border.all(color: AppColors.gold.withValues(alpha: 0.35)),
                borderRadius: BorderRadius.circular(18),
              ),
              child: Text(text, style: const TextStyle(color: Colors.white, fontSize: 15.5, height: 1.3)),
            ),
          ),
        ),
      );
}

/// What Assistant said: open text with a gold rule down its left side.
class _Assistants extends StatelessWidget {
  const _Assistants(this.text);
  final String text;

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(top: 12, right: 24),
        child: GestureDetector(
          onLongPress: () => _copy(context, text),
          child: Container(
            padding: const EdgeInsets.only(left: 12),
            decoration: const BoxDecoration(border: Border(left: BorderSide(color: AppColors.gold, width: 2.5))),
            child: Text(text, style: const TextStyle(color: AppColors.assistantText, fontSize: 16, height: 1.4)),
          ),
        ),
      );
}

/// Three gold dots rising in turn while Assistant thinks.
class _Thinking extends StatefulWidget {
  const _Thinking();
  @override
  State<_Thinking> createState() => _ThinkingState();
}

class _ThinkingState extends State<_Thinking> with SingleTickerProviderStateMixin {
  late final AnimationController c = AnimationController(vsync: this, duration: const Duration(milliseconds: 1200))
    ..repeat();

  @override
  void dispose() {
    c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(top: 14, left: 14),
        child: AnimatedBuilder(
          animation: c,
          builder: (context, _) => Row(children: [
            for (var i = 0; i < 3; i++)
              Padding(
                padding: const EdgeInsets.only(right: 6),
                child: Opacity(
                  opacity: 0.35 + 0.65 * math.max(0, math.sin((c.value - i * 0.15) * 2 * math.pi)),
                  child: const CircleAvatar(radius: 4, backgroundColor: AppColors.gold),
                ),
              ),
          ]),
        ),
      );
}

/// Shown on the right while the mic is streaming to Assistant.
class _Listening extends StatelessWidget {
  const _Listening();

  @override
  Widget build(BuildContext context) => const Align(
        alignment: Alignment.centerRight,
        child: Padding(
          padding: EdgeInsets.only(top: 12),
          child: Row(mainAxisSize: MainAxisSize.min, children: [
            Icon(Icons.graphic_eq, size: 18, color: AppColors.gold),
            SizedBox(width: 6),
            Text('Listening…', style: TextStyle(color: AppColors.meta, fontStyle: FontStyle.italic)),
          ]),
        ),
      );
}
