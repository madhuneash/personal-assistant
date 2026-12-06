"""Spoken conversation helpers: ending a conversation, and offering a new voice to sign up.

No audio or models here, so it can be tested without a microphone.
"""
from __future__ import annotations

import re

from voiceid import PASSAGE, speech_pieces

GOODBYES = {"goodbye", "good bye", "bye", "bye bye", "bye assistant", "goodbye assistant", "stop",
            "stop listening", "stop talking", "be quiet", "shut up", "leave me alone", "that's all", "that is all",
            "thats all", "that will be all", "thank you that's all", "see you", "see you later", "good night",
            "goodnight", "thank you", "thanks", "thank you very much", "thanks a lot", "thank you assistant", "thanks assistant",
            "ok thank you", "okay thank you", "no thank you", "no thanks", "i'm done", "i am done", "enough"}
NOT_NOW = re.compile(r"(?:(?:ok|okay|no|sorry) )?i (?:don't|do not|dont) (?:want|wish) to (?:talk|chat|speak)"
                     r"(?: (?:to|with) you)?(?: any ?more| right now| now| today)?")
NEGATIONS = {"no", "not", "don't", "dont", "never", "stop", "cancel"}
MAX_PEOPLE = 20
# Said while the assistant is talking, these cut it off and it listens again.
BREAKS = ("stop", "that's ok", "that's okay", "thats ok", "thats okay", "that is ok", "that is okay", "enough",
          "wait", "be quiet", "hello assistant")
REQUEST = ("I don't think we've met. I can register your voice so I know you next time. I keep only an encrypted "
           "voiceprint and your name, not the audio, and you can ask to be deleted. Shall I register you? "
           "Please say yes or no.")


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^a-z' ]", " ", text.lower().replace("\u2019", "'")).split())


# These end a conversation even at the end of a longer sentence. The others ("thank you", "stop", "enough")
# only count on their own or as their own clause, so "how do you say thank you" carries on.
CLOSERS = ("goodbye", "good bye", "bye bye", "bye", "bye assistant", "goodbye assistant", "stop listening", "stop talking",
           "that's all", "that is all", "thats all", "that will be all", "leave me alone", "see you later",
           "good night", "goodnight")
QUOTING = {"say", "says", "said", "word", "words", "mean", "means", "spell", "is", "of", "in", "write", "a", "the"}


def is_goodbye(text: str) -> bool:
    """The utterance is an ending, or finishes with one."""
    said = _plain(text)
    if not said:
        return False
    clauses = [c for c in (_plain(part) for part in re.split(r"[.,;!?]+", text)) if c]
    last = clauses[-1] if clauses else said
    if any(part in GOODBYES or NOT_NOW.fullmatch(part) for part in (said, last)):
        return True
    for phrase in CLOSERS:
        if said.endswith(" " + phrase):
            before = said[: -len(phrase)].split()
            if before and before[-1] not in QUOTING:
                return True
    return bool(re.search(r" i (?:don't|do not|dont) (?:want|wish) to (?:talk|chat|speak)(?: (?:to|with) you)?"
                          r"(?: any ?more| right now| now| today)?$", " " + said))


def is_break(text: str, speaking: str = "") -> bool:
    """A break word was heard. Words the assistant is itself saying are ignored, since the mic hears them too."""
    heard, own = f" {_plain(text)} ", f" {_plain(speaking)} "
    return any(f" {phrase} " in heard and f" {phrase} " not in own for phrase in BREAKS)


def is_yes(text: str | None) -> bool:
    """Starts with a yes and contains nothing negative. Anything else, including silence, means no."""
    words = _plain(text or "").split()
    if not words or NEGATIONS & set(words) or len(words) > 8:
        return False
    return words[0] in {"yes", "yeah", "yep", "sure", "okay", "ok", "correct", "absolutely"} or \
        " ".join(words) in {"i agree", "of course", "that's right", "go ahead", "please do"}


def first_name(text: str | None) -> str:
    words = _plain(text or "")
    words = re.sub(r"^(?:(?:hi|hello|um|uh|well)\s+)*(?:my (?:first )?name is|my name's|i am|i'm|it's|it is|this is|"
                   r"call me|yes)\s+", "", words).split()
    if not words or len(words) > 3 or words[0] in ("no", "not", "yes", "what", "why"):
        return ""
    return words[0].strip("'").capitalize()[:30]


# How speech-to-text may write a spoken letter.
LETTER_WORDS = {"ay": "a", "eh": "a", "bee": "b", "be": "b", "cee": "c", "see": "c", "sea": "c", "dee": "d",
                "ee": "e", "eff": "f", "ef": "f", "gee": "g", "jee": "g", "aitch": "h", "haitch": "h", "eye": "i",
                "jay": "j", "kay": "k", "el": "l", "ell": "l", "em": "m", "en": "n", "oh": "o", "pee": "p", "pea": "p",
                "cue": "q", "queue": "q", "are": "r", "ar": "r", "ess": "s", "es": "s", "tee": "t", "tea": "t",
                "you": "u", "vee": "v", "ex": "x", "why": "y", "wye": "y", "zed": "z", "zee": "z"}
