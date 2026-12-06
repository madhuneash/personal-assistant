"""Check the installed service, using a throwaway master key and removing the test entry afterwards."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from key_helper import BRIDGE, answer, init  # noqa: E402

CLIENT = """
import base64, json, socket
s = socket.socket(socket.AF_UNIX); s.connect("/run/assistant-crypto/ops.sock"); f = s.makefile("rwb")
def call(**r):
    f.write(json.dumps(r).encode() + b"\\n"); f.flush(); return json.loads(f.readline())
item = {"user": "install-check", "field": "dob", "data": base64.b64encode(b"x").decode()}
enc = call(op="encrypt", items=[item])
out = {"enc": enc}
if enc.get("ok"):
    dec = call(op="decrypt", purpose="self", items=[dict(item, data=enc["items"][0])])
    out["dec"] = dec.get("ok") and base64.b64decode(dec["items"][0]) == b"x"
    out["deleted"] = call(op="delete_user_key", user="install-check").get("deleted")
print(json.dumps(out))
"""


def wsl(user: str, *args: str) -> subprocess.CompletedProcess:
    base = ["wsl.exe", "-d", "Ubuntu-24.04"] + (["-u", user] if user else []) + ["--exec"]
    return subprocess.run(base + list(args), capture_output=True, text=True, timeout=120)


def check(label: str, ok: bool) -> bool:
    print(f"{'PASS' if ok else 'FAIL'}  {label}")
    return ok


def main() -> int:
    normal = wsl("", "python3", "-c", CLIENT).stdout
    results = [
        check("Hermes's Linux account is refused", "may not call" in normal),
        check("Hermes's account cannot alter the code",
              wsl("", "test", "-w", "/opt/assistant-crypto/crypto_service.py").returncode != 0
              and wsl("", "test", "-w", "/opt/assistant-crypto").returncode != 0),
        check("Hermes's account cannot read the key files", wsl("", "ls", "/var/lib/assistant-crypto").returncode != 0),
        check("Hermes's account cannot join the key channel",
              wsl("", "python3", "-c", "import socket; socket.socket(socket.AF_UNIX).connect('/run/assistant-crypto/key.sock')")
              .returncode != 0),
        check("service runs as its own account",
              wsl("", "systemctl", "show", "assistant-crypto", "-p", "User", "--value").stdout.strip() == "assistantcrypto"),
    ]
    with tempfile.TemporaryDirectory() as folder:
        master = Path(folder) / "master.bin"
        init(master)
        threading.Thread(target=answer, args=(BRIDGE, master), daemon=True).start()
        time.sleep(2)
        out = json.loads(wsl("assistantdata", "python3", "-c", CLIENT).stdout or "{}")
    results.append(check("allowed caller can encrypt and decrypt", bool(out.get("dec"))))
    results.append(check("test entry removed again",
                         wsl("root", "cat", "/var/lib/assistant-crypto/user-keys.json").stdout.strip() == "{}"))
    print(f"{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
