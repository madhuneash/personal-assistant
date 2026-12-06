"""Can Windows hand a database key to a process in Ubuntu without writing it to disk there?

Uses a throwaway key. Windows: key protected with DPAPI -> unprotected -> piped to wsl.exe stdin (never in
arguments). Ubuntu: a receiver holds it in memory, behind an owner-only Unix socket, and only ever answers
with an HMAC, so the key can be checked but not read back. Prints PASS/FAIL lines, never the key.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sidecars" / "laptop-voice"))
from voiceid import _dpapi  # noqa: E402

WSL = ["wsl.exe", "-d", "Ubuntu-24.04", "--exec", "python3", "-c"]

RECEIVER = r"""
import ctypes, hashlib, hmac, os, socket
ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)          # not dumpable: same-user processes cannot read this memory
path = os.environ.get("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid()) + "/assistant-key-test.sock"
if os.path.exists(path): os.unlink(path)
os.umask(0o077)
s = socket.socket(socket.AF_UNIX); s.bind(path); s.listen(1); s.settimeout(60)
print("ready", os.getpid(), oct(os.stat(path).st_mode & 0o777), flush=True)
key = None
while True:
    c, _ = s.accept()
    data = c.makefile("rb").read()
    verb, body = data[:1], data[1:]
    if verb == b"K" and key is None and len(body) == 32: key = body; c.sendall(b"ok")
    elif verb == b"H" and key: c.sendall(hmac.new(key, body, hashlib.sha256).digest())
    elif verb == b"Q": c.sendall(b"bye"); c.close(); break
    else: c.sendall(b"no")
    c.close()
os.unlink(path)
"""

CLIENT = r"""
import os, socket, sys
path = os.environ.get("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid()) + "/assistant-key-test.sock"
c = socket.socket(socket.AF_UNIX); c.connect(path)
c.sendall(sys.stdin.buffer.read()); c.shutdown(socket.SHUT_WR)
sys.stdout.buffer.write(c.recv(64))
"""

PROBE = r"""
import subprocess, sys
pid = sys.argv[1]
try:
    open("/proc/%s/mem" % pid, "rb").close(); print("memory readable")
except OSError:
    print("memory refused")
print(subprocess.run(["findmnt", "-no", "FSTYPE", "--target", "/run/user/1000"], capture_output=True, text=True).stdout.strip())
"""


def send(message: bytes) -> bytes:
    return subprocess.run(WSL + [CLIENT], input=message, capture_output=True, timeout=60).stdout


def check(label: str, ok: bool) -> bool:
    print(f"{'PASS' if ok else 'FAIL'}  {label}")
    return ok


def main() -> int:
    key = secrets.token_bytes(32)
    with tempfile.TemporaryDirectory() as folder:
        protected = Path(folder) / "master.bin"
        protected.write_bytes(_dpapi("CryptProtectData", key))
        results = [check("key is not readable in the Windows file", key not in protected.read_bytes())]
        unlocked = _dpapi("CryptUnprotectData", protected.read_bytes())
    receiver = subprocess.Popen(WSL + [RECEIVER], stdout=subprocess.PIPE, text=True)
    try:
        ready, pid, mode = receiver.stdout.readline().split()
        results.append(check("socket is for the owner only", ready == "ready" and mode in ("0o700", "0o600")))
        results.append(check("key delivered through stdin", send(b"K" + unlocked) == b"ok"))
        nonce = secrets.token_bytes(16)
        results.append(check("Ubuntu holds the same key",
                             send(b"H" + nonce) == hmac.new(key, nonce, hashlib.sha256).digest()))
        results.append(check("a second key is refused", send(b"K" + secrets.token_bytes(32)) == b"no"))
        probe = subprocess.run(WSL + [PROBE, pid], capture_output=True, text=True, timeout=60).stdout.split("\n")
        results.append(check("another process of the same user cannot read its memory", probe[0] == "memory refused"))
        results.append(check("socket lives in memory (tmpfs), not on disk", probe[1] == "tmpfs"))
        send(b"Q")
        receiver.wait(timeout=30)
        results.append(check("receiver stopped and the key is gone with it", receiver.returncode == 0))
    finally:
        if receiver.poll() is None:
            receiver.kill()
    print(f"{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
