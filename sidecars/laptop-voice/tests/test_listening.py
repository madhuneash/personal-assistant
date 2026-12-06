import time

import numpy as np

from voice_assistant import FRAME, Speaker, record_utterance

CFG = {"audio": {"speech_margin_db": 9.0, "end_silence_s": 0.3, "max_record_s": 5, "start_timeout_s": 0.05}}


def frame(db):
    return np.full(FRAME, int(32768 * 10 ** (db / 20)), np.int16)


class Mic:
    def __init__(self, frames):
        self.frames = frames

    def read(self, timeout=0.5):
        return self.frames.pop(0) if self.frames else frame(-60)


def heard(levels, strict):
    audio = record_utterance(Mic([frame(x) for x in levels]), CFG, -60.0, strict=strict)
    return 0 if audio is None else len(audio) // FRAME


def test_background_talk_starts_a_normal_recording_but_not_a_follow_up():
    assert heard([-46] * 8, strict=False) > 0
    assert heard([-46] * 8, strict=True) == 0


def test_clear_speech_starts_a_follow_up_and_soft_endings_are_kept():
    assert heard([-25] * 5 + [-48] * 5, strict=True) >= 10


def test_one_loud_click_does_not_start_a_follow_up():
    assert heard([-10, -60, -60, -60], strict=True) == 0


class FakeSpeaker(Speaker):
    """Real queueing and playback logic; synthesis takes 0.1 s and 'playing' takes 0.3 s per sentence."""

    def __init__(self):
        self.enabled, self.generation, self.speaking, self.writes = True, 0, "", []
        self.start()

    def synth(self, text):
        time.sleep(0.1)
        return [(np.full(3000, len(text), np.int16), 10000)]

    def open_output(self, rate, dtype):
        writes = self.writes

        class Stream:
            def write(self, data):
                writes.append((time.time(), int(data[0, 0])))
                time.sleep(len(data) / rate)

            def stop(self):
                pass

            abort = close = stop

        return Stream()


def wait(speaker, limit=5.0):
    end = time.time() + limit
    while speaker.busy() and time.time() < end:
        time.sleep(0.01)
    assert not speaker.busy()


def test_sentences_follow_in_order_without_waiting_to_be_made():
    s = FakeSpeaker()
    for sentence in ("a", "bb", "ccc"):
        s.say(sentence)
    wait(s)
    spoken = [(t, v) for t, v in s.writes if v]
    assert [v for _, v in spoken] == sorted(v for _, v in spoken) and {v for _, v in spoken} == {1, 2, 3}
    starts = [next(t for t, v in spoken if v == n) for n in (1, 2, 3)]
    assert max(b - a for a, b in zip(starts, starts[1:])) < 0.48  # 0.4 s of audio and pause, not 0.5 with making


def test_stop_cuts_playback_and_drops_the_rest():
    s = FakeSpeaker()
    for sentence in ("a", "bb", "ccc", "dddd", "eeeee"):
        s.say(sentence)
    time.sleep(0.25)
    s.stop()
    wait(s, 1.0)
    time.sleep(0.4)
    assert {v for _, v in s.writes if v} == {1}
    s.say("ffffff")  # and it still speaks afterwards
    wait(s)
    assert 6 in {v for _, v in s.writes}
