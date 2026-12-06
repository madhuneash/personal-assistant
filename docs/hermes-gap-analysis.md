# Hermes gap analysis (Stage 1)

Hermes v0.23.6, commit `a6d60eda`. Specs: the private plan prompts, which are not in this repo. The numbered rows below are the requirement list.

**Status:** Native (works out of the box, tested), Config, Skill/MCP, Sidecar, Core change, Not possible, Unverified.
**Evidence:** `live` = probed or run for this analysis; `test` = run in the setup session; `code` / `doc` = read only, not run. A Config or Sidecar status backed only by `code` / `doc` still has to pass its layer's exit test.
**Effort** S/M/L. **Risk** L/M/H.
No row needs a Hermes core change.

## Fix first (cheap, high risk until done)
1. `auth.adopt_external_logins` is `true`: Hermes may borrow a Claude Code login. Set it to `false` (live).
2. Ubuntu can read the Windows drives and launch Windows programs. Disable automount and interop in `/etc/wsl.conf` (live).
3. Web search sends queries to keyless third-party services by default, and already has (logs).
4. Memory and skill writes need no approval, on the same surface that reads web pages (code).
5. `session_search` on the API reads the whole profile history with no per-person filter (code). No visitor use until fixed.

## Spec conflicts and corrections
- Guests (backup) are replaced by multi-user roles.
- Paid routing (backup: Claude API) is optional; the default is local only.
- Meeting mode (backup) is parked; only simple voice recording remains.
- The PWA (backup) is replaced by a native phone app.
- The spec says Ollama for the local model; vLLM serves it, and Ollama is for on-demand models.
- The spec says `claude -p` draws from a separate credit since June 2026. Anthropic's support page says that change is paused, so it still uses subscription limits ([source](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan)).
- The earlier note "the API cannot answer approval prompts" looks wrong for streaming requests (code). The voice sidecar ignores the event. Live-test before enabling gated tools.

## 1. Interface and access
| # | Requirement | Hermes status | Evidence | How to close the gap | Effort | Risk |
|---|---|---|---|---|---|---|
| 1 | No messaging platforms enabled | Native | live: only `api_server` connected | Never add platform tokens | S | L |
| 2 | Keep them off; no outbound chat connections | Config | doc: managed scope | Pin platforms off in `/etc/hermes`; health check asserts it | S | M |
| 3 | API server works without messaging (needs the gateway process) | Native | live | Keep `gateway run` auto-started | S | L |
| 4 | API, dashboard, model server on localhost | Native | live: `ss -ltn` | None | S | L |
| 5 | API key required | Native | live: `/v1/models` returns 401 | Key never leaves the PC | S | L |
| 6 | Tailscale-only remote access with HTTPS | Unverified | not installed | Install on Windows; `tailscale serve` to the gateway only; ACL | S | M |
| 7 | Only a phone gateway exposed, per-device auth | Sidecar | doc: one API key = full owner | Pairing, revocable tokens, rate limits | L | H |
| 8 | Phone client: native app, one talk button | Sidecar | code: no first-party phone app | Assistant app (Android first, iOS later) | L | M |
| 9 | Existing clients (Conduit, Console, The Abyss, Clawket) | Unverified | web pages only: Conduit needs the Hermes key on the phone; Console needs the dashboard; The Abyss shows no source; Clawket uses cloud transcription | Build our own (decided) | S | M |
| 10 | Laptop wake word on device | Sidecar | test: built | Done | S | L |
| 11 | Hermes desktop wake word instead | Unverified | test: app v0.23.5 sends no audio | Retest after an app update | S | L |
| 12 | Laptop switch: wake / button / off | Sidecar | code: typed commands | Tray or hotkey; remember the mode | S | L |
| 13 | Nothing stored or sent before the wake word | Sidecar | code: memory only | Done | S | L |
| 14 | Phone button only; mic off until pressed; indicator; silence stop | Sidecar | spec; not built | In the app | M | M |
| 15 | Optional phone always-listening, off by default | Sidecar | spec; not built | Foreground only, persistent indicator, battery warning | M | M |
| 16 | Guests: button only | Sidecar | doc: no API roles | Gateway enforces from the speaker session | M | H |
| 17 | Never record outside these modes | Sidecar | code: no audio written | Recording stays a separate command | S | M |

