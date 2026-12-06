"""Checks for speech_text. Run: .venv\\Scripts\\python.exe test_speech_text.py"""
from speech_text import CODE_NOTE, SentenceStream, speakable


def spoken(reply: str, step: int = 3) -> str:
    s, out = SentenceStream(), []
    for i in range(0, len(reply), step):
        out += s.feed(reply[i:i + step])
    return " ".join(out + s.flush())


CASES = {
    "**Paris** is the *capital*.": "Paris is the capital.",
    "## Options\n- `web_search` & memory\n- 50% done 🎉": "Options web search and memory 50 percent done",
    "Pi is 3.14, and it's 21°C. Cost is £5.": "Pi is 3.14, and it's 21 degrees Celsius. Cost is £5.",
    "See [the docs](https://example.com/x) or https://www.bbc.co.uk/news.": "See the docs or a link to bbc.co.uk.",
    "Here it is:\n```python\nprint('hi')\n```\nDone.": f"Here it is: {CODE_NOTE} Done.",
    "<think>hidden. stuff</think>2 + 2 = 4.": "2 plus 2 equals 4.",
    "Unclosed:\n```py\nx = 1": f"Unclosed: {CODE_NOTE}",
    "The meeting is 15/1 at 21h 30m.": "The meeting is 15th January at 9:30 pm.",
    "Due 3/2, or 22/11/2026, or 2026-01-01.": "Due 3rd February, or 22nd November 2026, or 1st January 2026.",
    "It takes 2h 30m, about 1h 1m.": "It takes 2 hours 30 minutes, about 1 hour 1 minute.",
    "Wait 5h, then 30m, 10 mins and 45s.": "Wait 5 hours, then 30 minutes, 10 minutes and 45 seconds.",
    "Start at 21:30, end 00:15, not 9:30 pm.": "Start at 9:30 pm, end 12:15 am, not 9:30 pm.",
    "Open 24/7 with 1/2 price, £5m, in the 1990s.": "Open 24/7 with 1/2 price, £5 million, in the 1990s.",
}

def test_spoken_cases():
    failed = []
    for given, want in CASES.items():
        for step in (1, 3, 1000):
            got = spoken(given, step)
            if got != want:
                failed.append(f"step={step} {given!r}: want {want!r}, got {got!r}")
    assert not failed, "\n".join(failed)


def test_nothing_speakable():
    assert speakable("***") == ""
