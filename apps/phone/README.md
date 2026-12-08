# Assistant phone app

Talk to Assistant on your PC from your phone, over Tailscale. Android first; iOS builds from the same code.

## Hands-free ("Hello Assistant")

While the app is **open on screen** and hands-free is on (the ear switch at the top), the phone listens for
"Hello Assistant". The wake phrase is heard **on the phone** (Whisper tiny.en through sherpa-onnx, no network):
bursts of speech are turned into text in memory, and anything that is not the wake phrase is dropped at once,
never shown, saved or sent. Nothing goes to the PC until the phrase is heard or you tap.

After the short vibration you just talk. When Assistant has replied, the mic opens again by itself for your next
question, as on the laptop. The conversation ends when you say goodbye (or "thank you", "that's all" and
similar), after 60 seconds with nothing said, after 10 minutes, or when you tap the red **stop** button. A low
beep means it has gone back to waiting for "Hello Assistant".

- You can say the question in the same breath: "Hello Assistant, what time is it?"
- Follow-ups need clear speech close to the phone, so talk in the background does not start a turn.
- One button: the gold mic starts talking; while Assistant listens, thinks or speaks it is a red **stop** that ends everything at once. During a conversation the mic stays on, but only what you say while Assistant is listening is sent; what it hears while he thinks or speaks is dropped on the phone.
- **Pause:** during a conversation a gold **pause** button sits beside the mic. It turns the mic off and stops Assistant
  speaking; a question already asked is still answered and waits. Tap **▶** to carry on where you were: Assistant
  finishes speaking, or listens for your next question. The 10-minute limit does not run while paused.
- Leaving the app (home button, screen off, another app) stops all listening and pauses a conversation; when you
  come back, tap **▶** to carry on. Nothing runs in the background.
- The screen stays on while Assistant listens, thinks or speaks, and for a minute after so you can read the reply. Then it may sleep as usual, which ends listening.
- Hands-free off: the big button works as before, one question per tap.

## This session's chat

What you say and Assistant's replies show under the Assistant picture until you close the app. They are kept in memory
only, never saved on the phone: leaving the app (home button, screen off, another app) keeps them; closing it
(swiping it away, or force stop) clears them. Android may also close an app left in the background for a long time. **⋮ → Clear this chat** clears it sooner. Long-press a message to copy it.

His picture stays still; while he speaks, gold rings spread out from it in time with his voice.

## Typing to Assistant and your password

Type in the box above the mic. Assistant answers typed messages the same way as spoken ones.

- Without your password, typed chat is a **guest**: general answers only, never your private data.
- Tap the **lock** (top right) and enter your password once; it lasts until you close the app (at most 12
  hours, or until the PC restarts; then the lock shows again). Only the PC checks it, against an Argon2id hash;
  the phone never stores it.
- Set or change the password on the PC: run `sidecars/phone-gateway/set-chat-password.cmd`. Five wrong tries in a
  row make that phone wait 15 minutes.

## Assistant's voice on or off

Assistant speaks every reply, spoken or typed. Tap the **speaker** icon (top right) to mute him: replies are then shown
only, and anything he is saying stops at once. Tap again to hear replies. The choice is remembered.

## Voice sensitivity

**⋮ → Voice sensitivity** if Assistant picks up people talking around you:

- **Low**: noisy places. Only a clear, close voice starts a turn; quieter voices around you end it and are turned
  down before Assistant reads what you said.
- **Normal**: most rooms.
- **High**: quiet rooms or a soft voice.

## Voices Assistant knows

**⋮ → Voices Assistant knows** (asks for your password first):

- **Add a guest voice**: their first name, the notice read to them, they confirm they are an adult and agree,
  then they read a passage for 30 seconds. Guests get general answers only. The audio goes to the PC, becomes a
  voiceprint there and is thrown away; nothing is kept on the phone.
- **Teach Assistant my voice on this phone**: adds your voice as the phone microphone hears it, so Assistant recognises you
  better on the phone.
- Remove a guest with the bin icon. The owner can't be removed or replaced from the phone.

## Art

The Assistant picture is the owner's image, `(drawn by the script)`. `scripts/make-app-art.py` cuts the tile
shown in the app and the launcher icons from it, and draws the starry chat wallpaper. To use a new
picture, replace that file (and the tile position at the top of the script if it moved), then from the repo root:

```bash
uv run --no-project --with pillow --with numpy --with scipy python scripts/make-app-art.py
```

## Build

```bash
bash scripts/fetch-phone-wake-model.sh   # from the repo root, once: ~100 MB wake model, checksum-pinned
cd apps/phone
flutter test
flutter build apk --release --split-per-abi --target-platform android-arm64
```

Install `build/app/outputs/flutter-apk/app-arm64-v8a-release.apk` (about 100 MB, most of it the wake model).

The package id is `dev.assistant.phone` (it was `dev.assistant.phone`). Android treats it as a new app:
uninstall the old The assistant app, install this one, and pair again with a new code from the PC.

## Reusing the wake word

`lib/wake/` has no app-specific code. `WakeDetector` takes PCM16 16 kHz mono microphone bytes with `feed()` and
reports `hits` (what was said after the phrase, and the audio). `wake_match.dart` is pure Dart (phrase matching,
loudness, cutting speech into bursts) and mirrors the laptop's `wake_stt.py`. To use it in another Flutter app,
copy `lib/wake/` and `assets/wake/`, add `sherpa_onnx` and `path_provider`, and list the three model files
under `assets` in `pubspec.yaml`.
