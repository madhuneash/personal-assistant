"""Choose what to say while someone waits, and when, from the kind of request and how long that kind has taken.

Plain rules and measured history: asking the model to predict its own delay would add to the delay.
Times are seconds from when the user stopped speaking, so they include transcription (about 1.2 s).
"""
from __future__ import annotations

import json
import re
import statistics
from collections import defaultdict, deque
from pathlib import Path

# kind: (pattern, phrases, first guess of seconds until the reply starts)
KINDS = {
    "quick": (r"^(what('s| is) (the )?(time|date|day)|what time|hello|hi|hey|how are you|thank)", ("One moment please.",), 1.8),
    "memory": (r"\b(did (we|i)|we talk|we chat|earlier|last time|remember|my notes?|yesterday|i (said|asked|told))\b",
               ("Let me think back.", "Let me check what we said."), 3.0),
    "search": (r"\b(weather|news|latest|today'?s|search|look up|price|score|who won|stock|this week(end)?|current)\b",
               ("Let me look that up.", "Let me check that for you."), 4.5),
    "maths": (r"\b(calculate|calculation|solve|convert|percent|how long|how much is|how many|arrive|plus|minus|divided|"
              r"multipl\w*|average)\b|\d+\s*(?:[-+*/x%]|times)\s*\d+|\d[^?]*\b\d[^?]*\b(?:hours?|minutes?|days?|pounds?)\b",
              ("Let me work that out.",), 8.0),  # answered with reasoning on, which takes longer
    "code": (r"\b(code|program|script|function|python|javascript)\b", ("Let me put that together.",), 3.5),
    "explain": (r"\b(how (do|can|to|does)|explain|why|steps|recipe|help me|tell me about|plan|compare)\b",
                ("Good question, one moment.", "Let me think about that."), 2.6),
    "other": (r"", ("One moment please.",), 2.2),
}
TOOL_PHRASES = {"web_search": "I'm searching the web.", "web_extract": "I'm reading the page.",
                "session_search": "I'm checking our earlier chats.", "memory": "I'm checking my notes."}


def kind_of(text: str) -> str:
    said = " ".join(text.lower().split())
    return next(kind for kind, (pattern, _, _) in KINDS.items() if re.search(pattern, said))


def needs_reasoning(text: str) -> bool:
    """Sums and time or money arithmetic: the model gets these wrong when it answers straight away."""
    return kind_of(text) == "maths"


class WaitPlanner:
    """`history_file` is the voice metrics log; only the kind and a number of seconds are read from it."""

    def __init__(self, history_file: Path | None = None):
        self.seen: dict = defaultdict(lambda: deque(maxlen=20))
        if history_file and Path(history_file).exists():
            for line in Path(history_file).read_text(encoding="utf-8").splitlines()[-500:]:
                try:
                    row = json.loads(line)
                    self.record(row["wait_kind"], float(row["reply_after_s"]))
                except (ValueError, KeyError, TypeError):
                    continue

    def record(self, kind: str, seconds: float) -> None:
        if kind in KINDS and 0 < seconds < 120:
            self.seen[kind].append(seconds)

    def predict(self, kind: str) -> float:
        times = self.seen[kind]
        return statistics.median(times) if len(times) >= 3 else KINDS[kind][2]

    def plan(self, text: str) -> tuple[str, tuple, float]:
        """Return (kind, phrases, seconds of silence before saying one)."""
        kind = kind_of(text)
        expected = self.predict(kind)
        if expected >= 3.5:
            first = 1.2  # clearly going to take a while: say so as soon as the words are understood
        elif expected >= 2.0:
            first = 3.0  # only if it runs over what is normal for this kind
        else:
            first = 4.0
        return kind, KINDS[kind][1], first
