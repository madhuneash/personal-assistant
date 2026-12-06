"""Say a short update when a reply keeps the user waiting in silence."""
from __future__ import annotations

import random
import threading
import time

from waitplan import TOOL_PHRASES

FIRST = ("One moment please.",)
LATER = ("Still working on it.", "This is taking a little longer.")
MAX_UPDATES = 3


class WaitUpdates:
    """Use around the code that produces a reply. `speaker` needs say(text) and busy().

    `since` is when the user stopped speaking. An update is spoken after `first_s` of silence, then
    every `repeat_s` while silence continues, including pauses in the middle of a reply (a web search).
    """

    def __init__(self, speaker, first_s: float = 2.0, repeat_s: float = 7.0, since: float | None = None,
                 gap_s: float = 2.0, phrases: tuple = FIRST):
        self.gap_s = gap_s
        self.phrases = phrases
        self.pending_gap = False  # an update was spoken and the reply has not paused for it yet
        self.holding = False
        self.speaker, self.first_s, self.repeat_s = speaker, first_s, repeat_s
        self.quiet_since = since or time.time()
        self.count = 0
        self.spoke_at = 0.0
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._watch, daemon=True)

    def _watch(self) -> None:
        while not self.done.wait(0.1):
            now = time.time()
            if self.speaker.busy():
                self.quiet_since = now
            elif not self.holding and self.count < MAX_UPDATES and now - self.quiet_since >= (self.first_s if not self.count else self.repeat_s):
                self._update(random.choice(LATER if self.count else self.phrases))

    def _update(self, phrase: str) -> None:
        self.speaker.say(phrase)
        self.count += 1
        self.pending_gap = True
        self.spoke_at = self.quiet_since = time.time()

    def on_tool(self, name: str) -> None:
        """The brain started a tool, so this will take a while: say what is happening, once."""
        phrase = TOOL_PHRASES.get(name)
        if (phrase and self.first_s > 0 and self.count < MAX_UPDATES and not self.speaker.busy()
                and time.time() - self.spoke_at > 4.0):
            self._update(phrase)

    def before_reply(self) -> None:
        """Call before speaking part of the reply: after an update, leave a natural pause first."""
        if not self.pending_gap:
            return
        self.holding = True
        while self.speaker.busy():
            time.sleep(0.05)
        # quiet_since is when the update stopped playing, so a reply that arrives late is not held again
        time.sleep(max(0.0, self.quiet_since + self.gap_s - time.time()))
        self.pending_gap = self.holding = False
        self.quiet_since = time.time()

    def __enter__(self):
        if self.first_s > 0:  # 0 switches updates off
            self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.done.set()
        if self.thread.is_alive():
            self.thread.join()
