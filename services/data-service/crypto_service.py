#!/usr/bin/env python3
"""The encryption service (Ubuntu). Two Unix sockets, no network.

  ops.sock  callers listed in the policy file (checked by the kernel's peer user id)
  key.sock  only this service's own account: the Windows key helper connects here through `bridge`

One JSON object per line. The master key is requested from the helper for each operation and not kept.

  crypto_service.py serve | bridge
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import socket
import struct
import sys
import threading
import time
from pathlib import Path

from crypto_core import Refused, Vault

RUN = Path(os.environ.get("ASSISTANT_CRYPTO_RUN", "/run/assistant-crypto"))
STATE = Path(os.environ.get("ASSISTANT_CRYPTO_STATE", "/var/lib/assistant-crypto"))
POLICY = Path(os.environ.get("ASSISTANT_CRYPTO_POLICY", "/etc/assistant-crypto/policy.json"))
KEY_WAIT_S = 30  # hard limit for the helper to answer
MAX_LINE = 1_000_000


def peer_uid(conn: socket.socket) -> int:
    return struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


def listen(path: Path, mode: int) -> socket.socket:
    path.unlink(missing_ok=True)
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(path))
    os.chmod(path, mode)
    s.listen(8)
    return s


class KeyChannel:
    """The single connection from the Windows helper."""

    def __init__(self):
        self.stream = None
        self.conn = None
        self.lock = threading.Lock()

    def attach(self, conn: socket.socket) -> None:
        with self.lock:
            if self.conn:
                self.conn.close()
            conn.settimeout(KEY_WAIT_S)
            self.conn, self.stream = conn, conn.makefile("rwb")

    def borrow(self) -> bytearray:
        with self.lock:
            if not self.stream:
                raise Refused("the key helper is not connected")
            try:
                self.stream.write(b"NEED\n")
                self.stream.flush()
                key = bytearray(bytes.fromhex(self.stream.readline(200).decode().strip()))
            except (OSError, ValueError):
                key = bytearray()
            if len(key) != 32:
                self.conn.close()
                self.conn = self.stream = None
                raise Refused("the key helper did not answer")
            return key


def handle(vault: Vault, request: dict) -> dict:
    op = request.get("op")
    if op in ("encrypt", "decrypt"):
        items = [(str(i["user"]), str(i["field"]), base64.b64decode(i["data"])) for i in request["items"]]
        out = vault.encrypt(items) if op == "encrypt" else vault.decrypt(str(request.get("purpose")), items)
        return {"ok": True, "items": [base64.b64encode(v).decode() for v in out]}
    if op == "delete_user_key":
        return {"ok": True, "deleted": vault.delete_user_key(str(request["user"]))}
    raise Refused("unknown operation")


def log(uid: int, request: dict, ok: bool) -> None:
    """Who, what and for which person and field. Never a value."""
    entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "uid": uid, "op": request.get("op"),
             "purpose": request.get("purpose"), "ok": ok,
             "items": [[i.get("user"), i.get("field")] for i in request.get("items", [])]}
    if request.get("user"):
        entry["user"] = request["user"]
    with (STATE / "access.log").open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def serve_client(vault: Vault, conn: socket.socket, allowed: set) -> None:
    with conn:
        uid = peer_uid(conn)
        if uid not in allowed:
            conn.sendall(b'{"ok": false, "error": "this account may not call the service"}\n')
            return
        conn.settimeout(60)
        for line in conn.makefile("rb"):
            request: dict = {}
            try:
                if len(line) > MAX_LINE:
                    raise Refused("request too large")
                request = json.loads(line)
                reply = handle(vault, request)
            except Refused as e:
                reply = {"ok": False, "error": str(e)}
            except Exception as e:  # never echo request content back
                reply = {"ok": False, "error": f"bad request ({type(e).__name__})"}
            log(uid, request if isinstance(request, dict) else {}, reply["ok"])
            conn.sendall(json.dumps(reply).encode() + b"\n")


def serve() -> None:
    ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # not dumpable
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    allowed = {int(u) for u in policy["caller_uids"]}
    channel = KeyChannel()
    vault = Vault(STATE / "user-keys.json", channel.borrow, policy["purposes"])
    keys, ops = listen(RUN / "key.sock", 0o600), listen(RUN / "ops.sock", 0o666)

    def accept_helper():
        while True:
            conn, _ = keys.accept()
            if peer_uid(conn) == os.getuid():
                channel.attach(conn)
            else:
                conn.close()

    threading.Thread(target=accept_helper, daemon=True).start()
    print("ready", flush=True)
    while True:
        conn, _ = ops.accept()
        threading.Thread(target=serve_client, args=(vault, conn, allowed), daemon=True).start()


def bridge() -> None:
    """Relay between the Windows helper (stdin/stdout) and key.sock."""
    s = socket.socket(socket.AF_UNIX)
    s.connect(str(RUN / "key.sock"))

    def up():
        while data := sys.stdin.buffer.readline():
            s.sendall(data)
        os._exit(0)

    threading.Thread(target=up, daemon=True).start()
    while data := s.recv(256):
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    {"serve": serve, "bridge": bridge}[sys.argv[1]]()
