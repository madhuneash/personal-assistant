"""Windows side: keeps a channel into Ubuntu and answers each key request with the DPAPI-protected master key.

  python key_helper.py init       create the master key once and show the recovery copy to write down
  python key_helper.py run        answer requests (restarts the channel if Ubuntu restarts)
  python key_helper.py check      type the paper copy to confirm it matches; changes nothing
  python key_helper.py restore    type the paper copy to rebuild the master key file
"""
from __future__ import annotations

import ctypes
import getpass
import hmac
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sidecars" / "laptop-voice"))
from voiceid import _dpapi  # noqa: E402

MASTER = Path(os.path.expanduser("~")) / ".assistant" / "keys" / "master.bin"
BRIDGE = ["wsl.exe", "-d", "Ubuntu-24.04", "-u", "assistantcrypto", "--cd", "/", "--exec",
          "python3", "/opt/assistant-crypto/crypto_service.py", "bridge"]


def init(path: Path = MASTER) -> bytes:
    if path.exists():
        raise SystemExit(f"{path} already exists. Deleting it makes all encrypted data unreadable.")
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    path.write_bytes(_dpapi("CryptProtectData", key))
    return key


def parse_recovery(text: str) -> bytes:
    """The key as written on paper: 64 characters 0-9 a-f, spaces and capitals ignored."""
    cleaned = "".join(text.split()).lower().replace("-", "")
    if len(cleaned) != 64 or any(c not in "0123456789abcdef" for c in cleaned):
        raise ValueError(f"a recovery key is 64 characters, 0-9 and a-f; this has {len(cleaned)} usable ones")
    return bytes.fromhex(cleaned)


def matches(text: str, path: Path = MASTER) -> bool:
    """Does the paper copy equal the stored master key? Changes nothing."""
    return hmac.compare_digest(parse_recovery(text), _dpapi("CryptUnprotectData", path.read_bytes()))


def restore(text: str, path: Path = MASTER) -> Path | None:
    """Rebuild master.bin from the paper copy. An existing file is kept aside; its new name is returned."""
    key = parse_recovery(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = None
    if path.exists():
        kept = path.with_name(f"{path.name}.replaced-{time.strftime('%Y%m%d-%H%M%S')}")
        os.replace(path, kept)
    path.write_bytes(_dpapi("CryptProtectData", key))
    return kept


def only_one(name: str = r"Local\AssistantKeyHelper"):
    """Two helpers would keep taking the channel from each other."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, False, name)
    return handle if handle and ctypes.get_last_error() != 183 else None  # 183: already exists


def answer(command: list, path: Path) -> int:
    """Serve one channel until it closes. The key is unprotected for each request only."""
    channel = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        for line in channel.stdout:
            if line.strip() != b"NEED":
                continue
            channel.stdin.write(_dpapi("CryptUnprotectData", path.read_bytes()).hex().encode() + b"\n")
            channel.stdin.flush()
    finally:
        channel.kill()
    return channel.wait()


def main(argv: list) -> int:
    if argv == ["init"]:
        key = init()
        print("Master key created. Write this recovery key on paper and keep it offline:\n")
        print("  " + " ".join(key.hex()[i:i + 8] for i in range(0, 64, 8)))
        print("\nIt is not shown again. Close this window when you have written it down.")
        return 0
    if argv in (["check"], ["restore"]):
        text = getpass.getpass("Type the recovery key (it is not shown as you type): ")
        try:
            if argv == ["check"]:
                ok = matches(text)
                print("MATCHES: your written copy is correct." if ok else "DOES NOT MATCH. Check it against the paper.")
                return 0 if ok else 1
            if MASTER.exists() and input("A master key already exists. Type replace to continue: ") != "replace":
                print("Nothing changed.")
                return 1
            kept = restore(text)
        except ValueError as e:
            print(e)
            return 1
        print("Master key restored." + (f" The old file was kept as {kept.name}." if kept else ""))
        return 0
    if argv == ["run"]:
        lock = only_one()  # held until this process exits
        if lock is None:
            raise SystemExit("the key helper is already running")
        if not MASTER.exists():
            raise SystemExit("run `init` first")
        while True:
            answer(BRIDGE, MASTER)
            time.sleep(10)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
