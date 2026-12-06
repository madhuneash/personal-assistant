import sys
from pathlib import Path

from guest import NOT_RECOGNISED, Router
from voiceid import Who

sys.path.append(str(Path(__file__).resolve().parents[3] / "modules" / "notes"))
from notes import Notes, Store  # noqa: E402


def make(tmp_path):
    router = Router({}, "phone")  # recognition off: no models are loaded
    router.guest = type("G", (), {"ask_stream": lambda self, *a, **k: iter(["guest"])})()
    router.notes = Notes(Store(tmp_path / "n.bin", protect=lambda b: b, unprotect=lambda b: b))
    return router


OWNER = Who("admin", "Owner", "sure", 0.9)


def never(text):
    raise AssertionError("the model must not see this")


def say(router, who, text, brain=never):
    return "".join(router.reply(who, text, brain))


def test_admin_notes_do_not_reach_the_model(tmp_path):
    router = make(tmp_path)
    admin = Who("admin", "Owner", "sure", 0.9)
    assert say(router, admin, "Take a note buy stamps").strip() == "Hi Owner. Noted: buy stamps."
    assert "buy stamps" in say(router, OWNER, "Read my notes")


def test_anyone_else_cannot_read_add_or_confirm(tmp_path):
    router = make(tmp_path)
    visitor = Who("guest", None, "unsure", 0.4)
    assert say(router, visitor, "Read my notes").strip() == NOT_RECOGNISED
    say(router, OWNER, "Take a note buy stamps")
    say(router, OWNER, "Delete all my notes")
    assert say(router, visitor, "Yes, delete them").strip() == NOT_RECOGNISED
    assert say(router, None, "Read my notes").strip() == NOT_RECOGNISED  # voice not checked
    assert len(router.notes.store.load()["notes"]) == 1


def test_only_the_weather_question_reaches_the_model(tmp_path):
    router = make(tmp_path)
    say(router, OWNER, "Add milk to the shopping list")
    say(router, OWNER, "My town is Springfield")
    asked = []
    reply = say(router, OWNER, "Good morning", lambda q: asked.append(q) or iter(["Cold."]))
    assert "milk" in reply and "Cold." in reply and len(asked) == 1 and "milk" not in asked[0]
