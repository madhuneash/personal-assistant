"""Stop spoken replies that ask for passwords, codes or keys. A backstop: it does not rely on the model."""
from __future__ import annotations

import re

SECRET = (r"(?:pass ?words?|passcodes?|pass phrases?|pin(?: number)?\b|otp\b|cvv\b|(?:api|secret|private|recovery) keys?|"
          r"card number|(?:verification|security|access|one[- ]time|authentication|recovery|\d+[- ](?:digit|character|letter))"
          r" code|log ?in details|credentials)")
GIVE = r"(?:send|give|tell|share|read(?: out)?|say|provide|paste|type|enter|dictate|spell(?: out)?)"
REQUESTS = [re.compile(p, re.I) for p in (
    rf"\b{GIVE}\b[^.?!]{{0,60}}\b(?:me|us|here)\b",  # "...and send it to me"
    rf"\b(?:what(?:'s| is| are)|may i have|can i have|can you {GIVE}|could you {GIVE}|please {GIVE})\b[^.?!]{{0,30}}\byour\b",
    rf"\b(?:i(?:'ll| will| would|'d)? (?:need|require)|i(?:'m| am) asking for)\b",
)]
NEGATED = re.compile(r"\b(?:never|don't|do not|should not|shouldn't|won't|will not|can't|cannot|no need to)\b[^.?!]{0,30}"
                     rf"\b(?:{GIVE}|need|require|ask)", re.I)
WARNING = "Please don't tell me any passwords or codes. Type them only into the official site yourself. "
_SENTENCE = re.compile(r".*?(?:[.!?](?=\s)|\n)\s*", re.S)


def asks_for_secret(sentence: str) -> bool:
    text = sentence.replace("’", "'")
    if not re.search(SECRET, text, re.I) or NEGATED.search(text):
        return False
    return any(p.search(text) for p in REQUESTS)


def guard(pieces):
    """Pass a streamed reply through sentence by sentence, replacing any that ask for a secret."""
    buffer, warned = "", False

    def check(sentence: str) -> str:
        nonlocal warned
        if not asks_for_secret(sentence):
            return sentence
        first, warned = not warned, True
        return WARNING if first else ""

    for piece in pieces:
        buffer += piece
        while match := _SENTENCE.match(buffer):
            out = check(match.group())
            buffer = buffer[match.end():]
            if out:
                yield out
    if buffer and (out := check(buffer)):
        yield out
