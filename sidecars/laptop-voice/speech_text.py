"""Turn a streamed model reply into sentences a person would actually say aloud.

The screen keeps the original reply; only what goes to text-to-speech is cleaned.
"""
from __future__ import annotations

import re
import unicodedata

CODE_NOTE = "I've put the code on the screen."

_FENCE = re.compile(r"```.*?```", re.S)
_THINK = re.compile(r"<think>.*?</think>", re.S)
# A sentence ends at . ! ? followed by whitespace, or at a line break. "3.14" stays whole.
_SENTENCE = re.compile(r"(.*?(?:[.!?](?=\s)|\n))\s*", re.S)

_WORDS = [  # symbols that carry meaning get said as words
    (r"°\s*C\b", " degrees Celsius"), (r"°\s*F\b", " degrees Fahrenheit"), (r"°", " degrees"),
    (r"(?<=\d)\s*%", " percent"), (r"\s*&\s*", " and "), (r"(?<=\d)\s*[×*]\s*(?=\d)", " times "),
    (r"(?<=\d)\s*÷\s*(?=\d)", " divided by "), (r"(?<=\d)\s*\+\s*(?=\d)", " plus "),
    (r"(?<=\d)\s+-\s+(?=\d)", " minus "), (r"(?<=\d)\s*[-–]\s*(?=\d)", " to "),
    (r"\s*=\s*", " equals "), (r"~\s*(?=\d)", "about "), (r"\be\.g\.", "for example"), (r"\bi\.e\.", "that is"),
    (r"\s*(->|→|=>)\s*", " to "), (r"#(?=\d)", "number "),
]


_MONTHS = ("January February March April May June July August September October November December").split()


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 < n % 100 < 14 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _date(day: int, month: int, year: str | None) -> str:
    return f"{_ordinal(day)} {_MONTHS[month - 1]}" + (f" {year}" if year else "")


def _clock(h: int, m: int) -> str:
    return f"{h % 12 or 12}{f':{m:02d}' if m else ''} {'pm' if h >= 12 else 'am'}"


def _count(n: str, unit: str) -> str:
    return f"{n} {unit}{'' if n == '1' else 's'}"


def _is_decade(m: re.Match) -> bool:
    """'1990s' or 'the 90s' are decades, not seconds."""
    return bool(re.fullmatch(r"(1[89]|20)\d0", m[1])) or m.string[:m.start()].lower().endswith("the ")


def _slash_date(m: re.Match) -> str:
    """UK day/month. Without a year, only when it can't easily be a fraction (day over 12, or a date word first)."""
    cue, day, month, year = m.group(1) or "", int(m.group(2)), int(m.group(3)), m.group(4)
    if not (1 <= day <= 31 and 1 <= month <= 12) or (day, month, year) == (24, 7, None):
        return m.group(0)
    if not (year or cue or day > 12):
        return m.group(0)
    return cue + _date(day, month, year)


def _iso_date(m: re.Match) -> str:
    year, month, day = m.group(1), int(m.group(2)), int(m.group(3))
    return _date(day, month, year) if 1 <= month <= 12 and 1 <= day <= 31 else m.group(0)


def _h_and_m(m: re.Match) -> str:
    """'21h 30m' is a clock time; '2h 30m', or anything after 'takes/for/in', is a length of time."""
    cue, h, mins = m.group(1) or "", int(m.group(2)), int(m.group(3))
    if not cue and 13 <= h <= 23 and mins < 60:
        return _clock(h, mins)
    return cue + _count(str(h), "hour") + (f" {_count(str(mins), 'minute')}" if mins else "")


def dates_and_times(t: str) -> str:
    t = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", _iso_date, t)
    t = re.sub(r"(?i)(\b(?:on|by|from|until|till|since|before|after|date:?|due)\s+)?(?<![\d/])(\d{1,2})/(\d{1,2})"
               r"(?:/(\d{4}|\d{2}))?(?![\d/])", _slash_date, t)
    t = re.sub(r"(?i)(\b(?:takes?|took|lasts?|for|in|about|within|duration:?)\s+)?\b(\d{1,3})\s?h(?:rs?|ours?)?\s?"
               r"(\d{1,2})\s?m(?:ins?|inutes?)?\b", _h_and_m, t)
    t = re.sub(r"\b(1[3-9]|2[0-3]|0\d):([0-5]\d)(?::[0-5]\d)?\b(?!\s*[ap]\.?m)",
               lambda m: _clock(int(m[1]), int(m[2])), t)
    t = re.sub(r"([£$€]\s?\d+(?:\.\d+)?)\s?m\b", r"\1 million", t)
    for unit, word in ((r"(?:h|hrs?)", "hour"), (r"\s?(?:mins?)", "minute"), (r"m", "minute"),
                       (r"(?:s|\s?secs?)", "second")):
        t = re.sub(rf"(?<![\w.])(\d+(?:\.\d+)?){unit}\b(?!')",
                   lambda m, w=word: m[0] if w == "second" and _is_decade(m) else _count(m[1], w), t)
    t = re.sub(r"\bkm/h\b", "kilometres per hour", t)
    t = re.sub(r"\band/or\b", "and or", t)
    return re.sub(r"(?<=[A-Za-z])/(?=[A-Za-z])", " or ", t)


def speakable(text: str) -> str:
    """Remove markdown and symbols from one piece of text. Returns '' if nothing is left to say."""
    t = _FENCE.sub(f" {CODE_NOTE} ", text)
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)             # [label](url) -> label
    t = re.sub(r"https?://(?:www\.)?([^/\s)]+)\S*?(?=[.,!?]?(?:\s|$))", r"a link to \1", t)
    t = re.sub(r"(?m)^\s*(?:[-*+•]|\d+[.)]|#{1,6}|>)\s+", "", t)  # list, heading and quote markers
    t = re.sub(r"(?m)^\s*\|?[\s:|-]{3,}\|?\s*$", "", t)           # table rules
    t = re.sub(r"(?<=\w)_(?=\w)", " ", t)                         # web_search -> web search
    t = dates_and_times(t)
    for pattern, word in _WORDS:
        t = re.sub(pattern, word, t)
    t = re.sub(r"[*_`~#|<>\[\]{}\\^]+", " ", t)                   # leftover markup
    t = "".join(c for c in t if unicodedata.category(c) not in ("So", "Sk", "Cs", "Co", "Cn")
                and c not in "️‍")                      # emoji and pictographs
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"\s+([.,!?;:])", r"\1", t)
    return t if re.search(r"\w", t) else ""


class SentenceStream:
    """Feed streamed pieces in; get back cleaned sentences. Code blocks are never read out."""

    def __init__(self) -> None:
        self.buf = ""

    def feed(self, piece: str) -> list[str]:
        self.buf = _THINK.sub("", self.buf + piece)
        self.buf = _FENCE.sub(f"{CODE_NOTE}\n", self.buf)
        # Hold back anything after a code fence or think tag that has not closed yet.
        cut = min((i for i in (self.buf.find("```"), self.buf.find("<think>")) if i >= 0), default=len(self.buf))
        ready, held = self.buf[:cut], self.buf[cut:]
        out = []
        while (m := _SENTENCE.match(ready)):
            out.append(speakable(m.group(1)))
            ready = ready[m.end():]
        self.buf = ready + held
        return [s for s in out if s]

    def flush(self) -> list[str]:
        rest = self.buf.split("<think>")[0]
        if "```" in rest:  # unterminated code block
            rest = rest.split("```")[0] + " " + CODE_NOTE
        self.buf = ""
        s = speakable(rest)
        return [s] if s else []
