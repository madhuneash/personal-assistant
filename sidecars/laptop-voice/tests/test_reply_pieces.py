import json

from voice_assistant import ANSWER_CHARS, reply_pieces

ANSWER = "Milk went from one pound ten to one pound twenty over the year, about a ten percent rise. " * 2


def text(s):
    return "data: " + json.dumps({"object": "chat.completion.chunk", "choices": [{"delta": {"content": s}}]})


def tool(name="list_bill_items"):
    return "data: " + json.dumps({"tool": name, "status": "running"})


def test_short_preamble_then_tool_then_answer_is_kept():
    tools = []
    lines = [text("Let me check."), tool(), text(ANSWER), "data: [DONE]"]
    assert "".join(reply_pieces(lines, tools.append)) == "Let me check." + ANSWER
    assert tools == ["list_bill_items"]


def test_answer_repeated_beside_looping_tool_calls_is_said_once():
    assert len(ANSWER) >= ANSWER_CHARS
    tools = []
    lines = [tool(), text(ANSWER), tool(), text(ANSWER), tool(), text(ANSWER), "data: [DONE]"]
    assert "".join(reply_pieces(lines, tools.append)) == ANSWER
    assert tools == ["list_bill_items"]  # the looping call is not announced either


def test_stops_reading_once_the_answer_is_out():
    read = []

    def lines():
        for line in [text(ANSWER), tool(), text("never read")]:
            read.append(line)
            yield line

    assert "".join(reply_pieces(lines())) == ANSWER
    assert len(read) == 2


def test_short_answer_repeated_beside_tool_calls_is_said_once():
    short = "I couldn't find any."
    assert len(short) < ANSWER_CHARS
    lines = [text("I could"), text("n't find any."), tool(), text("I couldn't find any."), tool(),
             text("I couldn't "), text("find any!"), "data: [DONE]"]
    assert "".join(reply_pieces(lines)) == short


def test_a_step_that_starts_like_an_earlier_one_but_says_more_is_said_in_full():
    lines = [text("Let me check."), tool(), text("Let me check: "), text("you spent four pounds."), "data: [DONE]"]
    assert "".join(reply_pieces(lines)) == "Let me check.Let me check: you spent four pounds."


def test_system_prompt_stays_the_same_so_the_model_can_reuse_its_cache():
    from contextlib import contextmanager

    from voice_assistant import AgentClient

    sent = []

    class Client:
        @contextmanager
        def stream(self, method, url, json, headers):
            sent.append(json)

            class R:
                def raise_for_status(self):
                    pass

                def iter_lines(self):
                    return iter([text("Hi."), "data: [DONE]"])

            yield R()

    h = object.__new__(AgentClient)
    h.client, h.model, h.session, h.on_tool, h.voice_prompt = Client(), "m", "s", None, "Be brief."
    assert list(h.ask_stream("what time is it")) == ["Hi."]
    system, user = sent[0]["messages"]
    assert system == {"role": "system", "content": "Be brief."}  # no clock: it changes every minute
    assert user["role"] == "user" and user["content"].startswith("(Right now it is ")
    assert user["content"].endswith(")\nwhat time is it")


def test_ignores_comments_progress_and_bad_lines():
    lines = [": keepalive", "event: x", "data: {not json", "data: " + json.dumps({"object": "hermes.tool.progress"}),
             text("Hi."), "data: [DONE]", text("after done")]
    assert list(reply_pieces(lines)) == ["Hi."]
