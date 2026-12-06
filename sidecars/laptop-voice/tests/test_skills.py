import sys
from datetime import date
from pathlib import Path

from skills import Skills

modules = Path(__file__).resolve().parents[3] / "modules"
sys.path += [str(modules / "notes"), str(modules / "calendar")]
from calendar_voice import Calendar  # noqa: E402
from notes import Notes, Store  # noqa: E402


class Google:
    added: list = []

    def events(self, start, end):
        return [{"summary": "Standup", "start": {"dateTime": "2026-03-03T09:30:00"}}]

    def insert(self, event):
        self.added.append(event)


def make(tmp_path):
    today = lambda: date(2026, 3, 3)
    notes = Notes(Store(tmp_path / "n.bin", protect=lambda b: b, unprotect=lambda b: b), today=today)
    return Skills({"calendar": Calendar(Google(), today=today), "notes": notes})


def test_briefing_includes_the_calendar(tmp_path):
    said = make(tmp_path).handle("Good morning")
    assert said.startswith("Today is Tuesday 3 March. In your calendar today: Standup at 9:30 am.")


def test_a_new_command_drops_the_other_question(tmp_path):
    skills = make(tmp_path)
    skills.handle("Add lunch to my calendar tomorrow")
    skills.handle("Take a note buy stamps")
    assert skills.handle("Yes, add it") is None and Google.added == []
    skills.handle("Add lunch to my calendar tomorrow")
    assert skills.handle("Yes, add it").startswith("Added lunch") and len(Google.added) == 1
