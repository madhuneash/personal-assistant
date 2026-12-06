# Hermes baseline

"Probed" = re-checked while writing this file. "Earlier test" = tested in the setup session.

| Item | Value | How verified |
|---|---|---|
| Hermes Agent (brain) | v0.23.6 (2026.9.24), stable, commit `a6d60eda2aa6`, git install | Probed: `hermes --version` |
| Hermes Python | 3.14.9 | Probed |
| Host | Ubuntu 24.04 in WSL2 | Probed |
| Model server | llama.cpp bundled with Ollama 0.40.19, `127.0.0.1:8000`, API key, service `assistant-llm` | Probed |
| Model | Qwen3.8-27B `UD-IQ3_S`, 64k context, ~13.6 GB graphics memory | Tested: tool call, long-context recall, voice path |
| Hermes API | `127.0.0.1:8642`, API key, streaming | Earlier test: streaming reply |
| Desktop backend | `127.0.0.1:9119`, session token | Earlier test |
| Desktop app (Windows) | v0.23.5, remote client; its built-in Hermes fails closed | Earlier test |
| Laptop voice | `sidecars/laptop-voice`: sherpa wake word, faster-whisper base.en (CPU), Kokoro | Earlier test, end to end |
| Auto-start | See `autostart/README.md` | Ubuntu cold start tested; real reboot not confirmed |

## Settings applied
- Model provider: `custom:local-vllm` (name kept; the server is llama.cpp). No cloud keys, no Nous account, `nous.guest: false`.
- Command approval: `manual`. Shared metrics: off. Chat title generation: off.
- Speech: local only (Edge TTS replaced).
- API toolsets limited to `web`, `memory`, `session_search`.
- Web search: private SearXNG on `127.0.0.1:8888` (service `assistant-searxng`, commit `21ec628`). Keyless cloud search off. No page reader, so `web_extract` is unavailable. Backups: `*.pre-searxng`.
- Messaging platforms: none configured.
- Borrowing other tools' logins: off. Memory and skill writes need approval. Config backup: `~/.hermes/config.yaml.assistant-bak`.

## Known issues
- Desktop wake-word streaming does not send audio (app v0.23.5); push-to-talk works.
- Voice latency: was about 7 s from end of speech; now about 1.7-2.0 s in a gateway test on the PC (reasoning off for voice, 0.7 s silence wait, `base.en` speech-to-text, one-word reply). Target 1.5 s still not met.
- The voice sidecar ignores API approval events, so gated tool calls time out. The code shows the API can carry approvals; not yet live-tested.
- Model reasoning text can leak into replies.
- WSL can read the Windows drives, so Hermes's terminal tool could too.

## Phone MVP
- Gateway `sidecars/phone-gateway` on `127.0.0.1:8765`, published inside the tailnet only with `tailscale serve`. 6 tests pass.
- Android app `apps/phone` installed by cable (file transfer, no USB debugging). Paired and answered a spoken question (user confirmed).
- Not yet tested: mobile data with Wi-Fi off, gateway auto-start, iOS.