## 2. Models and routing
| # | Requirement | Hermes status | Evidence | How to close the gap | Effort | Risk |
|---|---|---|---|---|---|---|
| 18 | Local model default | Config | test: tool call, 64k prompt | Done | S | L |
| 19 | Paid provider "none" | Config | live: no cloud keys | Plus fix-first 1 | S | H |
| 20 | Claude API option | Config | code: provider plugin | Console key via a secrets source; never the subscription login | S | M |
| 21 | Copilot option (`copilot-acp` first) | Unverified | doc: catalog plugin | Needs: install plugin and CLI in WSL, log in, one tool call, 64k context, request quota, terms | M | M |
| 22 | Switch or disable provider by config only | Config | doc: `model_routes` | Named routes | S | L |
| 23 | Automatic local/paid routing | Skill/MCP | code: no classifier built in | Gateway picks the provider per request | M | M |
| 24 | Delegation to a second model | Config | doc | Model-chosen, so not a policy control | S | M |
| 25 | Log every routing decision | Skill/MCP | doc: response reports provider; no decision log | Gateway log plus plugin hook | S | L |
| 26 | Monthly spend cap | Sidecar | code: no local budget setting | Provider console cap, plus a refusing proxy | M | H |
| 27 | Paid model gets only sanitised text or aggregates | Sidecar | doc: secret-pattern redaction only; middleware fails open | Fail-closed proxy, or a paid profile with no memory or tools | M | H |
| 28 | Failover local/paid with notice | Config | doc: `fallback_providers` carries full history | Point fallback at the proxy, never straight to cloud | S | H |
| 29 | One large model resident; others on demand; report VRAM | Config | test: vLLM holds one model | Ollama loaded-model limit and keep-alive; `nvidia-smi` report | S | M |

## 3. Voice
| # | Requirement | Hermes status | Evidence | How to close the gap | Effort | Risk |
|---|---|---|---|---|---|---|
| 30 | Local speech-to-text | Sidecar | test: faster-whisper | Done on laptop | S | L |
| 31 | Local text-to-speech | Sidecar | test: Kokoro | Done; Hermes surfaces use Piper | S | L |
| 32 | Streaming replies | Config | test | Done | S | L |
| 33 | Sentence-by-sentence speech | Sidecar | code | Reuse in the phone gateway | S | L |
| 34 | Live partial transcription | Sidecar | doc: Hermes live STT is cloud or plugin | Local streaming STT | M | M |
| 35 | Barge-in during playback | Sidecar | code: wake word stops speech only; possible race in `stop()` | VAD with echo cancel, or button on phone | M | M |
| 36 | Barge-in during generation | Sidecar | code: closing the stream interrupts the agent | Run the turn in a thread; close on interrupt | S | L |
| 37 | 1.5 s latency target | Unverified | live metrics, last 13 turns: STT about 1.3 s, then first token median about 7.6 s (max 19 s), plus 0.7 s silence. Currently failing | Trim prompt and tools, thinking off, faster STT, adaptive end-pointing; may need a revised target | L | H |
| 38 | Call maps to a Hermes session | Config | doc: `X-Hermes-Session-Id` | One id per call, set by the gateway | S | M |
| 39 | Hermes's own voice mode in this setup | Config | doc: CLI, TUI, desktop only, not the API | Our voice service replaces it for phone and wake word | S | L |
| 40 | Phone to Assistant over HTTPS | Sidecar | decision | Gateway behind `tailscale serve` | M | H |

