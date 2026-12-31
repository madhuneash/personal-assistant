import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from devices import MAX_ATTEMPTS, DeviceStore
from gateway import Endpointer, create_app


class FakeEngine:
    cfg = {"wake": {"phrase": "hello assistant", "also": ["hello assistance"]}}

    def __init__(self, said="hello"):
        self.heard, self.said, self.asked = [], said, []

    def transcribe(self, audio):
        self.heard.append(len(audio))
        return self.said

    def who(self, audio):
        return None

    def reply(self, text, device_id, who=None):
        self.asked.append(text)
        yield "Hi there. "
        yield "Bye."

    def synth(self, sentence):
        yield b"\x00\x00", 24000

    def metrics(self, **fields):
        pass


@pytest.fixture
def setup(tmp_path):
    store, engine = DeviceStore(tmp_path), FakeEngine()
    return store, engine, TestClient(create_app(engine, store))


def paired(store, client):
    body = client.post("/pair", json={"code": store.new_code(), "name": "t"}).json()
    return body, {"Authorization": "Bearer " + body["token"]}


def refused(client, headers):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/talk", headers=headers):
            pass


def test_no_or_wrong_token_is_refused(setup):
    _, _, client = setup
    refused(client, {})
    refused(client, {"Authorization": "Bearer nope"})


def test_code_works_once_and_locks_after_bad_guesses(setup):
    store, _, client = setup
    code = store.new_code()
    assert client.post("/pair", json={"code": code}).status_code == 200
    assert client.post("/pair", json={"code": code}).status_code == 401
    code = store.new_code()
    wrong = "00000000" if code != "00000000" else "11111111"
    for _ in range(MAX_ATTEMPTS):
        assert client.post("/pair", json={"code": wrong}).status_code == 401
    assert client.post("/pair", json={"code": code}).status_code == 401


def test_token_is_stored_only_as_hash(setup):
    store, _, client = setup
    body, _ = paired(store, client)
    assert body["token"] not in store.devices_file.read_text()


def test_revoked_token_is_refused(setup):
    store, _, client = setup
    body, headers = paired(store, client)
    assert store.revoke(body["device_id"])
    refused(client, headers)


def test_full_turn_and_audio_outside_a_press_is_dropped(setup):
    store, engine, client = setup
    _, headers = paired(store, client)
    frame = np.full(1600, 3000, dtype=np.int16).tobytes()
    with client.websocket_connect("/talk", headers=headers) as ws:
        ws.send_bytes(frame)  # before "start": must be ignored
        ws.send_json({"type": "start"})
        ws.send_bytes(frame)
        ws.send_json({"type": "end"})
        kinds, audio = [], 0
        while "done" not in kinds:
            message = ws.receive_json()
            kinds.append(message["type"])
            if message["type"] == "audio":
                audio += len(ws.receive_bytes())
    assert engine.heard == [1600]
    assert kinds[0] == "transcript" and "reply" in kinds and audio > 0


def test_endpointer_stops_after_silence():
    e = Endpointer()
    loud = np.full(1600, 6000, dtype=np.int16)
    quiet = np.full(1600, 20, dtype=np.int16)
    assert not any(e.feed(quiet) for _ in range(5))
    assert not any(e.feed(loud) for _ in range(10))
    assert any(e.feed(quiet) for _ in range(15))


LOUD = np.full(1600, 6000, dtype=np.int16)
QUIET = np.full(1600, 20, dtype=np.int16)


def talk(client, headers, start, frames, end=True):
    """Run one turn; returns the message kinds until done/idle/empty/error."""
    with client.websocket_connect("/talk", headers=headers) as ws:
        ws.send_json(start)
        for f in frames:
            ws.send_bytes(f.tobytes())
        if end:
            ws.send_json({"type": "end"})
        kinds = []
        while not {"done", "idle", "empty", "error"} & set(kinds):
            message = ws.receive_json()
            kinds.append(message["type"])
            if message["type"] == "audio":
                ws.receive_bytes()
        return kinds


def test_goodbye_ends_the_conversation_without_asking_the_model(setup):
    store, engine, client = setup
    engine.said = "Okay, goodbye."
    _, headers = paired(store, client)
    kinds = talk(client, headers, {"type": "start"}, [LOUD])
    assert "bye" in kinds and kinds[-1] == "done" and engine.asked == []


