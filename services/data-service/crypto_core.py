"""Envelope encryption for personal values. Never returns a key.

master key (held by Windows, borrowed for one operation) wraps one random key per person;
that person's key encrypts their values, bound to (person, field) so a value cannot be moved elsewhere.
"""
from __future__ import annotations

import base64
import json
import os
import threading
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VERSION = b"\x01"


class Refused(Exception):
    pass


def _seal(key: bytes, plain: bytes, context: list) -> bytes:
    nonce = os.urandom(12)
    return VERSION + nonce + AESGCM(key).encrypt(nonce, plain, json.dumps(context).encode())


def _open(key: bytes, blob: bytes, context: list) -> bytes:
    if blob[:1] != VERSION:
        raise Refused("unknown format")
    try:
        return AESGCM(key).decrypt(blob[1:13], blob[13:], json.dumps(context).encode())
    except InvalidTag:
        raise Refused("wrong key, person or field, or the data was altered") from None


class Vault:
    """`borrow_master()` returns a fresh bytearray of 32 bytes; it is wiped after each operation.

    `policy` maps purpose -> list of field names it may decrypt, or ["*"] for any field.
    """

    def __init__(self, keyfile: Path, borrow_master, policy: dict):
        self.keyfile, self.borrow_master, self.policy = keyfile, borrow_master, policy
        self.lock = threading.Lock()

    def _wrapped(self) -> dict:
        try:
            return json.loads(self.keyfile.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def _save(self, wrapped: dict) -> None:
        tmp = self.keyfile.with_suffix(".tmp")
        tmp.write_text(json.dumps(wrapped), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.keyfile)

    def _user_key(self, master: bytearray, user: str, create: bool) -> bytes:
        wrapped = self._wrapped()
        if user in wrapped:
            return _open(bytes(master), base64.b64decode(wrapped[user]), ["user-key", user])
        if not create:
            raise Refused("no key for this person")
        # Check the master key opens an existing entry first, so a wrong master cannot split the key file.
        for other, blob in list(wrapped.items())[:1]:
            _open(bytes(master), base64.b64decode(blob), ["user-key", other])
        key = os.urandom(32)
        wrapped[user] = base64.b64encode(_seal(bytes(master), key, ["user-key", user])).decode()
        self._save(wrapped)
        return key

    def _run(self, items: list, create: bool, work) -> list:
        """One borrow of the master key serves a whole batch of (user, field, value)."""
        with self.lock:
            master = self.borrow_master()
            try:
                if len(master) != 32:
                    raise Refused("no key available")
                keys: dict = {}
                out = []
                for user, field, value in items:
                    if user not in keys:
                        keys[user] = self._user_key(master, user, create)
                    out.append(work(keys[user], [user, field], value))
                return out
            finally:
                master[:] = bytes(len(master))

    def encrypt(self, items: list) -> list:
        return self._run(items, True, lambda key, ctx, value: _seal(key, value, ctx))

    def decrypt(self, purpose: str, items: list) -> list:
        allowed = self.policy.get(purpose, [])
        for _, field, _ in items:  # refuse before the key is even borrowed
            if "*" not in allowed and field not in allowed:
                raise Refused(f"purpose '{purpose}' may not read '{field}'")
        return self._run(items, False, lambda key, ctx, blob: _open(key, blob, ctx))

    def delete_user_key(self, user: str) -> bool:
        with self.lock:
            wrapped = self._wrapped()
            if wrapped.pop(user, None) is None:
                return False
            self._save(wrapped)
            return True