## 4. Multi-user identity
| # | Requirement | Hermes status | Evidence | How to close the gap | Effort | Risk |
|---|---|---|---|---|---|---|
| 41 | Identity passes through the API | Sidecar | code: one key per profile, no user field; session-key header is not a security boundary | Gateway authenticates and picks the profile | M | H |
| 42 | Per-person chats and memory | Config | doc: profiles have their own state | One profile per person, never cloned | M | H |
| 43 | Isolation enforced on every query | Sidecar | doc: per directory, not a sandbox | Own user-scoped data layer for notes and vectors | L | H |
| 44 | Tests proving isolation | Sidecar | none | Negative tests through the gateway | M | M |
| 45 | Roles admin / family / friends / guest | Sidecar | code: local install is always owner | Gateway role table | M | H |
| 46 | Per-role tool limits | Config | live: API toolsets restricted | Per-profile toolsets | S | M |
| 47 | Visitor with no history | Sidecar | code: sessions persist | Guest profile, memory off, delete after | S | M |
| 48 | Quotas and revocation | Sidecar | doc: only a global run limit | Gateway | M | M |
| 49 | Speaker handover / visitor session | Sidecar | no concept in Hermes | App button plus gateway switch | M | H |
| 50 | PIN or biometric for admin actions | Sidecar | API key only | Phone biometric, short-lived elevation | M | H |
| 51 | Admin review mode | Sidecar | code: default profile can read others silently | Review only through the gateway; block `profile=` search | M | H |
| 52 | Access log visible to the person | Sidecar | none found | Gateway audit table | M | H |
| 53 | Private by default; explicit sharing scopes | Sidecar | doc: profiles share nothing | Shared-notes MCP; identity injected by the gateway | M | H |
| 54 | Voice recognition, opt-in | Sidecar | code: none found | Embedding model in voice service; test on real voices | L | H |
| 55 | Enrolment passage, notice, consent record, children rule | Sidecar | none | App flow and consent table; children rule still to be asked | M | M |
| 56 | Voiceprints encrypted; delete; re-enrol; no silent refining | Sidecar | none | Encrypted sidecar store | M | H |
| 57 | Low confidence: ask first; unknown = guest | Sidecar | none | Gateway decides before any Hermes call | S | H |
| 58 | Per-person size cap and retention | Sidecar | doc: age pruning only, off by default | Scheduled script per profile | M | M |
| 59 | Friendly recall of past chats | Config | doc: memory and session search; quality with 8B untested | Per-person profile; verify writes | S | M |
| 60 | One courtesy question, avoid sensitive topics, off switch, clearly AI | Skill/MCP | none built in | Persona file and skill; gateway filter | M | M |
| 61 | "What do you remember", correct, forget | Config | doc: memory tool | Full erase is row 69 | S | M |

## 5. Memory and notes
| # | Requirement | Hermes status | Evidence | How to close the gap | Effort | Risk |
|---|---|---|---|---|---|---|
| 62 | Persistent memory and keyword recall | Config | live: enabled, still empty | Run a save-and-recall test | S | L |
| 63 | Local vector RAG, hybrid search | Skill/MCP | doc: keyword only; providers not installed | Own MCP with SQLite and a vector store, CPU embeddings | L | M |
| 64 | Nightly summarise, extract, embed, verify, compress and encrypt, delete | Sidecar | code: retention only hides and prunes | Script-only cron job; delete only after verify | M | H |
| 65 | Scheduler | Config | doc; live: no jobs yet | Hermes cron, `Europe/London` | S | L |
| 66 | Quick notes with tags and time | Skill/MCP | no notes store | `notes` tool in the memory MCP | S | L |
| 67 | Notes per person, private, redacted, forgettable | Sidecar | none | Fixed user id per MCP instance | M | H |
| 68 | Redact secrets before storing | Sidecar | doc: local transcript keeps the original | Gateway redacts input; check memory writes | M | H |
| 69 | "Forget that" erases everywhere | Sidecar | doc: copies in several stores and backups | One forget service that verifies | M | H |
| 70 | Recall after archive | Sidecar | doc: search sees live data only | Index summaries in the vector store | M | M |
| 71 | No audio kept | Unverified | Hermes has an audio cache folder, not inspected | Audit sidecar and cache | S | M |

