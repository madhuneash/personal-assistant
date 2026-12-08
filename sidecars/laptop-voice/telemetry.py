"""Stage timings for one voice turn, so slow or failing stages show up in the metrics log.

stt_ms: speech to text. agent_reasoning_ms: waiting on the agent for reply text, less the time its tools took.
mcp_tool_ms: from a tool call starting to the agent's next word or step (the Money tracker and other tools).
tts_ms: making speech from the reply. total_ms: the whole turn. Timings only: never words or audio.
"""
from __future__ import annotations

import time
from contextlib import contextmanager


class StageTimer:
    def __init__(self, clock=time.perf_counter):
        self.clock = clock
        self.start = clock()
        self.ms = {"stt_ms": 0.0, "agent_wait_ms": 0.0, "mcp_tool_ms": 0.0, "tts_ms": 0.0}
        self.tool_calls = 0
        self._tool_since: float | None = None

    @contextmanager
    def stage(self, name: str):
        t = self.clock()
        try:
            yield
        finally:
            self.add(name, (self.clock() - t) * 1000)

    def add(self, name: str, ms: float) -> None:
        self.ms[name] = self.ms.get(name, 0.0) + ms

    def tool_started(self) -> None:
        self.tool_ended()  # a tool straight after another: the first one is over
        self._tool_since = self.clock()
        self.tool_calls += 1

    def tool_ended(self) -> None:
        if self._tool_since is not None:
            self.add("mcp_tool_ms", (self.clock() - self._tool_since) * 1000)
            self._tool_since = None

    def timed(self, pieces):
        """Pass a reply stream through, counting the time spent waiting for each piece as the agent's."""
        it = iter(pieces)
        while True:
            t = self.clock()
            try:
                piece = next(it)
            except StopIteration:
                self.add("agent_wait_ms", (self.clock() - t) * 1000)
                return
            self.add("agent_wait_ms", (self.clock() - t) * 1000)
            yield piece

    def fields(self) -> dict:
        self.tool_ended()
        tool = self.ms["mcp_tool_ms"]
        return {"stt_ms": round(self.ms["stt_ms"]),
                "agent_reasoning_ms": round(max(0.0, self.ms["agent_wait_ms"] - tool)),
                "mcp_tool_ms": round(tool), "tool_calls": self.tool_calls,
                "tts_ms": round(self.ms["tts_ms"]), "total_ms": round((self.clock() - self.start) * 1000)}
