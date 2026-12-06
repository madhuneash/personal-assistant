"""Wake on a phrase by transcribing short bursts of speech on this PC.

Used when the small keyword detector cannot follow the speaker. Privacy: nearby speech is transcribed in
memory to look for the phrase. Anything that is not the phrase is dropped at once: never shown, logged,
saved or sent.
"""
from __future__ import annotations

import re
from collections import deque

import numpy as np

SR = 16000
END_SILENCE_S = 0.6
MIN_SPEECH_S = 0.3
MAX_SEGMENT_S = 12.0
PRE_ROLL_FRAMES = 5  # keep a little audio from before speech was noticed


def match_wake(text: str, phrases: list[str], anywhere: bool = False) -> str | None:
    """None if there is no wake phrase, else whatever was said after it (may be empty).

    Normally the phrase must open the utterance, so talking *about* it does not wake. `anywhere` is for
    interrupting while the assistant's own voice is also in the microphone.
    """
    tokens = [(m.group().lower(), m.end()) for m in re.finditer(r"[A-Za-z']+", text)]
    words = [w for w, _ in tokens]
    for phrase in phrases:
        want = phrase.lower().split()
        for start in range(len(words) - len(want) + 1 if anywhere else min(1, len(words))):
            if words[start:start + len(want)] == want:
                return text[tokens[start + len(want) - 1][1]:].lstrip(" ,.!?;:-").strip()
    return None


class SttWake:
    """Same feed()/reset() shape as the keyword detector. After feed() returns True, `remainder` holds what
    followed the phrase and `audio` the whole utterance (for recognising who spoke)."""

    def __init__(self, cfg: dict, transcribe, level, noise_floor):
        w = cfg["wake"]
        self.phrases = [w["phrase"], *w.get("also", [])]
        self.margin = float(cfg["audio"]["speech_margin_db"])
        self.transcribe, self.level, self.noise_floor = transcribe, level, noise_floor
        self.levels = deque(maxlen=100)  # last 8 s of loudness, numbers only; pauses give the room level
        self.anywhere = False
        self.remainder, self.audio = "", None
        self.reset()

    def reset(self) -> None:
        self.pre: deque = deque(maxlen=PRE_ROLL_FRAMES)
        self.frames: list = []
        self.silent_s = self.speech_s = 0.0

    def feed(self, frame: np.ndarray) -> bool:
        secs, level = len(frame) / SR, self.level(frame)
        self.levels.append(level)
        loud = level > self.noise_floor(list(self.levels)) + self.margin
        if not self.frames:
            if not loud:
                self.pre.append(frame)
                return False
            self.frames = [*self.pre, frame]
            self.speech_s, self.silent_s = secs, 0.0
            return False
        self.frames.append(frame)
        if loud:
            self.speech_s += secs
            self.silent_s = 0.0
        else:
            self.silent_s += secs
        if self.silent_s < END_SILENCE_S and sum(map(len, self.frames)) < MAX_SEGMENT_S * SR:
            return False
        audio, spoke = np.concatenate(self.frames), self.speech_s
        self.reset()
        if spoke < MIN_SPEECH_S:
            return False
        remainder = match_wake(self.transcribe(audio), self.phrases, self.anywhere)
        if remainder is None:
            return False  # the audio and its text go out of scope here
        self.remainder, self.audio = remainder, audio
        return True