def test_wake_phrase_is_dropped_from_the_question(setup):
    store, engine, client = setup
    engine.said = "Hello Assistant, what time is it?"
    _, headers = paired(store, client)
    talk(client, headers, {"type": "start", "wake": True}, [LOUD])
    assert engine.asked == ["what time is it?"]


def test_wake_phrase_alone_is_empty(setup):
    store, engine, client = setup
    engine.said = "Hello Assistant."
    _, headers = paired(store, client)
    assert talk(client, headers, {"type": "start", "wake": True}, [LOUD]) == ["empty"]


def test_follow_up_with_nobody_speaking_is_idle(setup):
    store, engine, client = setup
    _, headers = paired(store, client)
    kinds = talk(client, headers, {"type": "start", "follow": True, "wait_s": 1}, [QUIET] * 12, end=False)
    assert kinds == ["idle"] and engine.heard == []


def test_follow_up_needs_clearer_speech_to_start():
    soft = np.full(1600, 300, dtype=np.int16)  # about -40 dB: enough to wake, not to open a follow-up
    normal, follow = Endpointer(), Endpointer(2.0, strict=True)
    for e in (normal, follow):
        for _ in range(5):
            e.feed(QUIET)
        for _ in range(5):
            e.feed(soft)
    assert normal.started and not follow.started
    for _ in range(2):
        follow.feed(LOUD)
    assert follow.started


def test_follow_up_waits_as_asked():
    e = Endpointer(3.0, strict=True)
    assert not any(e.feed(QUIET) for _ in range(29))
    assert e.feed(QUIET) and e.timed_out


def test_a_moment_of_near_silence_does_not_make_room_noise_count_as_speech():
    """After Assistant speaks, the phone's echo and noise suppression can send near-silence for a moment. Measured from
    that, steady room noise looked like more speech, so a soft "okay thank you goodbye" never ended (until 20 s)."""
    room = np.full(1600, 150, dtype=np.int16)  # about -47 dB: a fan, an office
    soft_voice = np.full(1600, 1000, dtype=np.int16)  # about -30 dB: speaking softly
    e = Endpointer(30.0, strict=True)  # a follow-up: the mic is open while you decide what to say
    e.feed(np.full(1600, 8, dtype=np.int16))  # about -72 dB, once
    assert not any(e.feed(room) for _ in range(15))
    assert not any(e.feed(soft_voice) for _ in range(15)) and e.started
    ended = next((i for i in range(30) if e.feed(room)), None)
    assert ended is not None and ended <= 8, f"ended after {ended} frames of room noise"


def test_a_soft_voice_in_a_noisy_room_is_not_cut_off():
    room = np.full(1600, 150, dtype=np.int16)  # about -47 dB
    softest = np.full(1600, 330, dtype=np.int16)  # about -40 dB: only 7 dB over the room
    e = Endpointer(30.0, strict=True)
    e.feed(np.full(1600, 8, dtype=np.int16))
    for _ in range(15):
        e.feed(room)
    assert not any(e.feed(softest) for _ in range(30)) and e.started  # 3 s of quiet talking goes on
    assert any(e.feed(room) for _ in range(10))  # and ends once only the room is left


def test_inbox_needs_pairing_and_lists_newest_first(tmp_path):
    import json
    path = tmp_path / "inbox.jsonl"
    path.write_text("\n".join([json.dumps({"id": "1", "ticker": "NVDA"}), "not json",
                               json.dumps({"id": "2", "ticker": "SMCI"}), json.dumps({"no": "id"})]) + "\n")
    store = DeviceStore(tmp_path)
    client = TestClient(create_app(FakeEngine(), store, inbox_path=path))
    assert client.get("/inbox").status_code == 401
    assert client.get("/inbox", headers={"Authorization": "Bearer nope"}).status_code == 401
    _, headers = paired(store, client)
    assert [i["id"] for i in client.get("/inbox", headers=headers).json()["items"]] == ["2", "1"]
    assert [i["id"] for i in client.get("/inbox?limit=1", headers=headers).json()["items"]] == ["2"]


def test_missing_inbox_is_empty(tmp_path):
    store = DeviceStore(tmp_path)
    client = TestClient(create_app(FakeEngine(), store, inbox_path=tmp_path / "none.jsonl"))
    _, headers = paired(store, client)
    assert client.get("/inbox", headers=headers).json() == {"items": []}
