"""Paired devices and one-time pairing codes. Only SHA-256 hashes are stored.

  python devices.py pair            print a one-time code (valid 10 minutes)
  python devices.py list
  python devices.py revoke <id>
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path

CODE_TTL_S = 600
MAX_ATTEMPTS = 5
DEFAULT_DIR = Path(os.path.expanduser("~")) / ".assistant" / "phone"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class DeviceStore:
    def __init__(self, folder: Path = DEFAULT_DIR):
        self.devices_file = folder / "devices.json"
        self.pending_file = folder / "pairing.json"
        self.lock = threading.Lock()

    @staticmethod
    def _read(path: Path, default):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default

    @staticmethod
    def _write(path: Path, data) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    def new_code(self) -> str:
        code = f"{secrets.randbelow(10**8):08d}"
        self._write(self.pending_file, {"hash": _hash(code), "expires": time.time() + CODE_TTL_S, "attempts": 0})
        return code

    def pair(self, code: str, name: str) -> tuple[str, str] | None:
        """Exchange a valid code for (device_id, token). The code works once."""
        with self.lock:
            p = self._read(self.pending_file, None)
            if not p:
                return None
            if time.time() > p["expires"] or p["attempts"] >= MAX_ATTEMPTS:
                self.pending_file.unlink(missing_ok=True)
                return None
            if not hmac.compare_digest(p["hash"], _hash(code)):
                p["attempts"] += 1
                self._write(self.pending_file, p)
                return None
            self.pending_file.unlink(missing_ok=True)
            device_id, token = secrets.token_hex(4), secrets.token_urlsafe(32)
            devices = self._read(self.devices_file, {})
            devices[device_id] = {"name": name[:40], "hash": _hash(token), "created": int(time.time())}
            self._write(self.devices_file, devices)
            return device_id, token

    def check(self, token: str) -> str | None:
        """Return the device id for a live token. Re-read each time so revoking takes effect at once."""
        h = _hash(token)
        for device_id, d in self._read(self.devices_file, {}).items():
            if hmac.compare_digest(d["hash"], h):
                return device_id
        return None

    def list(self) -> dict:
        return self._read(self.devices_file, {})

    def revoke(self, device_id: str) -> bool:
        with self.lock:
            devices = self._read(self.devices_file, {})
            if devices.pop(device_id, None) is None:
                return False
            self._write(self.devices_file, devices)
            return True


def main(argv: list[str]) -> int:
    store = DeviceStore()
    if argv == ["pair"]:
        print(f"Pairing code: {store.new_code()}  (one use, valid 10 minutes)")
    elif argv == ["list"]:
        for device_id, d in store.list().items():
            print(device_id, d["name"], time.strftime("%Y-%m-%d", time.localtime(d["created"])))
    elif len(argv) == 2 and argv[0] == "revoke":
        print("revoked" if store.revoke(argv[1]) else "no such device")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
