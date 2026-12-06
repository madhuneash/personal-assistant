"""Runs in Ubuntu with the system Python: python3 test_crypto.py"""
import os
import tempfile
import unittest
from pathlib import Path

from crypto_core import Refused, Vault

POLICY = {"self": ["*"], "reminder": ["dob"]}


class VaultTest(unittest.TestCase):
    def setUp(self):
        self.master, self.borrowed = os.urandom(32), []
        self.folder = tempfile.TemporaryDirectory()
        self.vault = Vault(Path(self.folder.name) / "keys.json", self.borrow, POLICY)

    def tearDown(self):
        self.folder.cleanup()

    def borrow(self):
        self.borrowed.append(bytearray(self.master))
        return self.borrowed[-1]

    def enc(self, user="u1", field="dob", value=b"5 May"):
        return self.vault.encrypt([(user, field, value)])[0]

    def test_round_trip_without_plain_text_or_keys_on_disk(self):
        blob = self.enc()
        self.assertNotIn(b"5 May", blob)
        self.assertEqual(self.vault.decrypt("self", [("u1", "dob", blob)]), [b"5 May"])
        self.assertNotIn(self.master.hex(), self.vault.keyfile.read_text())

    def test_value_cannot_move_to_another_person_or_field(self):
        blob = self.enc()
        self.enc("u2")
        for user, field in (("u2", "dob"), ("u1", "phone")):
            with self.assertRaises(Refused):
                self.vault.decrypt("self", [(user, field, blob)])

    def test_purpose_is_checked_before_the_key_is_borrowed(self):
        blob = self.enc(field="phone")
        borrows = len(self.borrowed)
        for purpose in ("reminder", "made-up"):
            with self.assertRaises(Refused):
                self.vault.decrypt(purpose, [("u1", "phone", blob)])
        self.assertEqual(len(self.borrowed), borrows)

    def test_one_borrow_per_operation_and_it_is_wiped(self):
        self.vault.encrypt([("u1", "dob", b"a"), ("u1", "city", b"b")])
        self.assertEqual(len(self.borrowed), 1)
        self.assertEqual(self.borrowed[0], bytearray(32))

    def test_forget_makes_old_values_unreadable(self):
        blob = self.enc()
        self.assertTrue(self.vault.delete_user_key("u1"))
        with self.assertRaises(Refused):
            self.vault.decrypt("self", [("u1", "dob", blob)])
        self.enc()  # a new key does not bring the old value back
        with self.assertRaises(Refused):
            self.vault.decrypt("self", [("u1", "dob", blob)])

    def test_wrong_master_key_is_refused_and_changes_nothing(self):
        self.enc()
        before = self.vault.keyfile.read_text()
        self.master = os.urandom(32)
        with self.assertRaises(Refused):
            self.enc("u2")
        self.assertEqual(self.vault.keyfile.read_text(), before)


if __name__ == "__main__":
    unittest.main()
