"""Google Calendar for the admin: read events, and add one after reading it back and hearing yes.

Fixed phrases, not the model: event titles (which others can send you as invitations) never reach the model.
Only the calendar.events scope. The sign-in is stored DPAPI-encrypted in the user folder, outside git.
Nothing here can change or delete an existing event.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import sys
import time
import webbrowser
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

HERE = Path(__file__).resolve().parent
sys.path += [str(HERE.parent / "notes"), str(HERE.parents[1] / "sidecars" / "laptop-voice")]
from notes import LEAD, ORDINALS, parse_date  # noqa: E402

TOKEN_FILE = Path(os.path.expanduser("~")) / ".assistant" / "data" / "google.bin"
SCOPE = "https://www.googleapis.com/auth/calendar.events"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
CONFIRM_S = 30.0
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
HOURS = {w: i + 1 for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split())}
MONTH = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
NTH = r"(?:\d{1,2}(?:st|nd|rd|th)?|" + "|".join(sorted(ORDINALS, key=len, reverse=True)) + ")"
DATE = (rf"\b(?:(?:on|for) )?(?:the )?(?:today|tomorrow|(?:next |this )?(?:{'|'.join(DAYS)})|"
        rf"{NTH} (?:of )?{MONTH}|{MONTH} (?:the )?{NTH})\b")
HOUR = r"(?:\d{1,2}|" + "|".join(HOURS) + ")"
TIME = (rf"\b(?:at )?(?:(?:half past|quarter past|quarter to) {HOUR}(?: ?[ap]m)?|noon|midday|"
        rf"\d{{1,2}}[:.]\d{{2}}(?: ?[ap]m)?|{HOUR} ?(?:[ap]m|o'clock))\b|\bat {HOUR}\b")
READ = re.compile(LEAD + r"(?=.*\b(?:my|do i have|am i)\b)(?:what|do i|read|show|tell me|any|am i)\b.*"
                  r"\b(?:calendar|diary|schedule|meetings?|appointments?|events?)\b.*$|" + LEAD +
                  r"what am i doing (?:today|tomorrow|this week|on \w+)$", re.I)
ADD = re.compile(LEAD + r"(?:add|put|schedule|book|create)\b(?P<body>.+)$", re.I)
CALENDAR = re.compile(r"\b(?:(?:to|on|in|into) )?(?:my|the) (?:google )?(?:calendar|diary)\b", re.I)


def _clean(text: str) -> str:
    text = text.replace("’", "'")
    text = re.sub(r"\b([ap])\.\s?m\.?", r"\1m", text, flags=re.I)
    return " ".join(text.split()).rstrip(" .!?")


def match(text: str) -> tuple[str, str] | None:
    said = _clean(text)
    if READ.match(said):
        return "read", said
    m = ADD.match(said)
    if m and CALENDAR.search(m["body"]):
        return "add", CALENDAR.sub(" ", m["body"])
    return None


def parse_day(text: str, today: date) -> date | None:
    said = text.lower()
    if "tomorrow" in said:
        return today + timedelta(days=1)
    if "today" in said:
        return today
    for index, name in enumerate(DAYS):
        if re.search(rf"\b{name}\b", said):
            ahead = (index - today.weekday()) % 7
            return today + timedelta(days=ahead or 7)
    found = parse_date(said)
    if not found:
        return None
    for year in (today.year, today.year + 1):
        try:
            when = date(year, *found)
        except ValueError:
            continue
        if when >= today:
            return when
    return None


def parse_time(text: str) -> tuple[int, int] | None:
    """Without am or pm, 8 to 11 is morning and 1 to 7 afternoon. The read-back catches a wrong guess."""
    said = text.lower().replace("at ", "").strip()
    if said in ("noon", "midday"):
        return 12, 0
    suffix = re.search(r"(am|pm)$", said)
    said = re.sub(r"\s*(am|pm|o'clock)$", "", said)
    m = re.fullmatch(rf"(?:(half past|quarter past|quarter to) )?({HOUR})(?:[:.](\d\d))?", said)
    if not m:
        return None
    part, hour, minute = m.groups()
    hour = HOURS.get(hour) or int(hour)
    minute = int(minute or 0)
    if part:
        minute = {"half past": 30, "quarter past": 15, "quarter to": 45}[part]
        if part == "quarter to":
            hour = (hour - 2) % 12 + 1
    if suffix:
        hour = hour % 12 + (12 if suffix[1] == "pm" else 0)
    elif 1 <= hour <= 7:
        hour += 12
    return (hour, minute) if hour < 24 and minute < 60 else None


def parse_event(body: str, today: date) -> tuple[str, date | None, tuple | None]:
    day_match = re.search(DATE, body, re.I)
    rest = body[:day_match.start()] + " " + body[day_match.end():] if day_match else body
    time_match = re.search(TIME, rest, re.I)
    clock = parse_time(time_match[0]) if time_match else None
    if time_match:
        rest = rest[:time_match.start()] + " " + rest[time_match.end():]
    title = " ".join(rest.split()).strip(" ,.")
    title = re.sub(r"^(?:(?:an?|the) )?(?:(?:event|appointment|reminder|entry)(?: (?:called|for|to))? )?(?:(?:a|an) )?",
                   "", title, flags=re.I)
    title = re.sub(r"\s+(?:on|at|for|to)$", "", title).strip(" ,.")
    return title, parse_day(day_match[0], today) if day_match else None, clock


def _say_day(day: date, today: date) -> str:
    return "today" if day == today else "tomorrow" if day == today + timedelta(days=1) else f"{day:%A} {day.day} {day:%B}"


def _say_time(hour: int, minute: int) -> str:
    return f"{hour % 12 or 12}{f':{minute:02d}' if minute else ''} {'am' if hour < 12 else 'pm'}"


class NotConnected(Exception):
    pass


def _dpapi_pair():
    from voiceid import _dpapi

    return (lambda b: _dpapi("CryptProtectData", b)), (lambda b: _dpapi("CryptUnprotectData", b))


class Google:
    def __init__(self, path: Path = TOKEN_FILE):
        self.path, self.access, self.expires = path, None, 0.0
        self.client = httpx.Client(timeout=15.0)

    def _load(self) -> dict:
        if not self.path.exists():
            raise NotConnected
        return json.loads(_dpapi_pair()[1](self.path.read_bytes()))

    def save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(_dpapi_pair()[0](json.dumps(data).encode()))

    def _headers(self) -> dict:
        if time.time() > self.expires - 60:
            saved = self._load()
            r = self.client.post(TOKEN_URL, data={**saved, "grant_type": "refresh_token"})
            if r.status_code in (400, 401):
                raise NotConnected
            r.raise_for_status()
            self.access, self.expires = r.json()["access_token"], time.time() + r.json()["expires_in"]
        return {"Authorization": f"Bearer {self.access}"}

    def events(self, start: datetime, end: datetime) -> list:
        r = self.client.get(EVENTS_URL, headers=self._headers(),
                            params={"timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
                                    "orderBy": "startTime", "maxResults": 20})
        r.raise_for_status()
        return r.json().get("items", [])

    def insert(self, event: dict) -> None:
        self.client.post(EVENTS_URL, headers=self._headers(), json=event).raise_for_status()


class Calendar:
    def __init__(self, google, today=date.today, clock=time.monotonic):
        self.google, self.today, self.clock = google, today, clock
        self.pending = None  # (expires, event, spoken)
        self.follow_up = None

    def is_command(self, text: str) -> bool:
        return match(text) is not None

    def handle(self, text: str) -> str | None:
        pending, self.pending = self.pending, None
        if pending and self.clock() < pending[0]:
            said = " ".join(re.sub(r"[^a-z ]", " ", text.lower()).split())
            if said.startswith("yes") and not re.search(r"\b(no|not|don't|dont)\b", said):
                return self._safely(lambda: (self.google.insert(pending[1]), f"Added {pending[2]}.")[1])
            if said.startswith(("no", "cancel", "don't", "never mind")):
                return "Okay, I haven't added it."
        found = match(text)
        if not found:
            return None
        return self._read(found[1]) if found[0] == "read" else self._offer(found[1])

    def today_line(self) -> str:
        """For the morning briefing. Silent if the calendar isn't connected."""
        try:
            return self._between(self.today(), 1, "today")
        except NotConnected:
            return ""
        except httpx.HTTPError:
            return "I couldn't reach your calendar."

    def _safely(self, action) -> str:
        try:
            return action()
        except NotConnected:
            return "Your calendar isn't connected. Run calendar connect on the PC."
        except httpx.HTTPError:
            return "I couldn't reach your calendar, so nothing changed."

    def _between(self, first: date, days: int, label: str) -> str:
        start = datetime.combine(first, datetime.min.time()).astimezone()
        end = datetime.combine(first + timedelta(days=days), datetime.min.time()).astimezone()
        events = self.google.events(start, end)
        if not events:
            return f"Nothing in your calendar {label}."
        spoken = []
        for event in events[:8]:
            title = " ".join(str(event.get("summary") or "an untitled event").split())[:80]
            begins = event.get("start", {})
            if "dateTime" in begins:
                when = datetime.fromisoformat(begins["dateTime"].replace("Z", "+00:00")).astimezone()
                day, at = when.date(), f" at {_say_time(when.hour, when.minute)}"
            else:
                day, at = max(date.fromisoformat(begins["date"]), first), ""
            on = f" {_say_day(day, self.today())}" if days > 1 else ""
            spoken.append(f"{title}{on}{at}")
        more = f", and {len(events) - 8} more" if len(events) > 8 else ""
        return f"In your calendar {label}: " + "; ".join(spoken) + more + "."

    def _read(self, said: str) -> str:
        today = self.today()
        if "week" in said.lower():
            return self._safely(lambda: self._between(today, 7, "in the next seven days"))
        named = re.search(DATE, said, re.I)
        day = parse_day(named[0], today) if named else today
        if day is None:
            return "I didn't catch the date."
        label = _say_day(day, today)
        return self._safely(lambda: self._between(day, 1, label if label in ("today", "tomorrow") else "on " + label))

    def _offer(self, body: str) -> str:
        title, day, clock = parse_event(body, self.today())
        if not title or not day:
            return "Say it like: add dentist to my calendar on Friday at 3 pm."
        if clock:
            start = datetime(day.year, day.month, day.day, *clock).astimezone()
            event = {"summary": title, "start": {"dateTime": start.isoformat()},
                     "end": {"dateTime": (start + timedelta(hours=1)).isoformat()}}
            spoken = f"{title}, {_say_day(day, self.today())} at {_say_time(*clock)}, for one hour"
        else:
            event = {"summary": title, "start": {"date": day.isoformat()},
                     "end": {"date": (day + timedelta(days=1)).isoformat()}}
            spoken = f"{title}, {_say_day(day, self.today())}, all day"
        self.pending = (self.clock() + CONFIRM_S, event, spoken)
        return f"Add {spoken}? Say yes, add it, or no."


