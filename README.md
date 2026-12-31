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
| `modules/stocks/` | Hourly stock watchlist check in Ubuntu: chart patterns with their track record, verified news, event memory (confirmed and unconfirmed) and estimates, live prices, a self-teaching 1% signal and Monday buy prices; Hermes tool `stock_outlook` with quick answers | Python | `test_*.py` (in Ubuntu: `modules/stocks/install.ps1 -TestsOnly`) |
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

## Using it with your own local agent

You don't need Hermes. The laptop voice and the phone gateway talk to any **OpenAI-compatible** server
that streams `/v1/chat/completions`: Ollama, llama.cpp's server, vLLM or LM Studio. In
`sidecars/laptop-voice/config.yaml`, under `agent:`:

- `base_url`: your server, for example `http://127.0.0.1:11434/v1` for Ollama.
- `key_command`: a command that prints the API key. A server without keys still needs one that prints
  something, for example `["cmd", "/c", "echo", "none"]`.
- `voice_prompt`: who the assistant is and how it talks.

With a plain model server you get conversation, the modules and voice recognition. Memory, web search
and tools come from an agent such as Hermes.

## Money tracker

[Money tracker](../../../money-tracker) is a separate, read-only spend tracker for
your bank statements, with a Windows dashboard and an Android app. It works fully on its own. It can
also give this assistant (or any agent that supports **MCP** tools) read-only tools for your totals,
spending and budgets. Its `personal-agent/money_tracker_bridge.py` is added to the agent as an MCP
server, so you can ask "how much did I spend on groceries this month?" or "what is left on my gift
cards?" by voice. The tools are off
until you turn them on, and they work with a local model only. Setup:
[money tracker's assistant guide](../../../money-tracker/blob/main/docs/ASSISTANT.md).

## Farm Manager

[Farm Manager](../../../farm-manager) is a separate app for small farms, with its own website and Android apps. It also
offers this assistant (or any agent that supports **MCP** tools) its records: ask "which goats are due this month?", or
say "log 12 eggs today". It shows an entry before saving it, and can't delete anything. Setup:
[Farm Manager's assistant guide](../../../farm-manager/blob/main/docs/ASSISTANT.md).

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

## Bugs and suggestions

Found a bug, or have an idea? Open an [issue](../../issues/new/choose): there are forms for both.
Pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).

## Keeping private things out

- Personal notes and the private word list live in `docs-private/`, which git ignores.
- `bash scripts/check-private-data.sh` fails if any tracked file contains a word from
  `docs-private/denylist.txt` (one word or phrase per line).
- The pre-commit hook in `.githooks/` blocks keys, `.env` files, recordings and likely secrets. Turn it on
  once with `git config core.hooksPath .githooks`.

## Licence

[MIT](LICENSE). Use it, change it and share it freely. It comes with no warranty. It is a personal project
shared as it is: the setup scripts assume Windows 11 with Ubuntu in WSL2 and an NVIDIA GPU, and may need
changes for other machines.
