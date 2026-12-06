"""Install the encryption service in Ubuntu. Run on Windows.

  python install_service.py             show what would happen; changes nothing
  python install_service.py --apply     do it
  python install_service.py --remove    stop and remove the service and code (keeps wrapped keys and accounts)

Runs its commands as Ubuntu's root through `wsl -u root`, which Windows allows the owner without a password.
Files are streamed straight from this folder, so no other Ubuntu account can alter them on the way.
No downloads: it uses Ubuntu's own python3 and python3-cryptography.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WSL = ["wsl.exe", "-d", "Ubuntu-24.04", "-u", "root", "--exec"]
FILES = ("crypto_core.py", "crypto_service.py")
PURPOSES = {"self": ["*"], "admin_review": ["*"], "reminder": ["dob"]}

UNIT = """[Unit]
Description=Assistant encryption service (Unix sockets only)

[Service]
User=assistantcrypto
Group=assistantcrypto
ExecStart=/usr/bin/python3 -I -c "import sys; sys.path.insert(0, '/opt/assistant-crypto'); import crypto_service; crypto_service.serve()"
RuntimeDirectory=assistant-crypto
RuntimeDirectoryMode=0755
StateDirectory=assistant-crypto
StateDirectoryMode=0700
Restart=on-failure
RestartSec=5
NoNewPrivileges=yes
PrivateNetwork=yes
PrivateTmp=yes
ProtectHome=yes
ProtectSystem=strict

[Install]
WantedBy=multi-user.target
"""


def run(args: list, data: bytes | None = None, check: bool = True) -> str:
    done = subprocess.run(WSL + args, input=data, capture_output=True, timeout=120)
    if check and done.returncode:
        raise SystemExit(f"failed: {' '.join(args)}\n{done.stderr.decode(errors='replace')[:400]}")
    return done.stdout.decode(errors="replace").strip()


def put(path: str, data: bytes) -> None:
    run(["tee", path], data)
    run(["chown", "root:root", path])
    run(["chmod", "644", path])


def plan() -> None:
    print("""This would, inside Ubuntu:
  1. create two accounts that cannot log in: assistantcrypto (the service) and assistantdata (its only caller)
  2. copy crypto_core.py and crypto_service.py to /opt/assistant-crypto (owned by root, read-only to others)
  3. write /etc/assistant-crypto/policy.json (who may call, and which fields each purpose may read)
  4. add and start the system service assistant-crypto (no network, no access to home folders)
It does not create the master key and does not touch Hermes.""")


def apply() -> None:
    for account in ("assistantcrypto", "assistantdata"):
        if not run(["getent", "passwd", account], check=False):
            run(["/usr/sbin/useradd", "--system", "--no-create-home", "--shell", "/usr/sbin/nologin", account])
    run(["mkdir", "-p", "/opt/assistant-crypto", "/etc/assistant-crypto"])
    for name in FILES:
        put(f"/opt/assistant-crypto/{name}", (HERE / name).read_bytes().replace(b"\r\n", b"\n"))
    policy = {"caller_uids": [int(run(["id", "-u", "assistantdata"]))], "purposes": PURPOSES}
    put("/etc/assistant-crypto/policy.json", json.dumps(policy, indent=2).encode())
    put("/etc/systemd/system/assistant-crypto.service", UNIT.encode())
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable", "assistant-crypto"])
    run(["systemctl", "restart", "assistant-crypto"])
    print("service:", run(["systemctl", "is-active", "assistant-crypto"], check=False))


def remove() -> None:
    run(["systemctl", "disable", "--now", "assistant-crypto"], check=False)
    run(["rm", "-f", "/etc/systemd/system/assistant-crypto.service"])
    run(["rm", "-rf", "/opt/assistant-crypto", "/etc/assistant-crypto"])
    run(["systemctl", "daemon-reload"])
    print("removed; /var/lib/assistant-crypto (wrapped keys) and the two accounts are kept")


if __name__ == "__main__":
    {(): plan, ("--apply",): apply, ("--remove",): remove}.get(tuple(sys.argv[1:]), lambda: print(__doc__))()
