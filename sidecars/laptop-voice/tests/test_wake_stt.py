import numpy as np

from wake_stt import SttWake, match_wake

PHRASES = ["hello assistant", "hello assistance"]


def test_matching():
    assert match_wake("Hello Assistant.", PHRASES) == ""
    assert match_wake("Hello, Assistant, what time is it?", PHRASES) == "what time is it?"
    assert match_wake("Hello Assistance what's the date", PHRASES) == "what's the date"
    for said in ("", "Hello Robin.", "I said hello Assistant to him", "Assistant", "Hello there"):
        assert match_wake(said, PHRASES) is None, said
    assert match_wake("and the weather is fine hello assistant stop", PHRASES, anywhere=True) == "stop"


def make(text):
    heard = []
    cfg = {"wake": {"phrase": "hello assistant"}, "audio": {"speech_margin_db": 9.0}}

    def transcribe(audio):
        heard.append(len(audio))
        return text

    level = lambda f: -20.0 if np.abs(f).max() > 100 else -60.0
    return SttWake(cfg, transcribe, level, lambda levels: -60.0), heard


QUIET, LOUD = np.zeros(1280, np.int16), np.full(1280, 3000, np.int16)


def run(wake, frames):
    return [wake.feed(f) for f in frames]


def test_wakes_once_after_the_speaker_pauses():
    wake, heard = make("Hello Assistant, tell me the time")
    fired = run(wake, [QUIET] * 10 + [LOUD] * 15 + [QUIET] * 10)
    assert sum(fired) == 1 and wake.remainder == "tell me the time" and len(heard) == 1 and len(wake.audio) > 15 * 1280


def test_silence_and_clicks_are_never_transcribed():
    wake, heard = make("Hello Assistant")
    assert not any(run(wake, [QUIET] * 30 + [LOUD] + [QUIET] * 20)) and heard == []


def test_other_speech_is_dropped():
    wake, heard = make("did you see the match")
    assert not any(run(wake, [LOUD] * 10 + [QUIET] * 10)) and wake.audio is None and wake.remainder == ""


def test_a_noisy_room_does_not_leave_it_stuck_listening():
    from voice_assistant import noise_floor

    wake, heard = make("Hello Assistant")
    wake.level = lambda f: -20.0 if np.abs(f).max() > 100 else -42.0  # background louder than the default floor
    wake.noise_floor = noise_floor
    assert sum(run(wake, [QUIET] * 15 + [LOUD] * 12 + [QUIET] * 12)) == 1 and len(heard) == 1
