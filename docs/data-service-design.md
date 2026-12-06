# Per-person data service: design (for review, not built)

Scope: family and friends, at most 10-20 people. Gap-analysis rows 41-70 depend on this.

## Decisions taken
- SQLite with SQLCipher; one database file. No separate NoSQL or graph store.
- Details are saved **without asking each time**.
- The security measures below stay.

## Saving without asking: the rules that replace the prompt
- **One agreement per person**, at enrolment, saying that Assistant saves details they mention. No agreement: nothing saved.
- Only things a person says about **themselves**. Facts about other people are not stored on their profile.
- **Never saved:** passwords, PINs, bank or card numbers, government ID numbers.
- **Not saved unless they say "remember this":** health, religion, politics, sexuality, money trouble, family conflict.
- Every saved item records its source and date. "What do you know about me?", "correct that" and "forget that" always work.
- A short notice after saving ("Noted your birthday.") can be switched off per person.
- No children.

## Shape
The assistant (on Hermes) -> MCP tools -> data service -> encrypted database (encryption service beside it)

- The data service runs in Ubuntu beside Hermes and is reachable only from this PC.
- The gateway (not the model) states whose session it is. No MCP tool accepts a user ID.
- Tools are narrow: `get_attribute`, `set_attribute`, `list_mine`, `correct`, `forget`. No free-form queries.
- Visitors without a profile get no tools.

## Tables
| Table | Columns |
|---|---|
| `users` | id (random, primary key), role, display_name, created |
| `attributes` | user_id, name, value (encrypted), sensitivity, source, created, updated, expires |
| `relationships` | user_id, relation, other_user_id or label (encrypted) |
| `voiceprints` | user_id, print (encrypted), created |
| `consents` | user_id, what, when, how, withdrawn |
| `access_log` | when, actor, subject user_id, action, field name (never the value) |

Every query is filtered by user_id in one data-access layer. Tests must show one person cannot read another's data.

## Encryption service
One small service does all encryption, now and for later features. It never hands out a key.

Assistant -> MCP tool -> data service -> encryption service

- Only the data service (and later named services) may call it, checked by Linux account. The agent and model never call it.
- Runs as its own Linux user, so Hermes cannot swap or alter it.
- Operations: `encrypt`, `decrypt`, `delete_user_key`, `rotate`. Each call states a purpose, which is checked.
- A separate key per person. Each encrypted value is bound to its person and field.
- Uses a standard, maintained cryptography library.

### Key handling
- A Windows helper keeps a channel open into Ubuntu (Ubuntu cannot call Windows). The service asks for the key up that channel only when an operation needs it.
- The key is held until the operation completes, with a 30 s hard limit. A new operation fetches it again. A batch (such as "show everything about me") fetches once.
- The database is open only while the key is held. Added delay must be measured before this is final.
- The master key is protected by Windows (DPAPI). The owner keeps a recovery copy offline.
- If the helper is not running, nothing can be decrypted and Assistant says so.

## Voiceprints
They stay **encrypted**: they identify a person (biometric data) and cannot be changed like a password. They have their own key, are decrypted once when the voice program starts, held in memory, and never returned or shown to the model. Today they are DPAPI-protected on Windows, where matching runs.

## Phone proof of identity (signed challenge)
- At pairing the phone creates a private key in Android's secure hardware (iOS: Secure Enclave). The PC stores the public key.
- Connections: the PC sends a random value, the phone signs it. The access token alone is not enough.
- Sensitive actions: a second key that needs fingerprint or PIN. Each signature covers one action and expires within two minutes.
- A lost phone is removed on the PC.
- The gateway accepts the confirmation only from the phone, never from the model saying it happened.
- Mutual TLS was not chosen: the current Tailscale HTTPS proxy is believed to end TLS itself (not verified).
- Limit: an unlocked, paired phone can still make ordinary requests.

## When data is decrypted
| Scenario | Who triggers | Decrypted | Protection |
|---|---|---|---|
| Greeting by name | Recognised voice | Display name | Sure match only |
| Voice recognition | Voice program start | Voiceprints | Stays in matching code |
| Everyday personalisation | That person | Preferences, birthday | Own records only |
| Contact details | That person | Phone, email, address | Fingerprint or PIN |
| Sensitive remembered items | That person | Health and similar | Fingerprint or PIN; never in greetings or small talk |
| View or correct my data | That person | Own values | Fingerprint or PIN; shown on screen, not read aloud |
| Admin review | Owner | Another person's values | Fingerprint or PIN; logged and visible to that person |
| Birthday reminders | Scheduled job | Dates shared for reminders | Job identity limited to that field |
| Key rotation, restore | Owner | Everything | By hand; offline recovery key for restore |

Saving only encrypts. "Forget me" deletes the person's key. Backups copy data still encrypted.

**Contact and sensitive values are shown on the phone screen directly and never given to the model**, so they do not end up in conversation history in plain text. Until fingerprint confirmation exists, they are unavailable by voice.

## Access
- A recognised voice reaches only low-risk items (name, preferences, birthday).
- The admin can review others' data only in a review mode that is logged and visible to that person.

## Ease of use
- A phone screen to view, edit and delete (later; voice commands first).
- Items not re-confirmed expire (default period to be chosen).

## Operations
- Nightly encrypted backup from the first day, with a restore test.
- The current voiceprint file is migrated, then deleted.

## Build order
1. Key hand-over from Windows to Ubuntu (proved with a throwaway key, see below).
2. Encryption service under its own Linux user, with the Windows helper; measure the delay.
3. Phone signed challenge and fingerprint confirmation.
4. Database, data-access layer, isolation tests.
5. MCP tools bound to the session user.
6. Voiceprint migration and enrolment consent.
7. Automatic saving with the rules above.
8. Backup and restore test.

## Needs an install (asked before doing it)
SQLCipher bindings and a cryptography library for Python, and the MCP library, if Hermes does not already provide it.

## Open
- Retention period for items not re-confirmed.
- How automatic extraction behaves with the local model: it can mishear or invent. Test on sample sentences before switching it on.

## Key hand-over: tested (services/data-service/handover_test.py, throwaway key)
Passed 8 of 8: Windows-protected key piped to Ubuntu, held only in memory, owner-only socket, second key refused, memory not readable by the same user, nothing written to disk there.

Not covered:
- Another program running as the same Linux user could replace the socket or the service code and capture the key. Planned: its own Linux user (needs the owner's password once).
- After Ubuntu restarts, Windows must send the key again; needs a retry step in auto-start.

## Built so far, and one change to the design
- Encryption service, Windows key helper and installer in `services/data-service/`. Installed as `assistant-crypto`; install checks 7/7 passed (throwaway key). Unit tests 6/6 and end-to-end 6/6 with a throwaway key; key fetch plus decrypt took 0.7 ms median.
- **Change:** a service that never hands out keys cannot open an SQLCipher database for another service. So the database is plain SQLite and **every personal value is encrypted through this service**. Ids, field names, sensitivity and dates stay readable in the file.
- "Forget" removes the person's key from the live key file. Old copies of that file still hold it, so key-file backups must expire quickly.
- Built: helper auto-start (task `Assistant key helper`), recovery `check` and `restore` commands (4/4 tests, throwaway keys). Not built: key rotation.
- Data layer (`services/data-service/store.py`) installed for `assistantdata`: isolation tests 8/8, live check 6/6. Not connected to Assistant. Not built: relationships table (use attributes for now), voiceprint migration, expiry of old details, a running service or MCP tools, backups.
