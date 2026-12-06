from datetime import date

import pytest

from notes import Notes, Store, parse_date


@pytest.fixture
def clock():
    return [0.0]


@pytest.fixture
def notes(tmp_path, clock):
    store = Store(tmp_path / "n.bin", protect=lambda b: b[::-1], unprotect=lambda b: b[::-1])
    return Notes(store, today=lambda: date(2026, 3, 3), clock=lambda: clock[0])


def test_take_and_read_a_note(notes):
    assert notes.handle("Take a note that the boiler was serviced.") == "Noted: the boiler was serviced."
    assert notes.handle("What should I cook?") is None
    assert "boiler was serviced" in notes.handle("Read my notes.")


def test_dictating_a_note(notes):
    assert notes.handle("Take a note.") == "What should the note say?"
    assert notes.handle("Water the plants on Sunday.") == "Noted: Water the plants on Sunday."


def test_secrets_are_not_saved(notes):
    assert "haven't noted" in notes.handle("Make a note that my wifi password is banana")
    assert notes.store.load()["notes"] == []


def test_deleting_needs_a_yes_in_time(notes, clock):
    notes.handle("Take a note buy stamps")
    assert "Delete it?" in notes.handle("Delete my last note")
    assert notes.handle("No.") == "Okay, I've kept it."
    notes.handle("Delete all my notes")
    clock[0] = 60
    assert notes.handle("Yes, delete them") is None and len(notes.store.load()["notes"]) == 1
    notes.handle("Delete all my notes")
    assert notes.handle("Yes, delete them.") == "All notes deleted."


def test_an_unrelated_sentence_drops_the_question(notes):
    notes.handle("Take a note buy stamps")
    notes.handle("Delete all my notes")
    assert notes.handle("What time is it?") is None
    assert notes.handle("Yes") is None and len(notes.store.load()["notes"]) == 1


def test_lists(notes):
    assert notes.handle("Add oat milk and coriander to the shopping list.") == \
        "Added oat milk and coriander to the shopping list."
    assert notes.handle("Can you put eggs on our grocery list please") == "Added eggs to the shopping list."
    assert notes.handle("What's on the shopping list?") == "On the shopping list: oat milk, coriander and eggs."
    assert notes.handle("Remove coriander from the shopping list") == "Removed coriander from the shopping list."
    assert "2 items" in notes.handle("Clear the shopping list")
    assert notes.handle("Yes, clear it") == "The shopping list is cleared."
    assert notes.handle("How do I add an item to a list in Python?") is None


@pytest.mark.parametrize("said", ["4 March", "4th of March", "March 4th", "the fourth of March", "March the 4th, 1990"])
def test_dates(said):
    assert parse_date(said) == (3, 4)


def test_impossible_date():
    assert parse_date("31 February") is None and parse_date("next week") is None


def test_birthdays_and_reminders(notes):
    assert notes.handle("Remember that Priya's birthday is on 4th March.") == "Saved. Priya's birthday is 4 March."
    assert notes.handle("My wife's anniversary is June 12th") == "Saved. Your wife's anniversary is 12 June."
    assert notes.handle("When is Priya's birthday?") == "It's 4 March, tomorrow."
    assert notes.reminder() == "Priya's birthday is tomorrow."
    assert notes.handle("Any birthdays coming up?").startswith("Coming up: Priya's birthday on 4 March")
    assert notes.handle("Any birthday is coming up.").startswith("Coming up")
    notes.handle("Forget Priya's birthday")
    assert notes.handle("Yes, delete it") == "Forgotten." and notes.reminder() == ""


def test_briefing(notes):
    first = notes.handle("Good morning.")
    assert first.startswith("Today is Tuesday 3 March.") and "my town is" in first and notes.follow_up is None
    assert not notes.is_command("Good morning") and notes.is_command("Give me my morning briefing")
    notes.handle("Add milk to the shopping list")
    notes.handle("Priya's birthday is 5 March")
    notes.handle("My town is Springfield.")
    said = notes.handle("Brief me")
    assert "Priya's birthday is in 2 days." in said and "On the shopping list: milk." in said
    assert "Springfield" in notes.follow_up and "milk" not in notes.follow_up
    notes.handle("Read my notes")
    assert notes.follow_up is None
