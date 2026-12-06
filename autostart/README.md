# Auto-start

Starts at Windows **logon** (not before you sign in).

| Piece | Where | What starts it |
|---|---|---|
| llama.cpp model server, Hermes gateway/API, Hermes desktop backend, SearXNG | Ubuntu | systemd user units `assistant-llm`, `assistant-gateway`, `assistant-serve`, `assistant-searxng` (restart on failure) |
| Keeps Ubuntu running | Windows | scheduled task `Assistant WSL keepalive` |
| Laptop voice sidecar | Windows | scheduled task `Assistant voice` -> `start-voice.cmd` |
| Phone gateway (mic stays on the phone) | Windows | scheduled task `Assistant phone gateway` -> `start-phone-gateway.cmd` |
| Encryption service | Ubuntu | system service `assistant-crypto` |
| Key helper (lends the master key) | Windows | scheduled task `Assistant key helper` -> `start-key-helper.cmd` |

Re-install the Ubuntu units: `install-services.sh`.

Turn off (PowerShell):

    Disable-ScheduledTask -TaskName 'Assistant voice'
    Disable-ScheduledTask -TaskName 'Assistant phone gateway'
    Disable-ScheduledTask -TaskName 'Assistant key helper'
    Disable-ScheduledTask -TaskName 'Assistant WSL keepalive'
    wsl -d Ubuntu-24.04 -- systemctl --user disable --now assistant-llm assistant-gateway assistant-serve assistant-searxng

Logs (Ubuntu): `journalctl --user -u assistant-llm -n 50`

