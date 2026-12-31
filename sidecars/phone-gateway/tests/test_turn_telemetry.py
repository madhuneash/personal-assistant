"""A phone turn logs every stage's timing and the recogniser's confidence, and passes both through to the reply.
Timings and levels only: no words reach the metrics. Made-up speech."""
import threading

import numpy as np

from gateway import run_turn


class ScoredEngine:
    cfg = {"wake": {"phrase": "hello assistant", "also": []}}
    takes_context = True

    def __init__(self, said="how much did I spend", confidence=0.91):
        self.said, self.confidence, self.context, self.logged = said, confidence, None, None

    def transcribe_scored(self, audio):
        return self.said, self.confidence

    def who(self, audio):
        return None

    def reply(self, text, device_id, who=None, confidence=None, timer=None):
        self.context = {"confidence": confidence, "timer": timer}
        timer.tool_started()
        timer.tool_ended()
        yield "About forty pounds. "

    def synth(self, sentence):
        yield b"\x00\x00", 24000

    def metrics(self, **fields):
        self.logged = fields


class OldEngine:
    """An engine from before confidence and timings: plain transcribe, reply without context. Still works."""
    cfg = ScoredEngine.cfg

    def __init__(self):
        self.logged = None

    def transcribe(self, audio):
        return "hello there"

    def who(self, audio):
        return None

    def reply(self, text, device_id, who=None):
        yield "Hello. "

    def synth(self, sentence):
        yield b"\x00\x00", 24000

    def metrics(self, **fields):
        self.logged = fields


def turn(engine, typed=None):
    events = []
    run_turn(engine, np.ones(16000, dtype=np.int16), "phone-1", threading.Event(), lambda e, b=None: events.append(e),
             typed=typed)
    return events


def test_a_spoken_turn_logs_every_stage_and_the_confidence():
    engine = ScoredEngine()
    events = turn(engine)
    assert events[-1] == {"type": "done"}
    assert engine.context["confidence"] == 0.91 and engine.context["timer"] is not None
    logged = engine.logged
    for stage in ("stt_ms", "agent_reasoning_ms", "mcp_tool_ms", "tts_ms", "total_ms"):
        assert isinstance(logged[stage], int) and logged[stage] >= 0, stage
    assert logged["tool_calls"] == 1 and logged["stt_confidence"] == 0.91
    assert logged["total_ms"] >= logged["stt_ms"]
    assert not any(isinstance(v, str) and "spend" in v for v in logged.values())  # never the words


def test_typed_text_has_no_confidence():
    engine = ScoredEngine()
    turn(engine, typed="how much did I spend")
    assert engine.context["confidence"] is None and engine.logged["stt_confidence"] is None


def test_an_engine_without_scores_still_answers():
    engine = OldEngine()
    events = turn(engine)
    assert {"type": "reply", "text": "Hello."} in events
    assert engine.logged["stt_confidence"] is None and "total_ms" in engine.logged
