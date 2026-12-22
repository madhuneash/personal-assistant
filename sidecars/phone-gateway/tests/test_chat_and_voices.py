"""Typed chat with the owner's password, sensitivity, the wake hand-off and guest voices from the phone."""
import numpy as np
import pytest
from fastapi.testclient import TestClient

from devices import DeviceStore
from gateway import Endpointer, create_app, quiet_background
from test_gateway import LOUD, QUIET, FakeEngine, paired, talk
from textlock import LOCKOUT_S, MAX_FAILS, TextLock, set_password
from voiceid import VoiceStore

PASSWORD = "correct horse battery"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Recorder(FakeEngine):
    def __init__(self):
        super().__init__()
        self.whos = []

    def reply(self, text, device_id, who=None):
        self.whos.append(who)
        yield from super().reply(text, device_id, who)


class FakeEmbedder:
    """A 'voice' is the loudness of the recording, so tests can make the same or a different voice."""

    def embed(self, audio):
        if len(audio) < 16000:
            return None
        v = float(np.abs(audio).mean()) / 1000
        return np.array([np.cos(v), np.sin(v), 0.0], dtype=np.float32)


class FakeRouter:
    enabled, sure, unsure = True, 0.55, 0.40

    def __init__(self, store):
        self.store, self.embedder = store, FakeEmbedder()


@pytest.fixture
def chat(tmp_path):
    set_password(PASSWORD, tmp_path / "pw")
    clock = Clock()
    lock = TextLock(tmp_path / "pw", clock=clock)
    engine, store = Recorder(), DeviceStore(tmp_path)
    voices = VoiceStore(tmp_path / "prints.bin")
    voices.enrol("Owner", "admin", [np.array([1.0, 0.0, 0.0])], consent=True)
    engine.router = FakeRouter(voices)
    client = TestClient(create_app(engine, store, lock))
    body, headers = paired(store, client)
    return engine, client, headers, lock, clock, voices


def typed(ws, text, key=None, **extra):
    ws.send_json({"type": "text", "text": text, **({"key": key} if key else {}), **extra})
    kinds = []
    while "done" not in kinds:
        m = ws.receive_json()
        kinds.append(m["type"])
        if m["type"] == "audio":
            ws.receive_bytes()
    return kinds


def unlock(ws, password):
    ws.send_json({"type": "unlock", "password": password})
    return ws.receive_json()


def test_password_is_stored_only_as_an_argon2id_hash(tmp_path):
    set_password(PASSWORD, tmp_path / "pw")
    stored = (tmp_path / "pw").read_text()
    assert stored.startswith("$argon2id$") and PASSWORD not in stored
    with pytest.raises(ValueError):
        set_password("short", tmp_path / "pw")


def test_typed_chat_is_a_guest_until_the_password_then_the_owner(chat):
    engine, client, headers, *_ = chat
    with client.websocket_connect("/talk", headers=headers) as ws:
        kinds = typed(ws, "what did I spend last month")
        assert "transcript" not in kinds
        assert (engine.whos[-1].role, engine.whos[-1].level) == ("guest", "off")
        assert unlock(ws, "wrong password")["type"] == "unlock_failed"
        assert typed(ws, "and now?", key="made-up")[0] == "locked"  # the phone shows the lock again
        assert engine.whos[-1].role == "guest"
        answer = unlock(ws, PASSWORD)
        assert answer["type"] == "unlocked"
        typed(ws, "what did I spend last month", key=answer["key"])
        assert (engine.whos[-1].role, engine.whos[-1].level) == ("admin", "sure")
        ws.send_json({"type": "lock", "key": answer["key"]})
        assert "locked" in typed(ws, "again", key=answer["key"])
        assert engine.whos[-1].role == "guest"
        assert "locked" not in typed(ws, "as a guest")


