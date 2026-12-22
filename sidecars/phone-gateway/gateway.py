"""Assistant phone gateway. The only service meant to be reached over Tailscale.

Listens on 127.0.0.1:8765; `tailscale serve` adds HTTPS in front. The Hermes API key stays on this PC.
Audio is held in memory until transcribed and is never written to disk.

WebSocket /talk (header `Authorization: Bearer <device token>`):
  phone -> {"type":"start"}, binary PCM16 16 kHz mono frames, {"type":"end"} or {"type":"stop"}
           start may carry "wake": true (the audio opens with the wake phrase, heard on the phone; drop it)
           and "follow": true, "wait_s": n (a conversation follow-up: clearer speech needed to start, wait up
           to n seconds for it), "sensitivity": "low" | "normal" | "high" (how quiet a voice still counts;
           low ignores more background talk), "wake_s": n (the first n seconds are the wake phrase: do not
           judge the end of speech on them) and "said": true (the question had already begun in that audio)
  phone -> {"type":"text","text","key"?}: typed chat. With the key from {"type":"unlock","password"} it is the
           owner; without, a guest. {"type":"lock","key"} ends that unlock.
           "start" and "text" may carry "speak": false (the phone has Assistant's speech off: no audio is made).
  assistant  -> {"type":"unlocked","key"} / {"type":"unlock_failed","message"}; {"type":"locked"} when a "text" carries
           a key that no longer works (the reply then comes as to a guest)
  assistant  -> {"type":"endpoint"} (silence heard; stop the mic), {"type":"idle"} (nothing said in time),
           {"type":"transcript","text"}, {"type":"empty"} (no words made out),
           {"type":"bye"} (a goodbye: end the conversation after this reply),
           {"type":"reply","text"}, {"type":"audio","rate"} then one binary PCM16 frame,
           {"type":"done"} / {"type":"stopped"} / {"type":"error","message"}
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import sys
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np
from fastapi import FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

HERE = Path(__file__).resolve().parent
LAPTOP = HERE.parent / "laptop-voice"
sys.path[:0] = [str(HERE), str(LAPTOP)]  # start.cmd runs Python with -I

from conversation import is_goodbye  # noqa: E402
from devices import DeviceStore  # noqa: E402
from inbox import default_path as inbox_file, read_inbox  # noqa: E402
from guest import Router  # noqa: E402
from speech_text import SentenceStream  # noqa: E402
from textlock import TextLock  # noqa: E402
from voiceid import NOTICE, PASSAGE, Who, add_admin_prints, enrol_guest  # noqa: E402
from wake_stt import match_wake  # noqa: E402
from telemetry import StageTimer  # noqa: E402
from voice_assistant import SR, AgentClient, Speaker, STT, db, load_config, log_metrics, strip_think  # noqa: E402

MAX_RECORD_S = 20.0
START_TIMEOUT_S = 6.0
END_SILENCE_S = 0.7
SPEECH_MARGIN_DB = 9.0
FOLLOW_MARGIN_DB, FOLLOW_MIN_DB = 18.0, -40.0  # follow-ups: clearer speech to start, as on the laptop
FOLLOW_MAX_WAIT_S = 60.0
ROOM_WINDOW_S = 3.0  # the room's level is judged from this much audio before you speak
ROOM_MIN_S = 0.5  # with less heard before you spoke, ending goes by the quietest moment, as it used to
MAX_FRAME_BYTES = SR * 2  # one second of audio
GOODBYE = "Goodbye. Call me when you need me."  # never speak the wake phrase itself
MAX_TEXT = 2000
MAX_ENROL_S = 45
OWNER_TYPED = Who("admin", None, "sure", 1.0)  # typed chat after the owner's password
UNVERIFIED = Who("guest", None, "off")

# How quiet a voice still counts. "low" is for noisy rooms: it needs a louder, closer voice and ignores more of the
# talk around you. margin: dB over the room to start; min_db: never start below this; drop: once you speak,
# anything this far below your own voice is background; gate: background this far below your voice is turned
# down before speech-to-text and the voice check (None: never).
SENSITIVITY = {
    "low": {"margin": 14.0, "min_db": -38.0, "follow_min_db": -34.0, "drop": 16.0, "gate": 22.0},
    "normal": {"margin": 9.0, "min_db": -50.0, "follow_min_db": -40.0, "drop": 22.0, "gate": 30.0},
    "high": {"margin": 6.0, "min_db": -60.0, "follow_min_db": -48.0, "drop": 30.0, "gate": None},
}


def speech_only(audio: np.ndarray) -> np.ndarray:
    """Just the speaker's voice, for the voice check: pauses, room noise and quieter voices around are left out.

    The phone hears more of the room between words than the laptop does; those stretches pulled the voiceprint
    away from the owner's."""
    n = SR // 50
    if len(audio) < SR:
        return audio
    frames = audio[: len(audio) - len(audio) % n].reshape(-1, n)
    levels = 20 * np.log10(np.sqrt(np.mean((frames.astype(np.float32) / 32768.0) ** 2, axis=1)) + 1e-9)
    keep = levels > max(np.percentile(levels, 95) - 25.0, np.percentile(levels, 20) + 8.0)
    voiced = frames[keep].reshape(-1)
    return voiced if len(voiced) >= SR else audio  # too little left: let the check judge it as a whole