# ---------------------------------------------------------------- sign-in, run by the owner
def connect(client_file: Path) -> None:
    client = json.loads(client_file.read_text(encoding="utf-8"))["installed"]
    verifier = secrets.token_urlsafe(64)
    state = secrets.token_urlsafe(24)
    got: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            query = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            if query.get("state") == state:
                got.update(query)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"You can close this tab and go back to the command window.")

        def log_message(self, *args):  # the address holds the one-time code
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = 5
    redirect = f"http://127.0.0.1:{server.server_port}"
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    webbrowser.open(AUTH_URL + "?" + urlencode({
        "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256"}))
    print("Approve access in your browser (waiting up to 5 minutes)...", flush=True)
    end = time.time() + 300
    while not got and time.time() < end:
        server.handle_request()
    server.server_close()
    if "code" not in got:
        raise SystemExit("Not connected: no approval received.")
    keys = {"client_id": client["client_id"], "client_secret": client["client_secret"]}
    r = httpx.post(TOKEN_URL, data={**keys, "code": got["code"], "code_verifier": verifier,
                                    "redirect_uri": redirect, "grant_type": "authorization_code"}, timeout=30)
    if r.status_code != 200 or "refresh_token" not in r.json():
        raise SystemExit(f"Not connected: Google answered {r.status_code}.")
    Google().save({**keys, "refresh_token": r.json()["refresh_token"]})
    print("Connected. You can now delete the downloaded client file.")


def main(argv: list) -> int:
    if len(argv) == 2 and argv[0] == "connect":
        connect(Path(argv[1].strip('"')))
    elif argv == ["status"]:
        print(Calendar(Google()).today_line() or "Not connected.")
    elif argv == ["disconnect"]:
        TOKEN_FILE.unlink(missing_ok=True)
        print("Sign-in removed from this PC. Also remove access at myaccount.google.com/permissions.")
    else:
        print("calendar.cmd connect <client-file.json> | status | disconnect")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