def test_a_key_works_only_for_the_phone_it_was_given_to_and_expires(chat):
    _, _, _, lock, clock, _ = chat
    key, _ = lock.unlock("phone-a", PASSWORD)
    assert lock.check("phone-a", key) and not lock.check("phone-b", key)
    clock.now += 13 * 3600
    assert not lock.check("phone-a", key)


def test_too_many_wrong_passwords_wait(chat):
    _, _, _, lock, clock, _ = chat
    for _ in range(MAX_FAILS):
        assert lock.unlock("p", "nope nope")[0] is None
    key, problem = lock.unlock("p", PASSWORD)
    assert key is None and "Wait" in problem
    clock.now += LOCKOUT_S + 1
    assert lock.unlock("p", PASSWORD)[0]


def test_voice_storage_needs_the_password(chat):
    _, client, headers, *_ = chat
    assert client.get("/voices", headers=headers).status_code == 403
    assert client.get("/voices", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_guests_are_added_listed_and_removed_but_never_replace_the_owner(chat):
    _, client, headers, lock, _, voices = chat
    with client.websocket_connect("/talk", headers=headers) as ws:
        key = unlock(ws, PASSWORD)["key"]
    h = {**headers, "X-Assistant-Key": key}
    friend = np.full(16000 * 20, 2500, dtype=np.int16).tobytes()  # a different "voice" from the owner's
    url = "/voices/guest?name={}&consent=true&adult=true"
    assert client.post("/voices/guest?name=Sam&consent=true", headers=h, content=friend).status_code == 400  # adult?
    assert client.post(url.format("Owner"), headers=h, content=friend).json()["ok"] is False
    assert client.post(url.format("Sam"), headers=h, content=friend).json()["ok"] is True
    assert client.post(url.format("Alex"), headers=h, content=friend).json()["ok"] is False  # same voice as Sam
    people = client.get("/voices", headers=h).json()["people"]
    assert {(p["name"], p["role"]) for p in people} == {("Owner", "admin"), ("Sam", "guest")}
    assert client.delete("/voices/Owner", headers=h).status_code == 404
    assert client.delete("/voices/Sam", headers=h).status_code == 200
    assert set(voices.people()) == {"Owner"}


def test_owner_adds_their_phone_voice(chat):
    _, client, headers, _, _, voices = chat
    with client.websocket_connect("/talk", headers=headers) as ws:
        key = unlock(ws, PASSWORD)["key"]
    me = np.full(16000 * 20, 4000, dtype=np.int16).tobytes()
    r = client.post("/voices/me", headers={**headers, "X-Assistant-Key": key}, content=me).json()
    assert r["ok"] and len(voices.people()["Owner"]["prints"]) == 5


def test_low_sensitivity_ends_when_only_background_talk_is_left():
    voice = np.full(1600, 8000, dtype=np.int16)  # about -12 dB: you, close to the phone
    background = np.full(1600, 400, dtype=np.int16)  # about -38 dB: people talking across the room
    ends = {}
    for sense in ("low", "normal", "high"):
        e = Endpointer(sensitivity=sense)
        for _ in range(5):
            e.feed(QUIET)
        for _ in range(10):
            e.feed(voice)
        ends[sense] = next((i for i in range(40) if e.feed(background)), None)
    assert ends["low"] is not None and ends["normal"] is not None  # background is not you
    assert ends["high"] is None  # high: even a far voice counts


def test_low_sensitivity_does_not_open_on_background_talk():
    background = np.full(1600, 400, dtype=np.int16)
    low, high = Endpointer(sensitivity="low"), Endpointer(sensitivity="high")
    for e in (low, high):
        for _ in range(5):
            e.feed(QUIET)
        for _ in range(5):
            e.feed(background)
    assert high.started and not low.started


def test_background_is_turned_down_before_speech_to_text():
    audio = np.concatenate([np.full(8000, 8000), np.full(8000, 200)]).astype(np.int16)
    out = quiet_background(audio, 22.0)
    assert np.all(out[:8000] == 8000) and np.all(np.abs(out[8000:]) <= 20)
    assert np.array_equal(quiet_background(audio, None), audio)


def test_question_after_the_wake_phrase_is_waited_for(chat):
    """'Hello Assistant' ... pause ... 'what time is it': the pause after the phrase must not end the turn."""
    engine, client, headers, *_ = chat
    engine.said = "Hello Assistant, what time is it?"
    wake = [LOUD] * 8 + [QUIET] * 10  # 1.8 s: the phrase and a pause
    question = [LOUD] * 10
    kinds = talk(client, headers, {"type": "start", "wake": True, "wake_s": 1.8}, wake + question + [QUIET] * 10,
                 end=False)
    # all of the phrase, the pause and the question, ended 0.7 s after the question (not in the pause)
    assert "transcript" in kinds and engine.heard == [1600 * (18 + 10 + 7)]
    assert engine.asked == ["what time is it?"]


def test_question_said_in_the_same_breath_ends_on_silence(chat):
    engine, client, headers, *_ = chat
    engine.said = "Hello Assistant, what time is it?"
    kinds = talk(client, headers, {"type": "start", "wake": True, "wake_s": 2.0, "said": True},
                 [LOUD] * 20 + [QUIET] * 10, end=False)
    assert "transcript" in kinds and engine.asked == ["what time is it?"]


def test_replies_are_spoken_unless_speech_is_off(chat):
    engine, client, headers, *_ = chat
    with client.websocket_connect("/talk", headers=headers) as ws:
        assert "audio" in typed(ws, "hello")  # typed or spoken, Assistant speaks by default
        kinds = typed(ws, "hello", speak=False)
        assert "audio" not in kinds and "reply" in kinds
    assert "audio" in talk(client, headers, {"type": "start"}, [LOUD])
    kinds = talk(client, headers, {"type": "start", "speak": False}, [LOUD])
    assert "audio" not in kinds and "reply" in kinds


def test_phone_voice_adds_to_the_pc_prints_and_never_pushes_them_out(chat):
    _, client, headers, _, _, voices = chat
    with client.websocket_connect("/talk", headers=headers) as ws:
        key = unlock(ws, PASSWORD)["key"]
    h = {**headers, "X-Assistant-Key": key}
    assert client.get("/voices/status", headers=headers).json() == {"recognition": True, "owner_on_phone": False}
    me = np.full(16000 * 20, 4000, dtype=np.int16).tobytes()
    for _ in range(10):  # 4 prints each: past the cap of 30
        assert client.post("/voices/me", headers=h, content=me).json()["ok"]
    owner = voices.people()["Owner"]
    assert owner["prints"][0] == [1.0, 0.0, 0.0] and owner["phone_prints"] == 30 and len(owner["prints"]) == 31
    assert client.get("/voices/status", headers=headers).json()["owner_on_phone"] is True
    assert client.get("/voices/status").status_code == 401


def test_the_voice_check_hears_only_the_voice():
    from gateway import speech_only
    voice = (np.sin(np.arange(16000) / 3) * 8000).astype(np.int16)
    room = np.full(16000, 30, dtype=np.int16)
    out = speech_only(np.concatenate([room, voice, room, voice, room]))
    assert len(out) == 2 * 16000 and np.abs(out).max() > 7000


class Conversations(Recorder):
    def __init__(self):
        super().__init__()
        self.opened = 0

    def new_conversation(self):
        self.opened += 1


def test_a_wake_or_tap_opens_a_conversation_and_follow_ups_continue_it(tmp_path):
    from devices import DeviceStore as Store
    engine, store = Conversations(), Store(tmp_path)
    client = TestClient(create_app(engine, store, TextLock(tmp_path / "none")))
    _, headers = paired(store, client)
    talk(client, headers, {"type": "start", "wake": True}, [LOUD])
    talk(client, headers, {"type": "start", "follow": True, "wait_s": 5}, [LOUD])
    assert engine.opened == 1
    talk(client, headers, {"type": "start"}, [LOUD])
    assert engine.opened == 2