def quiet_background(audio: np.ndarray, gate_db: float | None) -> np.ndarray:
    """Turn down (by 20 dB) 20 ms stretches far quieter than the speaker's own voice: talk in the background."""
    n = SR // 50
    if gate_db is None or len(audio) < n * 5:
        return audio
    frames = audio[: len(audio) - len(audio) % n].astype(np.float32).reshape(-1, n)
    levels = 20 * np.log10(np.sqrt(np.mean((frames / 32768.0) ** 2, axis=1)) + 1e-9)
    voice = np.percentile(levels, 95)
    frames[levels < voice - gate_db] *= 0.1
    out = audio.copy()
    out[: frames.size] = frames.reshape(-1).astype(np.int16)
    return out


class Endpointer:
    """Decide when the speaker has finished, from loudness only.

    `strict` is for conversation follow-ups: speech must be well above the room (and not too quiet) for two
    frames in a row to start, so talk in the background does not open a turn. Once started, soft endings count.

    Two room levels. Starting uses `quietest`, the quietest moment heard, as it always has. Ending uses `room`, a
    low percentile of the last few seconds before you spoke: the phone's noise suppression can send near-silence
    for a moment (just after Assistant speaks), and measured from that, steady room noise counted as more speech, so a
    soft "goodbye" never ended until the 20 s cap.
    """

    def __init__(self, start_timeout_s: float = START_TIMEOUT_S, strict: bool = False, sensitivity: str = "normal"):
        self.quietest, self.floor, self.total_s, self.silent_s, self.started = -45.0, -45.0, 0.0, 0.0, False
        self.start_timeout_s, self.strict, self.lead = start_timeout_s, strict, 0
        self.record_s, self.peak = 0.0, -90.0
        self.sense = SENSITIVITY.get(sensitivity, SENSITIVITY["normal"])
        self.room: deque[tuple[float, float]] = deque()  # (seconds, level) heard before you spoke
        self.room_s = 0.0

    def _hear_room(self, secs: float, level: float) -> None:
        if level <= -90.0:  # digital silence while the mic starts
            return
        self.quietest = max(min(self.quietest, level), -65.0)
        self.room.append((secs, level))
        self.room_s += secs
        while len(self.room) > 1 and self.room_s - self.room[0][0] >= ROOM_WINDOW_S:
            self.room_s -= self.room.popleft()[0]
        self.floor = max(float(np.percentile([lvl for _, lvl in self.room], 20)), -65.0)

    def observe(self, frame: np.ndarray) -> None:
        """Audio that only tells us the room level (the wake phrase): never starts or ends a turn. It is mostly
        speech, so it is not counted as the room for ending."""
        level = db(frame)
        if level > -90.0:
            self.quietest = max(min(self.quietest, level), -65.0)

    @property
    def room_level(self) -> float:
        """The room, for ending: measured before you spoke when there was time to (follow-ups always have it)."""
        return self.floor if self.room_s >= ROOM_MIN_S else self.quietest

    @property
    def timed_out(self) -> bool:
        """Finished without hearing anyone start."""
        return not self.started and self.total_s >= self.start_timeout_s

    def feed(self, frame: np.ndarray) -> bool:
        secs, level = len(frame) / SR, db(frame)
        self.total_s += secs
        if not self.started:
            self._hear_room(secs, level)
        margin = self.sense["margin"]
        if self.started:
            self.record_s += secs
            self.peak = max(self.peak, level)
            # above the room (or halfway from the room to your voice, for a soft voice in a noisy room); and
            # quieter than your own voice by a lot is someone else, further away
            room = self.room_level
            above_room = min(room + margin, (room + self.peak) / 2)
            speaking = level > max(above_room, self.peak - self.sense["drop"])
            self.silent_s = 0.0 if speaking else self.silent_s + secs
            return self.silent_s >= END_SILENCE_S or self.record_s >= MAX_RECORD_S
        start_at = max(self.quietest + margin, self.sense["min_db"])
        if self.strict:
            start_at = max(self.quietest + margin + FOLLOW_MARGIN_DB - SPEECH_MARGIN_DB, self.sense["follow_min_db"])
        if level > start_at:
            self.peak = max(self.peak, level)
        self.lead = self.lead + 1 if level > start_at else 0
        if self.lead >= (2 if self.strict else 1):
            self.started, self.silent_s = True, 0.0
            return False
        return self.total_s >= self.start_timeout_s


