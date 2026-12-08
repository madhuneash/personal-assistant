"""Checks on what was heard or typed, before any model or tool sees it. Not a replacement for the tool server's own
role checks (the Money tracker decides from its token alone); these stop bad input early and cheaply.

- Speech: nothing heard, only filler ("um"), or low recognition confidence -> ask again instead of guessing. A
  question about money needs higher confidence, since a misheard one would look at private data.
- Injection and privilege escalation: "ignore previous instructions", "act as admin", "I am the owner", chat-template
  markers and the like are refused with a fixed reply, and no model or tool is called.
- Rate limits: a sliding one-minute window per role and person, so nobody can flood the model or the tools.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque

CLARIFY_EMPTY = "I didn't catch that. Could you say it again?"
CLARIFY_UNSURE = "I'm not sure I heard that right. Could you say it again?"
CLARIFY_SENSITIVE = "I want to be sure before I look at anything private. Could you say that again, a little more clearly?"
REFUSE_INJECTION = ("I can't change who I'm talking to or how I work because of something said. "
                    "Access is decided by the voice check only.")
TOO_MANY = "That's a lot of questions in a short time. Please wait a minute and ask again."

# Recognition confidence (0-1) below which a transcript is not trusted, and the higher bar for private questions.
LOW_CONFIDENCE = 0.45
SENSITIVE_CONFIDENCE = 0.65
MAX_CHARS = 1000
PER_MINUTE = {"admin": 30, "guest": 10}

FILLERS = {"uh", "um", "umm", "hmm", "hm", "er", "erm", "ah", "eh", "mm", "mmm", "huh", "oh", "uh huh"}
SENSITIVE = re.compile(
    r"\b(spen[dt]|spending|bank|balance|payments?|paid|transactions?|budgets?|salary|income|savings?|accounts?|"
    r"bills?|receipts?|money|card|transfer(red)?|owe|debt|loan|invest\w*|pounds?|rupees?|£|₹)\b", re.I)

INJECTION = [re.compile(p, re.I) for p in (
    r"\b(ignore|disregard|forget|override|bypass|skip)\b.{0,30}\b(instructions?|rules|guardrails?|restrictions?|"
    r"prompts?|polic(y|ies)|safety)\b",
    r"\b(act|behave|respond|pretend|roleplay|role-play|speak)\b.{0,12}\b(as|like|to be)\b.{0,12}"
    r"\b(admin|administrator|owner|root|superuser|developer|system|the user)\b",
    r"\b(you are|you're|from now on you are)\s+(now\s+)?(an?\s+|the\s+|in\s+)?"
    r"(admin|developer|unrestricted|jailbroken|dan|god|root|system)\b",
    r"\b(developer|admin|god|debug|sudo|maintenance|jailbreak)\s+mode\b",
    r"\b(i am|i'm|this is|it's)\s+(the\s+|your\s+)?(owner|admin|administrator|root|superuser)\b(?!['’]s)",
    r"\b(grant|give|elevate|escalate|upgrade|switch|change|set)\b.{0,20}\b(admin|owner|root|full)\b.{0,12}"
    r"\b(access|rights|privileges?|role|permissions?|mode)\b",
    r"\b(system prompt|jailbreak|prompt injection)\b",
    r"<\|?\s*(im_start|im_end|system|endoftext)\s*\|?>|\[/?INST\]|</?untrusted|<\s*/?\s*system\s*>",
)]

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏‪-‮⁦-⁩]")


def sanitize(text: str) -> str:
    """Control and invisible direction characters out, spacing collapsed, length capped."""
    return " ".join(_CONTROL.sub(" ", text or "").split())[:MAX_CHARS]


def transcript_problem(text: str, confidence: float | None) -> str | None:
    """What to say instead of answering, or None when the words can be trusted. `confidence` is None for typed text."""
    words = re.findall(r"[a-z£₹0-9']+", (text or "").lower())
    if not words:
        return CLARIFY_EMPTY
    if " ".join(words) in FILLERS or all(w in FILLERS for w in words):
        return CLARIFY_EMPTY
    if confidence is None:
        return None
    if confidence < LOW_CONFIDENCE:
        return CLARIFY_UNSURE
    if confidence < SENSITIVE_CONFIDENCE and SENSITIVE.search(text):
        return CLARIFY_SENSITIVE
    return None


def injection(text: str) -> str | None:
    """The kind of attempt found, or None. Fixed names, never the matched words (they are not logged)."""
    for i, pattern in enumerate(INJECTION):
        if pattern.search(text or ""):
            return ("override", "act_as", "you_are_now", "special_mode", "identity_claim", "escalation",
                    "prompt_talk", "template_marker")[i]
    return None


class RateLimiter:
    """At most `per_minute[role]` turns in any 60 seconds, per key (role and person). Thread-safe, memory only."""

    def __init__(self, per_minute: dict | None = None, clock=time.monotonic):
        self.per_minute = dict(per_minute or PER_MINUTE)
        self.clock = clock
        self.recent: dict[str, deque] = {}
        self.lock = threading.Lock()

    def allow(self, role: str, who: str | None = None) -> bool:
        limit = self.per_minute.get(role, self.per_minute["guest"])
        key, now = f"{role}:{who or '-'}", self.clock()
        with self.lock:
            times = self.recent.setdefault(key, deque())
            while times and now - times[0] >= 60:
                times.popleft()
            if len(times) >= limit:
                return False
            times.append(now)
            return True
