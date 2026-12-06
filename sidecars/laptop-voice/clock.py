"""Tell the model what time it is: it has no clock of its own. Uses this PC's clock and time zone."""
from __future__ import annotations

from datetime import datetime


def clock_line(now: datetime | None = None) -> str:
    now = now or datetime.now().astimezone()
    return (f"Right now it is {now:%A} {now.day} {now:%B %Y}, {now.hour % 12 or 12}:{now:%M} "
            f"{'pm' if now.hour >= 12 else 'am'} ({now.tzname()}). Answer questions about the time or date from "
            "this line, without searching.")