class Engine:
    """Local speech models plus Hermes, shared by all connections."""

    def __init__(self):
        cfg = load_config()
        cfg["tts"] = {**cfg["tts"], "speak": False}  # never play on the PC speaker
        self.cfg = cfg
        self.stt = STT(cfg)
        self.tts = Speaker(cfg)
        self.agent = AgentClient(cfg)
        self.router = Router(cfg, "phone")
        self.stt_lock, self.tts_lock = threading.Lock(), threading.Lock()

    def transcribe(self, audio: np.ndarray) -> str:
        with self.stt_lock:
            return self.stt.transcribe(audio)

    def transcribe_scored(self, audio: np.ndarray):
        """The words and the recogniser's confidence (0-1, or None)."""
        with self.stt_lock:
            return self.stt.transcribe_scored(audio)

    def who(self, audio: np.ndarray):
        return self.router.who(speech_only(audio))

    def new_conversation(self) -> None:
        """As on the laptop: greet once, let a quick "yes" or "thanks" follow on, remember a visitor's words."""
        self.router.end_conversation()
        self.router.keep_history = True

    takes_context = True  # reply() accepts the recogniser's confidence and a stage timer

    def reply(self, text: str, device_id: str, who=None, confidence: float | None = None, timer=None):
        client = copy.copy(self.agent)  # shares the HTTP client; own session per device and day
        client.session = f"assistant-phone-{device_id}-{time.strftime('%Y%m%d')}"
        client.timer = timer
        return self.router.reply(who, text, client.ask_stream, confidence=confidence)

    def synth(self, sentence: str):
        with self.tts_lock:
            chunks = list(self.tts.synth(sentence))
        for pcm, rate in chunks:
            pcm = np.asarray(pcm)
            if pcm.dtype != np.int16:
                pcm = (np.clip(pcm, -1.0, 1.0) * 32767).astype(np.int16)
            yield pcm.tobytes(), int(rate)

    def metrics(self, **fields) -> None:
        log_metrics(self.cfg, event="phone_turn", **fields)  # timings only, never words


class PairRequest(BaseModel):
    code: str = Field(min_length=8, max_length=8)
    name: str = Field(default="phone", max_length=40)


def without_wake(engine, text: str) -> str:
    """The phone heard the wake phrase at the start of this audio; keep only what followed it."""
    wake = engine.cfg["wake"]
    rest = match_wake(text, [wake["phrase"], *wake.get("also", [])])
    return text if rest is None else rest


def transcribe_scored(engine, audio):
    """The words and the recogniser's confidence; None for an engine that cannot say."""
    scored = getattr(engine, "transcribe_scored", None)
    return scored(audio) if scored else (engine.transcribe(audio), None)


