# Personal assistant

A private voice and chat assistant that runs on your own PC. You talk to it on the laptop with a wake
phrase ("hello assistant"), or from the phone app over your own Tailscale network. Speech is turned into
text and back on the PC. The answers come from a local model, through the Hermes
agent running in Ubuntu (WSL2). Nothing is sent to a cloud service.

Only a sure voice match with the enrolled owner reaches private data (memory, notes, calendar). Everyone
else talks to the local model only.

## Folders

| Folder | What it is | Language | Tests |
|---|---|---|---|
| `apps/phone/` | Phone app: chat, push-to-talk, hands-free wake phrase, voices screen | Flutter (Dart) | `apps/phone/test/` |
| `sidecars/laptop-voice/` | Laptop voice: wake phrase, speech-to-text, text-to-speech, voice recognition, conversation, the router to modules | Python | `tests/` |
| `sidecars/phone-gateway/` | The phone's door into the PC: pairing, chat password, speech in and out, streamed replies | Python (FastAPI) | `tests/` |
| `services/data-service/` | Encrypted per-person data store and the encryption service that holds the keys | Python | `tests/` |
| `modules/notes/` | Notes, lists, birthdays and the spoken brief | Python | `tests/` |
| `modules/calendar/` | Calendar by voice | Python | `tests/` |
| `modules/linkedin/` | LinkedIn post drafts and picture cards | Python | `tests/` |
| `modules/page-reader/` | Hermes plugin that reads web pages and documents locally | Python | `tests/` |
| `autostart/` | Starts everything at Windows sign-in (scheduled tasks and systemd units) | cmd, bash | |
| `scripts/` | Installers, the app art, the test runner and the private-data check | bash, PowerShell, Python | |
| `docs/` | Design decisions, the data-service design, and the Hermes feature review | Markdown | |
| `features.yaml` | Switches modules on and off | YAML | |

Each Python component keeps its code at the top of its folder and its tests in a `tests/` folder beside it.
The `conftest.py` there puts the component folder on the import path, as the component itself runs.

### How a spoken question travels

```
laptop mic ─► laptop-voice (wake phrase, speech-to-text, who is speaking)
phone app  ─► phone-gateway ─┘                │
                                              ▼
                         router: a module (notes, calendar, LinkedIn) or the agent
                                              │
                    owner, sure match ─► Hermes agent (memory, tools, data service)
                    anyone else       ─► local model only
                                              │
                         text-to-speech ─► laptop speaker or phone
```

## Running the tests

Needs [uv](https://docs.astral.sh/uv/) and, for the phone app, Flutter.

```powershell
.\scripts\run-tests.ps1
```

`-NoFlutter` skips the phone app. One component on its own:

```powershell
uv run --project sidecars/phone-gateway --with cryptography pytest -q modules/notes/tests
```

The Python tests share the phone gateway's environment, which holds the speech libraries the voice code
imports. All test data is invented.

## Setting up

- Ubuntu side (model server, Hermes, SearXNG): `autostart/README.md` and the installers in `scripts/`.
- Laptop voice: `sidecars/laptop-voice/start.ps1`; settings in `sidecars/laptop-voice/config.yaml`.
- Phone: `bash scripts/fetch-phone-wake-model.sh`, then build `apps/phone` with Flutter and pair it with
  `sidecars/phone-gateway/pair.cmd`.
- New app art: `uv run --no-project --with pillow python scripts/make-app-art.py`.

## Keeping private things out

- Personal notes and the private word list live in `docs-private/`, which git ignores.
- `bash scripts/check-private-data.sh` fails if any tracked file contains a word from
  `docs-private/denylist.txt` (one word or phrase per line).
- The pre-commit hook in `.githooks/` blocks keys, `.env` files, recordings and likely secrets. Turn it on
  once with `git config core.hooksPath .githooks`.
