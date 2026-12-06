"""Voice notes, shared lists and birthdays, for the admin only.

Fixed phrases, not the model: what gets saved or deleted is exactly what was said. Everything is kept in one
DPAPI-encrypted file in the user folder, outside git. Anything that deletes more than one named item asks first.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import date
from pathlib import Path

DEFAULT_FILE = Path(os.path.expanduser("~")) / ".assistant" / "data" / "notes.bin"
CONFIRM_S = 30.0
SECRET = re.compile(r"\b(pass ?word|pass ?code|pin (?:number|code|is)|cvv|otp|card number|account number|secret key|"
                    r"api key)\b", re.I)
LEAD = r"^(?:(?:ok|okay|so|hey|please|assistant|can you|could you|will you|would you)[,]? +)*"
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december")
ORDINALS = ("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth "
            "fifteenth sixteenth seventeenth eighteenth nineteenth twentieth").split()
ORDINALS = {word: i + 1 for i, word in enumerate(ORDINALS)}
ORDINALS |= {f"twenty {w}": 20 + i for w, i in list(ORDINALS.items())[:9]} | {"thirtieth": 30, "thirty first": 31}
LIST = r"(?:the |my |our )?(?P<list>shopping|grocery|groceries|to ?do|packing|[a-z]+) list"
OCCASION = r"(?P<what>birthday|anniversary)"


def _p(pattern: str):
    return re.compile(LEAD + pattern + r"(?:,? please)?$", re.I)


PATTERNS = [
    ("briefing", _p(r"(?:good morning(?:,? assistant)?|(?:give me )?(?:my |the )?(?:morning |daily )briefing|brief me)")),
    ("town_set", _p(r"(?:set )?my (?:weather )?(?:town|city) (?:is|to) (?P<town>[a-z][a-z .'-]{1,40})")),
    ("note_add", _p(r"(?:take|make|add|save) (?:a |this )?note(?: (?:that|of|to say|saying))?[:,.]?(?: +(?P<text>.+))?")),
    ("note_add", _p(r"note (?:down|that)(?: that)?[:,]? +(?P<text>.+)")),
    ("note_read", _p(r"(?:read(?: me| out)?|what are|tell me|list|show me) (?:all )?(?:of )?my notes")),
    ("note_read", _p(r"(?:do i have|have i got) (?:any )?notes")),
    ("note_delete_last", _p(r"(?:delete|remove) (?:the |my )?(?:last|latest) no[td]e")),
    ("note_delete_all", _p(r"(?:delete|remove|clear) (?:all (?:of )?)?(?:my )?notes")),
    ("list_add", _p(r"(?:add|put) (?P<text>.+?) (?:to|on|onto|in) " + LIST)),
    ("list_remove", _p(r"(?:remove|delete|take) (?P<text>.+?) (?:from|off) " + LIST)),
    ("list_read", _p(r"(?:what(?:'s| is| do (?:i|we) have) (?:on|in)|read(?: me| out)?|tell me what(?:'s| is) on) " + LIST)),
    ("list_clear", _p(r"(?:clear|empty|delete) " + LIST)),
    ("date_next", _p(r"(?:are there |do i have )?(?:any |what are the )?(?:upcoming (?:birthdays|anniversaries)|"
                     r"(?:birthdays?|anniversar(?:y|ies)) (?:(?:are|is) )?(?:coming up|soon)(?: soon)?)")),
    ("date_next", _p(r"(?:whose|which) birthdays? (?:is|are) (?:next|coming up)")),
    ("date_ask", _p(r"when(?:'s| is) (?P<who>.+?)(?:'s|s')? " + OCCASION)),
    ("date_forget", _p(r"(?:forget|delete|remove) (?P<who>.+?)(?:'s|s')? " + OCCASION)),
    ("date_add", _p(r"(?:(?:remember|save|note|add)(?: that)? )?(?P<who>my|.+?(?:'s|s')) " + OCCASION +
                    r" (?:is )?(?:on )?(?P<date>.+)")),
    ("date_add", _p(r"add (?:a |an )?" + OCCASION + r" for (?P<who>.+?) on (?P<date>.+)")),
]


def parse_date(text: str) -> tuple[int, int] | None:
    """(month, day) from "4th of March", "March 4", "the twenty first of June". A year is ignored."""
    said = " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower()).split())
    for word in sorted(ORDINALS, key=len, reverse=True):
        said = re.sub(rf"\b{word}\b", str(ORDINALS[word]), said)
    said = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", said)
    month = "|".join(MONTHS)
    m = (re.search(rf"\b(?P<day>\d{{1,2}}) (?:of )?(?P<month>{month})\b", said)
         or re.search(rf"\b(?P<month>{month}) (?:the )?(?P<day>\d{{1,2}})\b", said))
    if not m:
        return None
    found = MONTHS.index(m["month"]) + 1, int(m["day"])
    try:
        date(2000, *found)  # a leap year, so 29 February is allowed
    except ValueError:
        return None
    return found


def days_until(month: int, day: int, today: date) -> int:
    for year in (today.year, today.year + 1):
        try:
            when = date(year, month, day)
        except ValueError:  # 29 February
            when = date(year, 3, 1)
        if when >= today:
            return (when - today).days
    return 366


def _spoken(month: int, day: int) -> str:
    return f"{day} {MONTHS[month - 1].capitalize()}"


def _whose(who: str) -> str:
    return "your" if who == "my" else "your " + who[3:] + "'s" if who.startswith("my ") else who.title() + "'s"


def _person(who: str) -> str:
    who = re.sub(r"(?:'s|s')$", "", " ".join(who.lower().split()))
    return "my" if who in ("my", "mine") else who


def _join(items: list) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _list_name(name: str) -> str:
    name = name.lower().replace(" ", "")
    return {"grocery": "shopping", "groceries": "shopping", "todo": "to-do"}.get(name, name)


def match(text: str) -> tuple[str, dict] | None:
    said = " ".join(text.replace("’", "'").split()).rstrip(" .!?")
    for intent, pattern in PATTERNS:
        m = pattern.match(said)
        if m:
            return intent, m.groupdict()
    return None


class Store:
    def __init__(self, path: Path = DEFAULT_FILE, protect=None, unprotect=None):
        if protect is None:
            from voiceid import _dpapi

            protect = lambda b: _dpapi("CryptProtectData", b)
            unprotect = lambda b: _dpapi("CryptUnprotectData", b)
        self.path, self.protect, self.unprotect = path, protect, unprotect

    def load(self) -> dict:
        """Read each time: the laptop and phone programs share the file."""
        try:
            return json.loads(self.unprotect(self.path.read_bytes()))
        except FileNotFoundError:
            return {"notes": [], "lists": {}, "dates": []}

    def save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(self.protect(json.dumps(data).encode()))
        os.replace(tmp, self.path)


class Notes:
    def __init__(self, store: Store, today=date.today, clock=time.monotonic):
        self.store, self.today, self.clock = store, today, clock
        self.pending = None  # (kind, expires, action)
        self.follow_up = None  # a question for the model after a handled answer; holds no saved text

    def is_command(self, text: str) -> bool:
        """Whether to refuse someone unrecognised. A plain "good morning" is just a greeting from them."""
        found = match(text)
        return found is not None and not (found[0] == "briefing" and "morning" in text.lower()
                                          and "briefing" not in text.lower())

    def handle(self, text: str) -> str | None:
        """The spoken answer, or None if this is not for us. Only ever called for the admin."""
        pending, self.pending = self.pending, None
        self.follow_up = None
        if pending and self.clock() < pending[1]:
            kind, _, action = pending
            said = " ".join(re.sub(r"[^a-z ]", " ", text.lower()).split())
            if kind == "dictate":
                if said in ("cancel", "never mind", "nothing", "no"):
                    return "Okay, no note."
                return self._add_note(text.strip())
            if said.startswith("yes") and not re.search(r"\b(no|not|don't|dont)\b", said):
                return action()
            if said.startswith(("no", "cancel", "don't", "never mind")):
                return "Okay, I've kept it."
        found = match(text)
        return getattr(self, "_" + found[0])(found[1]) if found else None

    def reminder(self) -> str:
        """Birthdays and anniversaries today or tomorrow, to mention with a greeting."""
        due = []
        for item in self.store.load()["dates"]:
            days = days_until(item["month"], item["day"], self.today())
            if days <= 1:
                due.append(f"{_whose(item['who'])} {item['what']} is {'today' if days == 0 else 'tomorrow'}.")
        return " ".join(due)

    # morning briefing
    def _briefing(self, g):
        data, today = self.store.load(), self.today()
        parts = [f"Today is {today:%A} {today.day} {today:%B}."]
        for item in sorted(data["dates"], key=lambda d: days_until(d["month"], d["day"], today)):
            days = days_until(item["month"], item["day"], today)
            if days <= 7:
                away = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
                parts.append(f"{_whose(item['who']).capitalize() if item['who'].startswith('my') else _whose(item['who'])} "
                             f"{item['what']} is {away}.")
        shopping = data["lists"].get("shopping")
        if shopping:
            parts.append(f"On the shopping list: {_join(shopping)}.")
        todo = data["lists"].get("to-do")
        if todo:
            parts.append(f"To do: {_join(todo)}.")
        if data["notes"]:
            parts.append(f"Your latest note: {data['notes'][-1]['text'].rstrip('.')}.")
        town = data.get("town")
        if town:
            self.follow_up = (f"Search the web for today's weather in {town} and tell me in two short sentences, in Celsius. "
                              "If you can't find it, say so.")
        else:
            parts.append("To add the weather, say: my town is, and then the name.")
        return " ".join(parts) + " "

    def _town_set(self, g):
        town = g["town"].strip(" .").title()
        self._change(lambda d: d.update(town=town))
        return f"Okay, I'll give you the weather for {town}."

    def _ask(self, question: str, action, kind: str = "confirm") -> str:
        self.pending = (kind, self.clock() + CONFIRM_S, action)
        return question

    def _change(self, edit) -> None:
        data = self.store.load()
        edit(data)
        self.store.save(data)

    # notes
    def _add_note(self, text: str) -> str:
        if SECRET.search(text):
            return "I don't save passwords, codes or account numbers, so I haven't noted that."
        self._change(lambda d: d["notes"].append({"text": text, "at": self.today().isoformat()}))
        return f"Noted: {text.rstrip('.')}."

    def _note_add(self, g):
        if g.get("text"):
            return self._add_note(g["text"])
        return self._ask("What should the note say?", None, "dictate")

    def _note_read(self, g):
        notes = self.store.load()["notes"]
        if not notes:
            return "You have no notes."
        recent = notes[-5:][::-1]
        head = f"You have {len(notes)} note{'s' if len(notes) > 1 else ''}. " + (
            "Here are the latest five. " if len(notes) > 5 else "")
        return head + " ".join(n["text"].rstrip(".") + "." for n in recent)

    def _note_delete_last(self, g):
        notes = self.store.load()["notes"]
        if not notes:
            return "You have no notes."
        last = notes[-1]

        def delete():
            self._change(lambda d: d["notes"].remove(last) if last in d["notes"] else None)
            return "Deleted."

        return self._ask(f"Your last note is: {last['text'].rstrip('.')}. Delete it? Say yes, delete it, or no.", delete)

    def _note_delete_all(self, g):
        count = len(self.store.load()["notes"])
        if not count:
            return "You have no notes."

        def delete():
            self._change(lambda d: d["notes"].clear())
            return "All notes deleted."

        return self._ask(f"That will delete all {count} of your notes. Say yes, delete them, or no.", delete)

    # lists
    def _list_add(self, g):
        name = _list_name(g["list"])
        items = [i for i in (p.strip(" .") for p in re.split(r",| and ", g["text"])) if i]
        if any(SECRET.search(i) for i in items):
            return "I don't save passwords, codes or account numbers."
        data = self.store.load()
        have = data["lists"].setdefault(name, [])
        new = [i for i in items if i.lower() not in {h.lower() for h in have}]
        have.extend(new)
        self.store.save(data)
        return f"Added {_join(new)} to the {name} list." if new else f"That's already on the {name} list."

    def _list_remove(self, g):
        name = _list_name(g["list"])
        data = self.store.load()
        have = data["lists"].get(name, [])
        wanted = {p.strip(" .").lower() for p in [g["text"], *re.split(r",| and ", g["text"])]}
        gone = [h for h in have if h.lower() in wanted]
        if not gone:
            return f"I can't find that on the {name} list."
        data["lists"][name] = [h for h in have if h not in gone]
        self.store.save(data)
        return f"Removed {_join(gone)} from the {name} list."

    def _list_read(self, g):
        name = _list_name(g["list"])
        have = self.store.load()["lists"].get(name)
        return f"On the {name} list: {_join(have)}." if have else f"The {name} list is empty."

    def _list_clear(self, g):
        name = _list_name(g["list"])
        have = self.store.load()["lists"].get(name)
        if not have:
            return f"The {name} list is empty."

        def delete():
            self._change(lambda d: d["lists"].pop(name, None))
            return f"The {name} list is cleared."

        return self._ask(f"That will remove all {len(have)} items from the {name} list. Say yes, clear it, or no.", delete)

    # birthdays and anniversaries
    def _find(self, who: str, what: str) -> list:
        return [d for d in self.store.load()["dates"] if d["who"] == who and d["what"] == what]

    def _date_add(self, g):
        who, what, when = _person(g["who"]), g["what"].lower(), parse_date(g["date"])
        if not when:
            return f"I didn't catch the date. Say it like: {_whose(who)} {what} is 4 March."

        def edit(d):
            d["dates"] = [x for x in d["dates"] if (x["who"], x["what"]) != (who, what)]
            d["dates"].append({"who": who, "what": what, "month": when[0], "day": when[1]})

        self._change(edit)
        return f"Saved. {_whose(who).capitalize() if who.startswith('my') else _whose(who)} {what} is {_spoken(*when)}."

    def _date_ask(self, g):
        who, what = _person(g["who"]), g["what"].lower()
        found = self._find(who, what)
        if not found:
            return f"I don't have {_whose(who)} {what} saved."
        days = days_until(found[0]["month"], found[0]["day"], self.today())
        away = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
        return f"It's {_spoken(found[0]['month'], found[0]['day'])}, {away}."

    def _date_next(self, g):
        dates = self.store.load()["dates"]
        if not dates:
            return "I don't have any birthdays or anniversaries saved."
        soon = sorted(dates, key=lambda d: days_until(d["month"], d["day"], self.today()))[:3]
        return "Coming up: " + "; ".join(f"{_whose(d['who'])} {d['what']} on {_spoken(d['month'], d['day'])}"
                                         for d in soon) + "."

    def _date_forget(self, g):
        who, what = _person(g["who"]), g["what"].lower()
        if not self._find(who, what):
            return f"I don't have {_whose(who)} {what} saved."

        def delete():
            self._change(lambda d: d.update(dates=[x for x in d["dates"] if (x["who"], x["what"]) != (who, what)]))
            return "Forgotten."

        return self._ask(f"Delete {_whose(who)} {what}? Say yes, delete it, or no.", delete)
