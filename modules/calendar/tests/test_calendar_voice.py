from datetime import date

import httpx
import pytest

from calendar_voice import Calendar, NotConnected, match, parse_event, parse_time

TODAY = date(2026, 3, 3)  # a Tuesday


class Fake:
    def __init__(self, items=(), error=None):
        self.items, self.error, self.added = list(items), error, []

    def events(self, start, end):
        if self.error:
            raise self.error
        return self.items

    def insert(self, event):
        if self.error:
            raise self.error
        self.added.append(event)


def make(google, now=lambda: 0.0):
    return Calendar(google, today=lambda: TODAY, clock=now)


@pytest.mark.parametrize("said,expected", [("3 pm", (15, 0)), ("at 3:30pm", (15, 30)), ("15:00", (15, 0)),
                                           ("half past four", (16, 30)), ("quarter to 9", (8, 45)),
                                           ("noon", (12, 0)), ("at 10", (10, 0)), ("12 am", (0, 0))])
def test_times(said, expected):
    assert parse_time(said) == expected


@pytest.mark.parametrize("body", ["dentist on Friday at 3 pm", "an appointment for dentist on 6 March at 3pm",
                                  "dentist for Friday at 3 o'clock"])
def test_event_phrases(body):
    assert parse_event(body, TODAY) == ("dentist", date(2026, 3, 6), (15, 0))


def test_what_counts_as_a_calendar_request():
    assert match("What's on my calendar tomorrow?")[0] == "read"
    assert match("Do I have any meetings today?")[0] == "read"
    assert match("Add dentist to my calendar on Friday at 3 p.m.")[0] == "add"
    assert match("Add milk to the shopping list") is None
    assert match("How does the Gregorian calendar work?") is None


def test_adding_needs_a_yes():
    google = Fake()
    calendar = make(google)
    assert calendar.handle("Add dentist to my calendar on Friday at 3 p.m.") == \
        "Add dentist, Friday 6 March at 3 pm, for one hour? Say yes, add it, or no."
    assert google.added == []
    assert calendar.handle("Yes, add it.").startswith("Added dentist")
    assert google.added[0]["summary"] == "dentist" and google.added[0]["start"]["dateTime"].startswith("2026-03-06T15:00")


def test_no_or_too_late_adds_nothing():
    now = [0.0]
    google = Fake()
    calendar = make(google, lambda: now[0])
    calendar.handle("Put lunch in my calendar tomorrow")
    assert calendar.handle("No.") == "Okay, I haven't added it."
    calendar.handle("Put lunch in my calendar tomorrow")
    now[0] = 60
    assert calendar.handle("Yes, add it") is None and google.added == []


def test_reading():
    google = Fake([{"summary": "Standup", "start": {"dateTime": "2026-03-04T09:30:00"}},
                   {"summary": "Holiday", "start": {"date": "2026-03-04"}}])
    assert make(google).handle("What's on my calendar tomorrow?") == \
        "In your calendar tomorrow: Standup at 9:30 am; Holiday."
    assert make(Fake()).handle("What am I doing today?") == "Nothing in your calendar today."


def test_not_connected_and_offline():
    assert "isn't connected" in make(Fake(error=NotConnected())).handle("What's on my calendar today?")
    assert make(Fake(error=NotConnected())).today_line() == ""
    assert "couldn't reach" in make(Fake(error=httpx.ConnectError("x"))).today_line()
