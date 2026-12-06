"""The admin's fixed-phrase modules, loaded according to features.yaml and presented to the router as one."""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


class Skills:
    def __init__(self, parts: dict):
        self.parts = parts  # name -> module object, in the order they are tried
        self.follow_up = None

    @property
    def pending(self):
        return next((p.pending for p in self.parts.values() if p.pending), None)

    @pending.setter
    def pending(self, value):  # only used to clear
        for part in self.parts.values():
            part.pending = value

    def is_command(self, text: str) -> bool:
        return any(p.is_command(text) for p in self.parts.values())

    def reminder(self) -> str:
        notes = self.parts.get("notes")
        return notes.reminder() if notes else ""

    def handle(self, text: str) -> str | None:
        self.follow_up = None
        waiting = [p for p in self.parts.values() if p.pending]
        for part in waiting + [p for p in self.parts.values() if p not in waiting]:
            answer = part.handle(text)
            if answer is None:
                continue
            for other in self.parts.values():
                if other is not part:
                    other.pending = None
            self.follow_up = part.follow_up
            calendar = self.parts.get("calendar")
            if calendar and part is self.parts.get("notes") and answer.startswith("Today is"):  # the briefing
                date_line, dot, rest = answer.partition(". ")
                today = calendar.today_line()
                answer = f"{date_line}{dot}{today + ' ' if today else ''}{rest}"
            return answer
        return None


def load_skills(cfg: dict):
    """None if every module is switched off."""
    try:
        on = yaml.safe_load((ROOT / "features.yaml").read_text(encoding="utf-8")) or {}
    except OSError:
        return None
    for folder in ("calendar", "linkedin", "notes"):
        sys.path.append(str(ROOT / "modules" / folder))
    parts = {}
    if on.get("calendar"):
        from calendar_voice import Calendar, Google

        parts["calendar"] = Calendar(Google())
    if on.get("linkedin_drafts"):
        from linkedin_drafts import Drafts, local_model

        parts["linkedin"] = Drafts(local_model(cfg))
    if on.get("notes"):
        from notes import Notes, Store

        parts["notes"] = Notes(Store())
    return Skills(parts) if parts else None
