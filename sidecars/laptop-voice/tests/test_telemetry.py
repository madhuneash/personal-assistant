"""Stage timings: speech to text, the agent, its tools, speech making and the whole turn, with a fake clock."""
import json

from telemetry import StageTimer
from voice_assistant import reply_pieces, speech_confidence


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def text(s):
    return "data: " + json.dumps({"object": "chat.completion.chunk", "choices": [{"delta": {"content": s}}]})


def test_stages_add_up():
    clock = Clock()
    timer = StageTimer(clock)
    with timer.stage("stt_ms"):
        clock.t += 0.4

    def lines():
        clock.t += 1.0  # the agent thinks
        yield "data: " + json.dumps({"tool": "spending_total", "status": "running"})
        clock.t += 0.2
        yield "data: " + json.dumps({"object": "hermes.tool.progress"})  # progress is not the tool's end
        clock.t += 0.3  # the tool works
        yield text("You spent about forty pounds.")
        clock.t += 0.1
        yield "data: [DONE]"

    for _ in timer.timed(reply_pieces(lines(), timer=timer)):
        with timer.stage("tts_ms"):
            clock.t += 0.25
    f = timer.fields()
    assert f["stt_ms"] == 400
    assert f["mcp_tool_ms"] == 500
    assert f["agent_reasoning_ms"] == 1100  # 1.6 s waiting, less 0.5 s of tool
    assert f["tts_ms"] == 250
    assert f["tool_calls"] == 1
    assert f["total_ms"] == 2250
    assert set(f) == {"stt_ms", "agent_reasoning_ms", "mcp_tool_ms", "tool_calls", "tts_ms", "total_ms"}


def test_two_tools_in_a_row_are_both_counted():
    clock = Clock()
    timer = StageTimer(clock)
    timer.tool_started()
    clock.t += 0.2
    timer.tool_started()
    clock.t += 0.3
    assert timer.fields()["mcp_tool_ms"] == 500 and timer.fields()["tool_calls"] == 2


def test_speech_confidence():
    class Seg:
        def __init__(self, text, logprob, no_speech):
            self.text, self.avg_logprob, self.no_speech_prob = text, logprob, no_speech

    assert speech_confidence([]) is None
    assert speech_confidence([Seg("how much did I spend", 0.0, 0.0)]) == 1.0
    sure = speech_confidence([Seg("how much did I spend", -0.1, 0.01)])
    noisy = speech_confidence([Seg("how much", -1.5, 0.6)])
    assert sure > 0.85 and noisy < 0.2