## 6. Secrets and safety
| # | Requirement | Hermes status | Evidence | How to close the gap | Effort | Risk |
|---|---|---|---|---|---|---|
| 72 | Model cannot see secrets (voice and API) | Config | live: no file or terminal tool | Health check asserts it | S | L |
| 73 | Model cannot see secrets (desktop, cron, CLI) | Config | code: terminal bypasses the read deny list | Remove terminal and code tools there, or sandbox | M | H |
| 74 | Block access to Windows files and programs | Config | live: both open | Fix-first 2 | S | H |
| 75 | Secrets broker; model never gets keys | Sidecar | doc: command source loads env at start; keys are plain files | Per-use broker MCP backed by Windows DPAPI | M | M |
| 76 | Provider keys hidden from child processes | Config | code: env blocklist; files not covered | Keep | S | L |
| 77 | Command approval always on | Config | test: manual; logs show blocks | Deny globs; pin in managed scope | S | M |
| 78 | Approval before posting, calendar, device actions | Skill/MCP | code: `pre_tool_call` can require approval; untrusted MCP prompts | Default-deny plugin; mark own MCP servers untrusted | S | M |
| 79 | Approvals through voice and phone | Sidecar | code: SSE `approval.request` and reply endpoint | Handle in sidecar and gateway; screen confirm; live test | M | H |
| 80 | Model cannot widen its own permissions | Config | doc: terminal could edit config | No terminal on model surfaces; pin settings | S | H |
| 81 | Tool and app allowlists | Config | doc: per-surface toolsets, MCP include | Explicit lists for every surface | S | M |
| 82 | Network and website allowlist | Config | doc: deny list only | Blocklist; firewall or container for a true allowlist | M | M |
| 83 | Audit log of every secret use and action | Skill/MCP | code: no single log; logs rotate away | Append-only redacted JSONL plugin | S | M |
| 84 | Prompt-injection defence for web, receipts, screens | Config | code: wraps `web_*`, `browser_*`, `mcp_*` results | Deliver untrusted text through those tool names | S | M |
| 85 | Injection cannot poison memory or skills | Config | code: write approval off | Turn both on; decide how to review | S | H |
| 86 | Injection cannot leak personal data through search | Sidecar | code: only secret-bearing URLs blocked | No-memory research profile or query screen | M | H |

## 7. Privacy
| # | Requirement | Hermes status | Evidence | How to close the gap | Effort | Risk |
|---|---|---|---|---|---|---|
| 87 | Local by default; cloud features off | Config | live: web search is the exception | Table below | S | H |
| 88 | Flag outbound connections | Config | code, doc | Table below | S | M |

## 8. Production readiness
| # | Requirement | Hermes status | Evidence | How to close the gap | Effort | Risk |
|---|---|---|---|---|---|---|
| 89 | Backup | Config | code: `hermes backup` is unencrypted, includes secrets, omits Assistant files | Wrap it; add Assistant files | S | M |
| 90 | Nightly encrypted backups, off-disk | Sidecar | live: no timer, no `age` | systemd timer, encrypt, prune | M | M |
| 91 | Tested restore | Unverified | never run | Restore drill into a throwaway home | S | H |
| 92 | Health checks | Sidecar | live: HTTP health endpoints only | One script covering every service | S | L |
| 93 | Structured logs with request id | Sidecar | code: plain text | JSON from our services and the audit plugin | M | L |
| 94 | Log rotation and redaction | Config | code: 5 MB x 3; search queries logged verbatim | Raise limits; cover journal logs | S | M |
| 95 | Alerts to phone | Sidecar | messaging excluded | App push, desktop toast or self-hosted ntfy | M | M |
| 96 | Auto-start and restart | Config | live: units and logon tasks | Add ordering and a hang watchdog | S | M |
| 97 | Recovery after a real reboot | Unverified | not confirmed; starts at sign-in | Reboot test | S | M |
| 98 | Power loss and sleep | Config | live: standby may drop the network | No sleep on AC; full sync; BIOS power-on | S | M |
| 99 | Git, CI, secret scan | Sidecar | no repo | Stage 0a (blocked on setup skill) | M | M |
| 100 | Deploy and rollback | Sidecar | doc: update takes a snapshot; no rollback command | Script: backup, update, check, revert | M | M |
| 101 | Rate limits, quotas, concurrency | Sidecar | doc: only max concurrent runs | Gateway limits; lower max runs and turns | M | M |
| 102 | LLM failover, timeouts, retries | Config | doc | Only needed with a paid provider | S | L |
| 103 | Modules, feature flags, kill switches, per-module data | Sidecar | no equivalent for Assistant modules | `features.yaml` and manifests in our folders | M | M |

