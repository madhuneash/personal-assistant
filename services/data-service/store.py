"""Per-person data: plain SQLite, every personal value encrypted by the assistant-crypto service.

All access goes through a Session bound to one signed-in person. No Session method takes another
person's id, except `review`, which only a verified admin can use and which the person can see.
`verified` means the gateway checked a fingerprint or PIN signature; the model can never set it.

Readable in the database file: ids, field names, sensitivity, dates. Everything else is encrypted.
"""
from __future__ import annotations

import base64
import json
import re
import socket
import sqlite3
import time
import uuid

LOW, CONTACT, SPECIAL = "low", "contact", "special"
LOW_FIELDS = {"name", "nickname", "dob", "language", "city"}  # plus preference.*
SPECIAL_PREFIXES = ("health", "religion", "politics", "sexuality", "money", "family_conflict")
NEVER = re.compile(r"(?<![a-z])(password|passcode|pin|otp|cvv|card|iban|sort_?code|account_?(no|num|number)|"
                   r"passport|licen[cs]e|national_?insurance|aadhaar|ssn|secret|token)(?![a-z])")
LONG_NUMBER = re.compile(r"(?:\d[ -]?){12,}")  # card and ID numbers
FIELD = re.compile(r"[a-z][a-z0-9_]*(\.[a-z0-9_]+)?")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, role TEXT NOT NULL, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS attributes (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, name TEXT NOT NULL, value BLOB NOT NULL,
  sensitivity TEXT NOT NULL, source TEXT NOT NULL, created INTEGER NOT NULL, updated INTEGER NOT NULL,
  expires INTEGER, PRIMARY KEY (user_id, name));
CREATE TABLE IF NOT EXISTS consents (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, what TEXT NOT NULL, how TEXT NOT NULL,
  given INTEGER NOT NULL, withdrawn INTEGER);
CREATE TABLE IF NOT EXISTS access_log (
  ts INTEGER NOT NULL, actor TEXT NOT NULL, subject TEXT NOT NULL, action TEXT NOT NULL, field TEXT);
