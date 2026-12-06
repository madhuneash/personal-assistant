"""The owner's chat password: typed chat counts as the owner only after it, once per app session.

Only an Argon2id hash is stored (in the owner's user folder); the password itself is never written or logged.

  python textlock.py set      choose or change the password (typed twice, not shown)
  python textlock.py clear    remove it: then nobody's typed chat reaches private data
"""
from __future__ import annotations

import getpass
import os
import secrets
import sys
import threading
import time
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

DEFAULT_FILE = Path(os.path.expanduser("~")) / ".assistant" / "keys" / "assistant-chat-password.argon2"
MIN_LENGTH = 8
SESSION_S = 12 * 3600  # an unlocked app session lasts at most this long
MAX_FAILS = 5  # wrong passwords in a row from one phone before it has to wait
LOCKOUT_S = 15 * 60

_hasher = PasswordHasher()  # Argon2id, 64 MiB, 3 passes


def set_password(password: str, path: Path = DEFAULT_FILE) -> None:
    if len(password) < MIN_LENGTH:
        raise ValueError(f"use at least {MIN_LENGTH} characters")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(_hasher.hash(password), encoding="ascii")
    os.replace(tmp, path)


class TextLock:
    """Checks the password and hands out session keys that live in memory only."""

    def __init__(self, path: Path = DEFAULT_FILE, clock=time.monotonic):
        self.path, self.clock = path, clock
        self.sessions: dict[str, tuple[str, float]] = {}  # key -> (device_id, expires)
        self.fails: dict[str, tuple[int, float]] = {}  # device_id -> (count, blocked until)
        self.lock = threading.Lock()

    @property
    def is_set(self) -> bool:
        return self.path.exists()

    def unlock(self, device_id: str, password: str) -> tuple[str | None, str]:
        """(session key, "") when right; (None, what to tell the person) otherwise."""
        now = self.clock()
        with self.lock:
            count, until = self.fails.get(device_id, (0, 0.0))
            if now < until:
                return None, f"Too many wrong tries. Wait {int((until - now) // 60) + 1} minutes."
        try:
            stored = self.path.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            return None, "No chat password is set on the PC yet."
        try:
            ok = _hasher.verify(stored, password)
        except (VerificationError, InvalidHashError):
            ok = False
        with self.lock:
            if not ok:
                count += 1
                self.fails[device_id] = (0, now + LOCKOUT_S) if count >= MAX_FAILS else (count, 0.0)
                return None, "That password is not right."
            self.fails.pop(device_id, None)
            key = secrets.token_urlsafe(32)
            self.sessions[key] = (device_id, now + SESSION_S)
            return key, ""

    def check(self, device_id: str, key: str | None) -> bool:
        if not key:
            return False
        with self.lock:
            found = self.sessions.get(key)
            if not found:
                return False
            owner, expires = found
            if self.clock() > expires:
                del self.sessions[key]
                return False
            return secrets.compare_digest(owner, device_id)

    def end(self, key: str | None) -> None:
        with self.lock:
            self.sessions.pop(key or "", None)


def main(argv: list[str]) -> int:
    if argv == ["set"]:
        first = getpass.getpass("New chat password (not shown): ")
        if getpass.getpass("Type it again: ") != first:
            print("They did not match. Nothing changed.")
            return 1
        try:
            set_password(first)
        except ValueError as e:
            print(f"Not saved: {e}.")
            return 1
        print(f"Saved (Argon2id hash only) in {DEFAULT_FILE}. Restart the phone gateway to be safe.")
        return 0
    if argv == ["clear"]:
        DEFAULT_FILE.unlink(missing_ok=True)
        print("Removed. Typed chat now always gets the guest model.")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
