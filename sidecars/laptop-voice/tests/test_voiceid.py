import pytest
import numpy as np

from guest import Router
from voiceid import VoiceStore, Who

ADMIN, FRIEND, STRANGER = [1, 0, 0], [0, 1, 0], [0, 0, 1]


@pytest.fixture
def store(tmp_path):
    return VoiceStore(tmp_path / "prints.bin")


def ask(store, e):
    return store.identify(e, sure=0.6, unsure=0.4)


def test_nothing_is_stored_without_consent(store):
    with pytest.raises(PermissionError):
        store.enrol("A", "admin", [ADMIN], consent=False)
    assert not store.path.exists()


def test_file_is_encrypted_and_delete_works(store):
    store.enrol("Alexandra", "admin", [ADMIN], consent=True)
    assert b"Alexandra" not in store.path.read_bytes()
    assert store.delete("Alexandra") and store.people() == {}


def test_off_until_an_admin_is_enrolled(store):
    store.enrol("Bo", "guest", [FRIEND], consent=True)
    assert ask(store, STRANGER).level == "off"


def test_who_gets_what(store):
    store.enrol("A", "admin", [ADMIN], consent=True)
    store.enrol("B", "guest", [FRIEND], consent=True)
    assert ask(store, ADMIN) == Who("admin", "A", "sure", pytest.approx(1.0))
    assert ask(store, FRIEND).role == "guest" and ask(store, FRIEND).name == "B"
    for doubtful in (STRANGER, [0.5, 0, 0.87], [0.7, 0.69, 0], None):  # unknown, weak, too close, too short
        who = ask(store, doubtful)
        assert (who.role, who.name) == ("guest", None)


def test_only_one_admin(store):
    store.enrol("A", "admin", [ADMIN], consent=True)
    with pytest.raises(ValueError):
        store.enrol("B", "admin", [FRIEND], consent=True)


def test_guests_never_reach_the_admin_brain():
    class FakeGuest:
        def ask_stream(self, text, name, history=()):
            yield "guest answer"

    def admin_stream(text):
        raise AssertionError("admin brain was called for a guest")

    router = Router({}, "laptop")
    router.guest = FakeGuest()
    out = list(router.reply(Who("guest", "B", "sure"), "hi", admin_stream))
    assert out == ["Hi B. ", "guest answer"]
    assert list(router.reply(Who("guest", None, "unknown"), "hi", admin_stream)) == ["guest answer"]
    assert list(router.reply(None, "hi", admin_stream)) == ["guest answer"]  # unknown speaker: never the admin


def test_nobody_is_the_admin_when_the_voice_cannot_be_checked():
    """The phone used to have recognition off, and then every voice reached the owner's private data."""
    class FakeGuest:
        def ask_stream(self, text, name, history=(), prompt=None):
            yield "guest answer"

    def admin_stream(text):
        raise AssertionError("private data reached an unverified voice")

    for surface in ("phone", "laptop"):  # both switched off in an empty config
        router = Router({}, surface)
        router.guest = FakeGuest()
        who = router.who(None)
        assert (who.role, who.name, who.level) == ("guest", None, "off")
        for speaker in (who, None, Who("admin", None, "unsure", 0.5), Who("admin", None, "unknown", 0.1)):
            assert list(router.reply(speaker, "what did I spend last month", admin_stream)) == ["guest answer"]


def test_recognition_on_but_no_admin_enrolled_is_a_visitor(tmp_path):
    router = Router({}, "phone")
    router.enabled, router.sure, router.unsure = True, 0.55, 0.40
    router.store = VoiceStore(tmp_path / "none.bin")
    router.embedder = type("E", (), {"embed": staticmethod(lambda audio: [1.0, 0.0, 0.0])})()
    assert router.who(None).role == "guest"


def test_visitor_chat_is_remembered_only_within_the_conversation():
    seen = []

    class FakeGuest:
        def ask_stream(self, text, name, history=()):
            seen.append([m["content"] for m in history])
            yield "ok"

    def ask(router, who, text):
        list(router.reply(who, text, lambda t: iter([])))

    router = Router({}, "laptop")
    router.guest, router.keep_history, router.greeted = FakeGuest(), True, {"B"}
    ask(router, Who("guest", None, "unknown"), "first")
    router.adopt("B")
    ask(router, Who("guest", "B", "sure"), "second")
    router.end_conversation()
    ask(router, Who("guest", "B", "sure"), "third")
    assert seen == [[], ["first", "ok"], []]