## 9. Feature catalogue
| # | Requirement | Hermes status | Evidence | How to close the gap | Effort | Risk |
|---|---|---|---|---|---|---|
| C1 | Hermes with a local model; paid optional | Config | test | Rows 18-22 | S | L |
| C2 | Repo setup and hygiene | Sidecar | setup skill not found | Provide the skill or set up by hand | S | M |
| C3 | Private access, logs, health, backups, restart | Sidecar | rows 6, 89-98 | Layers 0 and 5 | M | M |
| C4 | Voice and listening modes | Sidecar | laptop done; phone missing | Rows 8-17, 30-40 | L | H |
| C5 | Routing, cap, failover | Sidecar | rows 18-29 | Gateway and proxy | M | H |
| C6 | Memory, notes, nightly archive | Sidecar | rows 62-70 | Memory MCP and jobs | L | H |
| C7 | Safety layer | Sidecar | rows 72-86 | Config first, then broker and audit | M | H |
| C8 | Per-person data, roles, sharing | Sidecar | rows 41-53 | Identity gateway | L | H |
| C9 | Web research | Config | code: keyless cloud default | Choose a search backend (open question 1) | M | M |
| F1 | Decision models | Sidecar | doc: hooks can block; pre-tool timeouts fail closed | CPU classifier; park until routing works | L | M |
| F2 | Voice recognition, friendly memory | Sidecar | rows 54-61 | Voice service | L | H |
| F3 | Quick notes and voice capture | Skill/MCP | rows 66-67 | Notes MCP and review job | S | L |
| F4 | Google Calendar, least privilege | Skill/MCP | code: bundled skill also asks for Gmail and Drive | Own MCP with calendar-events scope only | M | M |
| F5 | LinkedIn drafts, twice weekly | Skill/MCP | doc: cron has time zones; no LinkedIn tool. Token lasts 60 days; refresh for self-serve apps unclear ([docs](https://learn.microsoft.com/en-us/linkedin/shared/authentication/programmatic-refresh-tokens)) | Skill with source filter, own MCP, phone approval, expiry alert | L | M |
| F6 | Coding help and Claude Code hand-off | Skill/MCP | doc: claude-code skill | Manual brief by default; fixed-argument headless wrapper with approval | M | H |
| F7 | Finance ledger and read-only bank feed | Unverified | [Actual docs](https://actualbudget.org/docs/advanced/bank-sync/enable-banking): experimental, consent up to 90 days; UK banks, free terms, pending and merchant fields not stated. No Hermes integration | Test the link first; CSV fallback; read-only MCP | L | H |
| F8 | Item prices and personal inflation | Skill/MCP | none built in | Import scripts, local OCR, ONS data | M | M |
| F9 | Supermarket offers watcher | Unverified | code: price-monitor skill | Test one public page; check terms | M | H |
| F10 | Android phone control | Unverified | catalog read; candidates not audited | Needs: wireless ADB over Tailscale that survives reboot and Wi-Fi change, one MCP with a device alias, one allowed and one refused app | M | H |
| F11 | Voice recording command | Sidecar | recording in the app recommended; ADB route unverified | Foreground service in the Assistant app | M | M |
| F12 | Phone routines | Unverified | needs a reachable phone | Test with ADB or do it in the app | M | M |
| F13 | Smart-home switches | Unverified | no confirmed local control route for the switch model | Compatibility test first | M | H |
| F14 | Morning briefing | Skill/MCP | code: cron blueprint | Cron plus app fetch for the authenticated admin; spend needs F7 | M | M |
| F15 | Shared family lists | Skill/MCP | todo and kanban show no family access control (not audited) | Own MCP with scopes | M | M |
| F16 | Meal planner | Skill/MCP | none | Skill over F8 and F15 | S | L |
| F17 | Document vault and PDF questions | Sidecar | doc: PDF text only; no OCR; uploads rejected by the API | Local ingest and OCR, encrypted, page citations | L | H |
| F18 | Renewals tracker | Skill/MCP | cron exists | Date table and reminders | M | L |
| F19 | Resume helper | Skill/MCP | no log source | Skill and read-only git MCP | S | L |
| F20 | Mock interviews | Skill/MCP | voice loop exists | Skill; paid feedback only with approval | S | L |
| F21 | Daily standup from git | Skill/MCP | doc: script cron | Pre-run script collects commits | S | L |
| F22 | Read-later digest | Skill/MCP | live: web extract enabled; flow not run | Notes tag and weekly job | S | M |
| F23 | Language practice | Unverified | sidecar is English only | Choose language; test STT, TTS, model | M | M |
| F24 | Server health and alerts | Skill/MCP | none built in | Read-only check tool plus alerts | M | L |
| F25 | Birthday and anniversary reminders | Skill/MCP | doc: annual cron; no push without messaging | Local inbox shown by the app; gift ideas from own notes only | S | L |
| P | Meeting transcription (parked) | Unverified | parked by the spec; not assessed | Keep recordings as ordinary audio files | - | - |

## Cloud and outbound features
| Feature | State | Turn off |
|---|---|---|
| Keyless web search and extract | **On** | `web.keyless_fallback: false`, `web.keyless_rescue: false`; then use SearXNG or drop web |
| Borrowing other tools' logins | **On** | `auth.adopt_external_logins: false` |
| Remote model catalog | On by default | `model_catalog.enabled: false` |
| models.dev registry fetch | On | No off switch found; point `models_dev.url` at a dead loopback URL (untested) |
| Update and plugin update checks | On | `updates.check: false`, `plugins.auto_update_check_hours: 0` |
| Lazy package installs | On | `security.allow_lazy_installs: false` |
| Shared metrics, telemetry export | Off | Keep off |
| Nous Portal, Tool Gateway | Not logged in | Never log in |
| Cloud TTS, STT, realtime voice | Replaced by local | Keep local providers and chained voice mode |
| External memory providers, secret managers | Off | Keep off |
| Debug upload, cloud transfer, `hermes proxy` | Manual | Do not use |

## Community plugins (read only)
Catalog entry and repository front page only; source and maintenance not audited.

| Plugin | Verdict |
|---|---|
| github-copilot | Test later only if wanted |
| calendar-agenda, android-pilot | Copy design ideas, do not install |
| budget-leash, backup-sentinel, hermes-secret-gate | Optional ideas |
| google-workspace, hermes-android, hermes-finance, cortiq-hermes-router, googlehome, hermes-dpapi-secrets | Reject: broad scopes, risky tools, wrong region, data leaves the PC, or will not run in WSL |

## Use Hermes instead of building (drop from the backup plan)
Provider switching, scheduler, session store, command approval, agent loop and tool framework. A Go monolith is not needed: a gateway, a voice service and MCP servers are enough.

## Where the backup plan is better
Hybrid vector memory with nightly archive; an enforced per-user data layer; a secrets broker; one audit log; structured logs; tested restore and deploy rollback.

## Resource budget
Measured figures are in `docs-private/personal.md`. The large model takes most of the GPU memory and speech runs on the CPU. A second speech process for the phone, and any on-demand model, need measuring before adoption.

## Open questions
1. **Web search:** (a) self-hosted SearXNG (recommended), (b) keep keyless cloud search and accept that queries leave, (c) turn web off.
2. **Lock down Ubuntu** (no Windows drives or programs): (a) now (recommended), (b) at the safety layer.
3. **Latency:** (a) aim for first audio under 3 s, then tighten (recommended), (b) keep 1.5 s as a hard gate.
4. **Alerts:** (a) notifications in the Assistant app (recommended), (b) self-hosted ntfy, (c) desktop pop-ups only.
5. **Missing repo setup skill:** (a) set up hooks and layout by hand (recommended), (b) wait until you provide it.