SPELL_FILLER = {"and", "then", "it", "its", "it's", "is", "my", "name", "spelled", "spelt", "letter", "the", "um", "uh",
                "okay", "ok", "capital", "next", "first", "last", "that's", "thats"}


def spelled_letters(heard: str | None) -> str:
    """The letters in "P, R, I, Y, A", "P-R-I-Y-A", "pee are eye why ay", "P for Papa" or "double L".
    Empty if anything in it is not a letter, so a guess is never stored."""
    # "P for Peter": trust the word, which is heard far more reliably than the lone letter before it.
    # Each "<heard letter> for <word>" becomes the word's initial; bare letters around it are kept.
    text = re.sub(r"(?:\b[\w']{1,6}[\s,.-]+)?\b(?:for|as in)\s+([A-Za-z])[A-Za-z]*",
                  lambda m: f" {m[1].upper()} ", heard or "", flags=re.I)
    text = re.sub(r"\bdouble\s+(?:u|you)\b", " w ", text, flags=re.I)
    letters, double = [], False
    for token in re.findall(r"[A-Za-z']+", text):
        low = token.lower()
        if low == "double":
            double = True
            continue
        if len(token) == 1 and token.isalpha():
            found = low
        elif low in LETTER_WORDS:
            found = LETTER_WORDS[low]
        elif token.isupper() and token.isalpha():
            found = low  # speech-to-text sometimes joins the letters: "PRIYA"
        elif low in SPELL_FILLER:
            continue
        else:
            return ""
        letters.append(found * 2 if double else found)
        double = False
    return "".join(letters)


def _confirmed(ask, name: str) -> bool:
    return is_yes(ask(f"I have {', '.join(name.upper())}. That's {name}. Is that right?"))


def spell_name(ask, spell, tell) -> str:
    """All letters in one go first, then one letter at a time. Returns "" if neither is confirmed."""
    name = spelled_letters(spell("Let's spell it. Say each letter of your first name with a word, "
                                 "like P for Peter, A for apple."))
    if 2 <= len(name) <= 20 and _confirmed(ask, name.capitalize()):
        return name.capitalize()
    tell("Let's take it one letter at a time. Say done when you have finished.")
    letters, misses, question = "", 0, "First letter, with a word?"
    while len(letters) < 20 and misses < 3:
        heard = ask(question)
        if _plain(heard or "") in ("done", "that's all", "that is all", "finished", "that's it"):
            break
        got = spelled_letters(heard)
        if 1 <= len(got) <= 2:
            letters, misses, question = letters + got, 0, f"{got.upper()}. Next letter?"
        else:
            misses, question = misses + 1, "Sorry, say that letter again with a word, like B for bat."
    name = letters.capitalize()
    return name if len(name) >= 2 and _confirmed(ask, name) else ""


def offer_sign_up(store, embedder, thresholds: tuple, ask, tell, record, show,
                  spell=None) -> tuple[str | None, str | None]:
    """Offer a new voice to be remembered. Returns (registered name, name for this conversation only).

    ask(question) -> what they said or None; tell(text); record(seconds) -> int16 audio; show(text).
    Nothing is stored unless they say yes to the notice. The new person is always a guest.
    """
    if not is_yes(ask(REQUEST)):
        temporary = first_name(ask("No problem, I won't save anything. What should I call you, just for now?"))
        tell(f"Nice to meet you, {temporary}." if temporary else "Okay. We can carry on.")
        return None, temporary or None
    if len(store.people()) >= MAX_PEOPLE:
        tell("I can't remember any more people. Please ask the owner.")
        return None, None
    name = first_name(ask("What's your first name?"))
    if not (name and is_yes(ask(f"Did you say {name}?"))):
        name = spell_name(ask, spell or ask, tell)
    if not name:
        tell("I didn't catch your name, so I haven't saved anything.")
        return None, None
    if name.lower() in {n.lower() for n in store.people()}:
        tell(f"I already know someone called {name}, so I haven't saved anything. The owner can help.")
        return None, name
    show(PASSAGE)
    tell("Thank you. Please read the passage on the screen out loud after the beep. I'll record for thirty seconds.")
    audio = record(30)
    prints = [embedder.embed(piece) for piece in speech_pieces(audio)]
    del audio  # the recording is never written anywhere
    if len(prints) < 3:
        tell("I didn't hear enough, so nothing has been saved. We can try another time.")
        return None, name
    sure = thresholds[0]
    if any(store.identify(p, *thresholds).score >= sure for p in prints):
        tell("That voice sounds like someone I already know, so I haven't saved it. The owner can help.")
        return None, name
    store.enrol(name, "guest", prints, consent=True, agreed_to=REQUEST)
    tell(f"Nice to meet you, {name}. I'll remember your voice.")
    return name, None
