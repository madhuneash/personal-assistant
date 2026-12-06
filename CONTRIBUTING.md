# Contributing

[← Back to README](README.md)

Bug reports, ideas and pull requests are all welcome.

## Reporting a bug or suggesting something

Open an [issue](../../issues/new/choose) and pick **Bug report** or **Suggestion**. For a bug, say which
part it is in and what you run it on. Before you paste logs, remove anything personal: names, what you
said to the assistant, keys, tokens, addresses and Tailscale names. Never attach voice recordings.

A security problem (a way round voice recognition, the chat password or the data service, say) should
not go in a public issue. Use GitHub's **Report a vulnerability** on the Security tab instead.

## Ground rules for changes

1. **Local only.** No cloud services, analytics or new network calls. Anything that must go online has to
   be optional and send the least it can.
2. **Private data stays behind the owner's voice.** Only a sure voice match with the enrolled owner may
   reach memory, notes, the calendar or the data service. When unsure, fail closed.
3. **Tests come with the change.** Each component keeps its tests in `tests/` (the phone app in
   `apps/phone/test/`). Use invented data only.

## Before you open a pull request

```powershell
.\scripts\run-tests.ps1
```

If you keep a private word list in `docs-private/denylist.txt`, also run
`bash scripts/check-private-data.sh`. Turn on the secrets hook once with
`git config core.hooksPath .githooks`.