def run_turn(engine, audio: np.ndarray, device_id: str, cancel: threading.Event, emit,
             wake: bool = False, typed: str | None = None, who=None, gate_db: float | None = None,
             speak_out: bool = True) -> None:
    """Blocking: transcribe, ask Hermes, speak sentence by sentence. `emit(dict, bytes|None)`.

    `typed`: a typed message instead of audio; the reply is text only and `who` says who typed it."""
    t0 = time.time()
    timer, confidence = StageTimer(), None
    if typed is None:
        heard = audio  # the voice check gets the recording as it was
        audio = quiet_background(audio, gate_db)
        with timer.stage("stt_ms"):
            text, confidence = transcribe_scored(engine, audio) if len(audio) else ("", None)
        if wake and text:
            text = without_wake(engine, text)
    else:
        text = typed.strip()
    t_stt = time.time()
    if cancel.is_set():
        return
    if not text:
        emit({"type": "empty"})
        return
    if typed is None:
        emit({"type": "transcript", "text": text})
    sentences, reply, shown, first_audio = SentenceStream(), "", "", None

    def speak(chunks):
        nonlocal first_audio
        if not speak_out:
            return  # speech is off on the phone: text only
        for sentence in chunks:
            t = time.perf_counter()
            for pcm, rate in engine.synth(sentence):
                timer.add("tts_ms", (time.perf_counter() - t) * 1000)
                if cancel.is_set():
                    return
                first_audio = first_audio or time.time()
                emit({"type": "audio", "rate": rate}, pcm)
                t = time.perf_counter()

    if typed is None and is_goodbye(text):
        emit({"type": "bye"})
        emit({"type": "reply", "text": GOODBYE})
        speak([GOODBYE])
        if not cancel.is_set():
            emit({"type": "done"})
        return

    if typed is None:
        who = engine.who(heard)  # only a sure match with the enrolled admin reaches Hermes
    elif who is None:
        who = UNVERIFIED
    context = {"confidence": confidence, "timer": timer} if getattr(engine, "takes_context", False) else {}
    stream = engine.reply(text, device_id, who, **context)
    try:
        for piece in timer.timed(stream):
            if cancel.is_set():
                return
            reply += piece
            clean = strip_think(reply).split("<think>")[0].strip()
            if clean != shown:
                emit({"type": "reply", "text": clean})
                shown = clean
            speak(sentences.feed(piece))
        speak(sentences.flush())
    finally:
        close = getattr(stream, "close", None)
        if close:
            close()  # closing the stream interrupts the agent
    if not cancel.is_set():
        engine.metrics(stt_s=round(t_stt - t0, 2), first_audio_s=round((first_audio or time.time()) - t0, 2),
                       total_s=round(time.time() - t0, 2), who_role=getattr(who, "role", None),
                       who_level=getattr(who, "level", None), who_score=round(getattr(who, "score", 0.0), 2),
                       who_same=getattr(who, "same", None), typed=typed is not None,
                       speech_s=None if typed is not None else round(len(speech_only(heard)) / SR, 1),
                       stt_confidence=confidence, **timer.fields())
        emit({"type": "done"})


