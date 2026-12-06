import numpy as np
import pytest

from conversation import first_name, is_break, is_goodbye, is_yes, offer_sign_up
from voiceid import VoiceStore

THRESHOLDS = (0.55, 0.40)
SPEECH = np.full(30 * 16000, 3000, dtype=np.int16)


class Embedder:
    def __init__(self, vector):
        self.vector = vector

    def embed(self, audio):
        return self.vector


@pytest.fixture
def store(tmp_path):
    s = VoiceStore(tmp_path / "p.bin")
    s.enrol("Owner", "admin", [[1, 0, 0]], consent=True)
    return s


def run(store, answers, vector=(0, 1, 0), audio=SPEECH):
    answers, said, recorded = list(answers), [], []

    def record(seconds):
        recorded.append(seconds)
        return audio

    result = offer_sign_up(store, Embedder(list(vector)), THRESHOLDS, lambda q: answers.pop(0) if answers else None,
                           said.append, record, lambda text: None)
    return result, recorded


GOOD = ["Yes, please register me.", "My name is Priya.", "Yes."]


def test_sign_up_stores_a_guest_with_consent(store):
    (name, temporary), recorded = run(store, GOOD)
    assert (name, temporary, recorded) == ("Priya", None, [30])
    assert store.people()["Priya"]["role"] == "guest" and "register your voice" in store.people()["Priya"]["consent"]["agreed_to"]


@pytest.mark.parametrize("first", ["No thanks.", None, "yes but not now", "yes or no?", "What?"])
def test_without_a_clear_yes_nothing_is_stored_and_the_name_is_temporary(store, first):
    (name, temporary), recorded = run(store, [first, "I'm Arun."])
    assert (name, temporary, recorded) == (None, "Arun", [])
    assert list(store.people()) == ["Owner"]


def test_cannot_take_an_existing_name_or_voice(store):
    assert run(store, ["Yes", "owner", "Yes"])[0][0] is None
    assert run(store, GOOD, vector=(1, 0, 0))[0][0] is None
    assert store.people()["Owner"]["role"] == "admin" and list(store.people()) == ["Owner"]


def test_too_little_speech_stores_nothing(store):
    assert run(store, GOOD, audio=np.zeros(30 * 16000, dtype=np.int16))[0][0] is None
    assert list(store.people()) == ["Owner"]


def test_phrases():
    for said in ("Goodbye!", "That\u2019s all.", "Thank you.", "I don't want to talk to you.",
                 "I do not want to chat with you right now", "Stop talking."):
        assert is_goodbye(said), said
    for said in ("How do I say goodbye in French?", "Thank you, now what is the time?",
                 "Why would someone not want to talk to me?"):
        assert not is_goodbye(said), said
    assert is_yes("Yes.") and is_yes("Yeah go ahead") and not is_yes("No") and not is_yes(None)
    assert first_name("I'm Arun.") == "Arun" and first_name("what do you mean") == ""


def test_break_words_ignore_what_the_assistant_is_saying():
    for said in ("Stop.", "That's okay.", "ok that is ok thanks", "wait", "Hello Assistant"):
        assert is_break(said), said
    assert not is_break("the weather is nice") and not is_break("unstoppable")
    assert not is_break("the bus stop is near", "The bus stop is near the park.")
    assert is_break("the bus stop, wait", "The bus stop is near the park.")


def test_a_goodbye_at_the_end_of_a_sentence_ends_it():
    for said in ("Okay that helps, goodbye.", "I think that's all", "Right then bye", "That was useful. Thank you.",
                 "Great, stop.", "Honestly I don't want to talk to you", "I am going to sleep now, good night"):
        assert is_goodbye(said), said
    for said in ("How do I say goodbye", "How do you say thank you", "What is the meaning of the word goodbye?",
                 "Where is the bus stop", "Goodbye is hard, how do I write a farewell note?"):
        assert not is_goodbye(said), said


def test_letters_in_the_ways_speech_to_text_writes_them():
    from conversation import spelled_letters

    for heard in ("P, R, I, Y, A.", "P-R-I-Y-A", "pee are eye why ay", "PRIYA", "P for Papa, R, I for India, Y, A",
                  "It's spelled P R I Y A"):
        assert spelled_letters(heard) == "priya", heard
    assert spelled_letters("A, double N, A") == "anna" and spelled_letters("double u") == "w"
    assert spelled_letters("my name is Priya") == "" and spelled_letters(None) == ""


def test_a_misheard_name_is_spelled_all_at_once(store):
    (name, _), _ = run(store, ["Yes", "Free are", "No", "P, R, I, Y, A.", "Yes"])
    assert name == "Priya" and "Priya" in store.people()


def test_a_name_is_spelled_letter_by_letter_when_needed(store):
    (name, _), _ = run(store, ["Yes", None, "mumble mumble", "P", "R", "what", "I", "Y", "A", "done", "Yes"])
    assert name == "Priya"


def test_an_unconfirmed_spelling_stores_nothing(store):
    (name, _), recorded = run(store, ["Yes", None, "A B", "No", "A", "B", "done", "No"])
    assert name is None and recorded == [] and list(store.people()) == ["Owner"]
