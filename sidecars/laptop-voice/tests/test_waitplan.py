import json
import time

from waiting import WaitUpdates
from waitplan import TOOL_PHRASES, WaitPlanner, kind_of


def test_kinds():
    for text, kind in (("What time is it?", "quick"), ("What did we talk about earlier?", "memory"),
                       ("What is the weather this weekend?", "search"), ("How long until I arrive?", "maths"),
                       ("Write a Python script", "code"), ("How do I make green tea?", "explain"),
                       ("Tell me a joke", "other")):
        assert kind_of(text) == kind, text


def test_slow_kinds_are_announced_sooner_and_history_changes_the_guess(tmp_path):
    log = tmp_path / "m.jsonl"
    log.write_text("\n".join(json.dumps({"wait_kind": "explain", "reply_after_s": 6.0}) for _ in range(3))
                   + "\nnot json\n", encoding="utf-8")
    fresh, learnt = WaitPlanner(), WaitPlanner(log)
    assert fresh.plan("what's the latest news")[2] < fresh.plan("tell me a joke")[2] < fresh.plan("what time is it")[2]
    assert learnt.plan("how do I make tea")[2] < fresh.plan("how do I make tea")[2]


class Speaker:
    def __init__(self):
        self.said = []

    def say(self, text):
        self.said.append(text)

    def busy(self):
        return False


def test_phrases_follow_the_request_and_the_tool():
    s = Speaker()
    with WaitUpdates(s, first_s=0.2, phrases=("Let me look that up.",)) as waiting:
        time.sleep(0.4)
        waiting.on_tool("web_search")  # just spoke: no second update on top
    assert s.said == ["Let me look that up."]
    s = Speaker()
    with WaitUpdates(s, first_s=5) as waiting:
        waiting.on_tool("web_search")
        waiting.on_tool("unknown_tool")
        assert waiting.pending_gap
    assert s.said == [TOOL_PHRASES["web_search"]]