"""


class Denied(Exception):
    pass


def sensitivity(field: str) -> str:
    if field in LOW_FIELDS or field.startswith("preference."):
        return LOW
    if field.startswith(SPECIAL_PREFIXES):
        return SPECIAL
    return CONTACT  # anything unrecognised is treated as private


class CryptoClient:
    """Calls the assistant-crypto service. Only the assistantdata account is allowed to."""

    def __init__(self, path: str = "/run/assistant-crypto/ops.sock"):
        self.path = path

    def _call(self, request: dict) -> dict:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(60)
            s.connect(self.path)
            s.sendall(json.dumps(request).encode() + b"\n")
            reply = json.loads(s.makefile("rb").readline())
        if not reply.get("ok"):
            raise Denied(f"encryption service: {reply.get('error')}")
        return reply

    @staticmethod
    def _items(items):
        return [{"user": u, "field": f, "data": base64.b64encode(v).decode()} for u, f, v in items]

    def encrypt(self, items: list) -> list:
        return [base64.b64decode(v) for v in self._call({"op": "encrypt", "items": self._items(items)})["items"]]

    def decrypt(self, purpose: str, items: list) -> list:
        reply = self._call({"op": "decrypt", "purpose": purpose, "items": self._items(items)})
        return [base64.b64decode(v) for v in reply["items"]]

    def delete_user_key(self, user: str) -> bool:
        return self._call({"op": "delete_user_key", "user": user})["deleted"]


class Store:
    def __init__(self, path: str, crypto):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA secure_delete=ON")  # overwrite deleted rows
        self.db.executescript(SCHEMA)
        self.crypto = crypto

    def add_user(self, role: str) -> str:
        """For the enrolment step, not for anything the model can call."""
        if role not in ("admin", "family", "friend", "guest"):
            raise Denied("unknown role")
        if role == "admin" and self.db.execute("SELECT 1 FROM users WHERE role='admin'").fetchone():
            raise Denied("there is already an admin")
        user_id = uuid.uuid4().hex
        self.db.execute("INSERT INTO users VALUES (?,?,?)", (user_id, role, int(time.time())))
        return user_id

    def session(self, user_id: str, verified: bool = False) -> "Session":
        row = self.db.execute("SELECT role FROM users WHERE id=?", (user_id,)).fetchone()
        if not row:
            raise Denied("unknown person")
        return Session(self, user_id, row[0], verified is True)


class Session:
    def __init__(self, store: Store, user_id: str, role: str, verified: bool):
        self._store, self._db, self._me, self.role, self.verified = store, store.db, user_id, role, verified

    def _log(self, action: str, field: str | None = None, subject: str | None = None) -> None:
        self._db.execute("INSERT INTO access_log VALUES (?,?,?,?,?)",
                         (int(time.time()), self._me, subject or self._me, action, field))

    def _need_verified(self, action: str, field: str | None = None) -> None:
        if not self.verified:
            self._log("refused:" + action, field)
            raise Denied("confirm with your fingerprint or PIN")

    def agree_to_saving(self, how: str) -> None:
        self._db.execute("INSERT INTO consents VALUES (?,?,?,?,NULL)", (self._me, "save", how, int(time.time())))
        self._log("consent")

    def withdraw_saving(self) -> None:
        self._db.execute("UPDATE consents SET withdrawn=? WHERE user_id=? AND what='save' AND withdrawn IS NULL",
                         (int(time.time()), self._me))
        self._log("consent-withdrawn")

    def _consented(self) -> bool:
        return bool(self._db.execute("SELECT 1 FROM consents WHERE user_id=? AND what='save' AND withdrawn IS NULL",
                                     (self._me,)).fetchone())

    def set(self, field: str, value: str, source: str, asked_to_remember: bool = False) -> None:
        if self.role == "guest" or not self._consented():
            raise Denied("this person has not agreed to saving")
        if not FIELD.fullmatch(field) or NEVER.search(field) or LONG_NUMBER.search(value):
            raise Denied("this kind of detail is never saved")
        if not value.strip() or len(value) > 500:
            raise Denied("empty or too long")
        level = sensitivity(field)
        if level == SPECIAL and not asked_to_remember:
            raise Denied("sensitive details are saved only when you say 'remember this'")
        exists = self._db.execute("SELECT 1 FROM attributes WHERE user_id=? AND name=?", (self._me, field)).fetchone()
        if exists and level != LOW:
            self._need_verified("change", field)
        blob = self._store.crypto.encrypt([(self._me, field, value.encode())])[0]
        now = int(time.time())
        self._db.execute(
            "INSERT INTO attributes VALUES (?,?,?,?,?,?,?,NULL) ON CONFLICT(user_id, name) "
            "DO UPDATE SET value=excluded.value, source=excluded.source, updated=excluded.updated",
            (self._me, field, blob, level, source[:80], now, now))
        self._log("save", field)

    def get(self, field: str) -> str | None:
        row = self._db.execute("SELECT value, sensitivity FROM attributes WHERE user_id=? AND name=?",
                               (self._me, field)).fetchone()
        if not row:
            return None
        if row[1] != LOW:
            self._need_verified("read", field)
        value = self._store.crypto.decrypt("self", [(self._me, field, row[0])])[0]
        self._log("read", field)
        return value.decode()

    def list_mine(self) -> dict:
        """Everything about me. Private values stay masked (None) until verified."""
        rows = self._db.execute("SELECT name, value, sensitivity FROM attributes WHERE user_id=? ORDER BY name",
                                (self._me,)).fetchall()
        shown = [(self._me, n, v) for n, v, level in rows if self.verified or level == LOW]
        values = self._store.crypto.decrypt("self", shown) if shown else []
        out = {n: None for n, _, _ in rows}
        out.update({item[1]: value.decode() for item, value in zip(shown, values)})
        self._log("list")
        return out

    def forget(self, field: str) -> bool:
        done = self._db.execute("DELETE FROM attributes WHERE user_id=? AND name=?", (self._me, field)).rowcount
        self._log("forget", field)
        return bool(done)

    def forget_me(self) -> None:
        """Remove my values and my key. The access log keeps ids and field names only."""
        self._need_verified("forget-all")
        self._store.crypto.delete_user_key(self._me)
        self._db.execute("DELETE FROM users WHERE id=?", (self._me,))  # values and consents cascade
        self._log("forget-all")

    def who_looked(self) -> list:
        """Others who accessed my data."""
        return self._db.execute("SELECT ts, actor, action FROM access_log WHERE subject=? AND actor<>subject "
                                "ORDER BY ts", (self._me,)).fetchall()

    def review(self, subject: str) -> dict:
        """Admin only, verified, logged against the person."""
        if self.role != "admin" or not self.verified:
            self._log("refused:review", subject=subject)
            raise Denied("only the admin, confirmed by fingerprint or PIN")
        rows = self._db.execute("SELECT name, value FROM attributes WHERE user_id=? ORDER BY name",
                                (subject,)).fetchall()
        self._log("review", subject=subject)
        items = [(subject, n, v) for n, v in rows]
        values = self._store.crypto.decrypt("admin_review", items) if items else []
        return {item[1]: value.decode() for item, value in zip(items, values)}
