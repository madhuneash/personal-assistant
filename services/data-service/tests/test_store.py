"""Runs in Ubuntu with the system Python: python3 test_store.py. Uses the real Vault with a throwaway key."""
import os
import tempfile
import unittest
from pathlib import Path

from crypto_core import Refused, Vault
from store import Denied, Store

POLICY = {"self": ["*"], "admin_review": ["*"]}


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        master = os.urandom(32)
        self.vault = Vault(self.root / "keys.json", lambda: bytearray(master), POLICY)
        self.store = Store(str(self.root / "data.db"), self.vault)
        self.admin, self.a, self.b = (self.store.add_user(r) for r in ("admin", "family", "friend"))
        for person in (self.a, self.b):
            self.store.session(person).agree_to_saving("test")
        mine = self.store.session(self.a)
        mine.set("dob", "5 May", "said")
        mine.set("phone", "07000 123", "said")

    def tearDown(self):
        self.store.db.close()
        self.folder.cleanup()

    def test_one_person_cannot_see_change_or_delete_anothers(self):
        for verified in (False, True):
            other = self.store.session(self.b, verified)
            self.assertIsNone(other.get("dob"))
            self.assertEqual(other.list_mine(), {})
            self.assertFalse(other.forget("dob"))
            with self.assertRaises(Denied):
                other.review(self.a)
        self.store.session(self.b).set("dob", "1 June", "said")
        self.assertEqual(self.store.session(self.a).get("dob"), "5 May")
        self.store.session(self.b, True).forget_me()
        self.assertEqual(self.store.session(self.a).get("dob"), "5 May")

    def test_a_value_copied_into_another_row_will_not_open(self):
        self.store.session(self.b).set("dob", "1 June", "said")
        self.store.db.execute("UPDATE attributes SET value=(SELECT value FROM attributes WHERE user_id=? AND "
                              "name='dob') WHERE user_id=? AND name='dob'", (self.a, self.b))
        with self.assertRaises(Refused):
            self.store.session(self.b).get("dob")

    def test_private_values_need_fingerprint_or_pin(self):
        voice = self.store.session(self.a)
        self.assertEqual(voice.list_mine(), {"dob": "5 May", "phone": None})
        with self.assertRaises(Denied):
            voice.get("phone")
        with self.assertRaises(Denied):
            voice.set("phone", "07000 999", "said")
        with self.assertRaises(Denied):
            voice.forget_me()
        self.assertEqual(self.store.session(self.a, True).get("phone"), "07000 123")
        self.assertFalse(self.store.session(self.a, verified="yes").verified)

    def test_nothing_is_saved_without_agreement(self):
        with self.assertRaises(Denied):
            self.store.session(self.admin).set("dob", "x", "said")
        self.store.session(self.a).withdraw_saving()
        with self.assertRaises(Denied):
            self.store.session(self.a).set("city", "Leeds", "said")

    def test_forbidden_and_sensitive_details(self):
        mine = self.store.session(self.a)
        for field, value in (("password", "x"), ("card_number", "x"), ("bank_pin", "1234"),
                             ("preference.note", "4111 1111 1111 1111"), ("Bad Field", "x")):
            with self.assertRaises(Denied, msg=field):
                mine.set(field, value, "said")
        with self.assertRaises(Denied):
            mine.set("health.allergy", "nuts", "said")
        mine.set("health.allergy", "nuts", "said", asked_to_remember=True)
        with self.assertRaises(Denied):
            mine.get("health.allergy")
        mine.set("preference.spinning", "likes it", "said")  # 'pin' inside a word is fine

    def test_no_personal_value_is_readable_in_the_files(self):
        raw = b"".join(p.read_bytes() for p in self.root.iterdir())
        for secret in (b"5 May", b"07000 123"):
            self.assertNotIn(secret, raw)

    def test_admin_review_is_logged_and_visible(self):
        with self.assertRaises(Denied):
            self.store.session(self.admin).review(self.a)
        self.assertEqual(self.store.session(self.admin, True).review(self.a)["phone"], "07000 123")
        actions = [action for _, actor, action in self.store.session(self.a).who_looked() if actor == self.admin]
        self.assertEqual(actions, ["refused:review", "review"])

    def test_forget_me_removes_values_and_key(self):
        blob = self.store.db.execute("SELECT value FROM attributes WHERE user_id=? AND name='dob'",
                                     (self.a,)).fetchone()[0]
        self.store.session(self.a, True).forget_me()
        with self.assertRaises(Denied):
            self.store.session(self.a)
        with self.assertRaises(Refused):
            self.vault.decrypt("self", [(self.a, "dob", blob)])


if __name__ == "__main__":
    unittest.main()