def test_short_reply_carries_on_without_ever_reaching_the_admin_brain():
    admin_got, guest_got = [], []

    class FakeGuest:
        def ask_stream(self, text, name, history=(), prompt=None):
            guest_got.append((text, [m["content"] for m in history], prompt is not None))
            yield "g"

    def admin_stream(text):
        admin_got.append(text)
        yield "a"

    def ask(who, text):
        list(router.reply(who, text, admin_stream))

    me, doubt, other = Who("admin", "A", "sure"), Who("guest", None, "unsure"), Who("guest", None, "unknown")
    router = Router({}, "laptop")
    router.guest, router.keep_history = FakeGuest(), True
    ask(me, "tell me about tea")
    ask(doubt, "Yes, please.")
    assert guest_got[-1] == ("Yes, please.", ["tell me about tea", "a"], True)
    ask(doubt, "what did I note yesterday")  # not a short reply: plain visitor, and it ends the carry-over
    assert guest_got[-1][1:] == ([], False)
    ask(doubt, "yes")
    assert guest_got[-1][1:] == ([], False) or guest_got[-1][2] is False
    ask(me, "again")
    ask(other, "yes")  # a clearly different voice never follows on
    assert guest_got[-1][2] is False
    ask(me, "once more")
    router.admin_until = 0.0  # time ran out
    ask(doubt, "yes")
    assert guest_got[-1][2] is False
    router.end_conversation()
    assert router.admin_recent == [] and admin_got == ["tell me about tea", "again", "once more"]


def test_greets_once_per_conversation_and_forgets_a_temporary_name():
    names = []

    class FakeGuest:
        def ask_stream(self, text, name, history=(), prompt=None):
            names.append(name)
            yield "g"

    router = Router({}, "laptop")
    router.guest, router.keep_history = FakeGuest(), True
    me = Who("admin", "A", "sure")
    say = lambda who: "".join(router.reply(who, "hello there", lambda t: iter(["a"])))
    assert (say(me), say(me)) == ("Hi A. a", "a")
    router.session_name, router.offered = "Arun", True
    say(Who("guest", None, "unknown"))
    router.end_conversation()
    assert say(me) == "Hi A. a" and router.session_name is None and not router.offered
    say(Who("guest", None, "unknown"))
    assert names == ["Arun", None]


class EmbedAs:
    """The 'audio' given to Router.who is already the voiceprint."""

    def embed(self, audio):
        return None if audio is None else np.asarray(audio, dtype=np.float32)


def follow_router(store):
    router = Router({}, "phone")
    router.enabled, router.sure, router.unsure = True, 0.55, 0.40
    router.store, router.embedder = store, EmbedAs()
    return router


def unit(v):
    v = np.asarray(v, dtype=np.float32)
    return v / np.linalg.norm(v)


def test_a_short_follow_up_from_the_owner_stays_the_owner(store):
    """Seen on the phone: first question 0.64 (sure), then 'and yesterday?' scored 0.32-0.42 and lost the data."""
    store.enrol("Owner", "admin", [ADMIN], consent=True)
    router = follow_router(store)
    today = unit([0.64, 0.77, 0.0])  # how the owner sounds today, on this phone
    assert router.who(today).level == "sure"
    follow = unit([0.38, 0.92, 0.1])  # short: only 0.38 against the enrolled voice, but close to today's
    who = router.who(follow)
    assert (who.role, who.level, who.name) == ("admin", "sure", "Owner") and who.same >= 0.55


def test_without_a_verified_first_turn_a_weak_match_is_a_guest(store):
    store.enrol("Owner", "admin", [ADMIN], consent=True)
    router = follow_router(store)
    assert router.who(unit([0.38, 0.92, 0.1])).role == "guest"
    router.who(unit([0.64, 0.77, 0.0]))
    router.end_conversation()  # a new conversation starts from nothing
    assert router.who(unit([0.38, 0.92, 0.1])).role == "guest"


def test_a_friend_asking_a_follow_up_in_the_owners_conversation_is_a_guest(store):
    store.enrol("Owner", "admin", [ADMIN], consent=True)
    store.enrol("Friend", "guest", [FRIEND], consent=True)
    router = follow_router(store)
    router.who(unit([0.64, 0.0, 0.77]))  # the owner, sure
    assert router.who(unit([0.1, 0.0, -0.99])).role == "guest"  # someone else: far from the owner's voice today
    assert router.who(unit([0.35, 0.9, 0.25])).role == "guest"  # closer to the enrolled friend than to the owner