def create_app(engine, store: DeviceStore, textlock: TextLock | None = None,
               inbox_path: Path | None = None) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    busy = threading.Semaphore(2)  # turns at once, across all devices
    textlock = textlock or TextLock()
    inbox_path = inbox_path or inbox_file()

    def owner_only(authorization: str, key: str | None):
        """Voice storage needs the paired phone and the owner's password from this app session."""
        token = authorization[7:] if authorization.startswith("Bearer ") else ""
        device_id = store.check(token) if token else None
        if not device_id:
            raise HTTPException(status_code=401, detail="not paired")
        if not textlock.check(device_id, key):
            raise HTTPException(status_code=403, detail="Unlock with your password first.")
        router = engine.router
        if not getattr(router, "enabled", False):
            raise HTTPException(status_code=409, detail="Voice recognition is off on the PC.")
        return router

    async def recording(request: Request) -> np.ndarray:
        body = await request.body()
        if len(body) % 2 or len(body) > MAX_ENROL_S * SR * 2:
            raise HTTPException(status_code=413, detail="recording too long")
        return np.frombuffer(body, dtype=np.int16)

    @app.get("/voices/status")
    def voices_status(authorization: str = Header("")):
        """Whether the owner has taught Assistant their voice through a phone (paired phone only, no names)."""
        token = authorization[7:] if authorization.startswith("Bearer ") else ""
        if not (token and store.check(token)):
            raise HTTPException(status_code=401, detail="not paired")
        router = engine.router
        if not getattr(router, "enabled", False):
            return {"recognition": False, "owner_on_phone": False}
        people = router.store.people().values()
        return {"recognition": True,
                "owner_on_phone": any(p["role"] == "admin" and p.get("phone_prints") for p in people)}

    @app.get("/voices")
    def voices(authorization: str = Header(""), x_assistant_key: str | None = Header(None)):
        router = owner_only(authorization, x_assistant_key)
        people = [{"name": n, "role": p["role"]} for n, p in sorted(router.store.people().items())]
        return {"people": people, "notice": NOTICE, "passage": PASSAGE}

    @app.post("/voices/guest")
    async def add_guest(request: Request, name: str, consent: bool = False, adult: bool = False,
                        authorization: str = Header(""), x_assistant_key: str | None = Header(None)):
        router = owner_only(authorization, x_assistant_key)
        if not (consent and adult):
            raise HTTPException(status_code=400, detail="The guest must be an adult and agree to the notice.")
        audio = await recording(request)
        ok, message = await run_in_threadpool(enrol_guest, router.store, router.embedder,
                                              (router.sure, router.unsure), name, audio)
        del audio  # the recording is never written anywhere
        return {"ok": ok, "message": message}

    @app.post("/voices/me")
    async def add_me(request: Request, authorization: str = Header(""), x_assistant_key: str | None = Header(None)):
        router = owner_only(authorization, x_assistant_key)
        audio = await recording(request)
        ok, message = await run_in_threadpool(add_admin_prints, router.store, router.embedder,
                                              (router.sure, router.unsure), audio)
        del audio
        return {"ok": ok, "message": message}

    @app.delete("/voices/{name}")
    def remove_voice(name: str, authorization: str = Header(""), x_assistant_key: str | None = Header(None)):
        router = owner_only(authorization, x_assistant_key)
        person = router.store.people().get(name)
        if person is None or person["role"] != "guest":
            raise HTTPException(status_code=404, detail="no such guest")
        router.store.delete(name)
        return {"ok": True}

    @app.get("/inbox")
    def inbox(limit: int = 50, authorization: str = Header("")):
        """Stock alerts from the assistant-stocks job, newest first (paired phone only)."""
        token = authorization[7:] if authorization.startswith("Bearer ") else ""
        if not (token and store.check(token)):
            raise HTTPException(status_code=401, detail="not paired")
        return {"items": read_inbox(inbox_path, limit)}

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.post("/pair")
    def pair(req: PairRequest):
        result = store.pair(req.code, req.name)
        if not result:
            raise HTTPException(status_code=401, detail="invalid or expired pairing code")
        return {"device_id": result[0], "token": result[1]}

    @app.websocket("/talk")
    async def talk(ws: WebSocket):
        auth = ws.headers.get("authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        device_id = store.check(token) if token else None
        if not device_id:
            await ws.close(code=1008)
            return
        await ws.accept()
        loop = asyncio.get_running_loop()
        frames: list[np.ndarray] | None = None  # None = not listening
        endpointer, cancel, wake = Endpointer(), threading.Event(), False
        skip, gate_db = 0, SENSITIVITY["normal"]["gate"]  # samples of wake phrase still to come
        speak_out = True  # unless the phone has Assistant's speech switched off

        def sender(flag: threading.Event):
            lock = asyncio.Lock()

            async def send(message, data):
                async with lock:  # keep an audio header and its bytes together
                    if flag.is_set():
                        return
                    await ws.send_json(message)
                    if data is not None:
                        await ws.send_bytes(data)

            def emit(message, data=None):
                try:
                    asyncio.run_coroutine_threadsafe(send(message, data), loop).result(timeout=30)
                except Exception:
                    flag.set()  # phone went away

            return emit

        def work(audio, flag, wake, typed=None, who=None, gate=None, speak=True):
            emit = sender(flag)
            if not busy.acquire(blocking=False):
                emit({"type": "error", "message": "Assistant is busy. Try again in a moment."})
                return
            try:
                run_turn(engine, audio, device_id, flag, emit, wake, typed=typed, who=who, gate_db=gate,
                         speak_out=speak)
            except Exception as e:
                print(f"turn failed: {type(e).__name__}", flush=True)  # no message: it may quote the request
                emit({"type": "error", "message": "Something went wrong on the PC."})
            finally:
                busy.release()

        def finish():
            nonlocal frames
            audio = np.concatenate(frames) if frames else np.zeros(0, dtype=np.int16)
            frames = None
            loop.run_in_executor(None, work, audio, cancel, wake, None, None, gate_db, speak_out)

        def unlock(password: str, flag):
            key, problem = textlock.unlock(device_id, password)
            sender(flag)({"type": "unlocked", "key": key} if key else {"type": "unlock_failed", "message": problem})

        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                if store.check(token) != device_id:  # revoked while connected
                    await ws.close(code=1008)
                    break
                data = msg.get("bytes")
                if data is not None:
                    if frames is None:  # audio outside a press is dropped
                        continue
                    if len(data) > MAX_FRAME_BYTES or len(data) % 2:
                        await ws.close(code=1009)
                        break
                    frame = np.frombuffer(data, dtype=np.int16)
                    if not len(frame):
                        continue
                    frames.append(frame)
                    if skip:  # still the wake phrase: it only tells us the room level
                        head, frame = frame[:skip], frame[skip:]
                        skip -= len(head)
                        endpointer.observe(head)
                        if not len(frame):
                            continue
                    if endpointer.feed(frame):
                        if endpointer.timed_out:
                            frames = None  # nobody spoke: nothing to transcribe
                            await ws.send_json({"type": "idle"})
                        else:
                            await ws.send_json({"type": "endpoint"})
                            finish()
                    continue
                try:
                    request = json.loads(msg.get("text") or "{}")
                    kind = request.get("type")
                except (json.JSONDecodeError, AttributeError):
                    continue
                if kind == "start":
                    cancel.set()  # a new press interrupts the old reply
                    cancel = threading.Event()
                    wake = request.get("wake") is True
                    sense = request.get("sensitivity")
                    sense = sense if sense in SENSITIVITY else "normal"
                    gate_db = SENSITIVITY[sense]["gate"]
                    speak_out = request.get("speak") is not False
                    if request.get("follow") is True:
                        try:
                            wait_s = min(max(float(request.get("wait_s", FOLLOW_MAX_WAIT_S)), 1.0), FOLLOW_MAX_WAIT_S)
                        except (TypeError, ValueError):
                            wait_s = FOLLOW_MAX_WAIT_S
                        endpointer = Endpointer(wait_s, strict=True, sensitivity=sense)
                    else:
                        endpointer = Endpointer(sensitivity=sense)
                    try:
                        skip = int(min(max(float(request.get("wake_s", 0)), 0.0), MAX_RECORD_S) * SR) if wake else 0
                    except (TypeError, ValueError):
                        skip = 0
                    if request.get("follow") is not True and hasattr(engine, "new_conversation"):
                        engine.new_conversation()  # a wake word or a tap opens a new conversation
                    if wake and request.get("said") is True:
                        endpointer.started = True  # the question began in the wake audio: wait only for its end
                    frames = []
                elif kind == "end" and frames is not None:
                    finish()
                elif kind == "stop":
                    cancel.set()
                    frames = None
                    await ws.send_json({"type": "stopped"})
                elif kind == "text":
                    typed = request.get("text")
                    if not isinstance(typed, str) or not typed.strip() or len(typed) > MAX_TEXT:
                        continue
                    cancel.set()
                    cancel = threading.Event()
                    frames = None
                    key = request.get("key")
                    owner = textlock.check(device_id, key if isinstance(key, str) else None)
                    if key and not owner:  # the unlock ended (12 hours, a restart, locked): the phone shows the lock again
                        await ws.send_json({"type": "locked"})
                    who = OWNER_TYPED if owner else UNVERIFIED
                    loop.run_in_executor(None, work, np.zeros(0, dtype=np.int16), cancel, False, typed, who, None,
                                         request.get("speak") is not False)
                elif kind == "unlock":
                    password = request.get("password")
                    if isinstance(password, str) and 0 < len(password) <= 200:
                        loop.run_in_executor(None, unlock, password, threading.Event())  # not dropped by a later stop
                elif kind == "lock":
                    key = request.get("key")
                    textlock.end(key if isinstance(key, str) else None)
        except WebSocketDisconnect:
            pass
        finally:
            cancel.set()

    return app


if __name__ == "__main__":
    import uvicorn

    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    uvicorn.run(create_app(Engine(), DeviceStore()), host="127.0.0.1", port=8765,
                ws_max_size=MAX_FRAME_BYTES, log_level="warning")
