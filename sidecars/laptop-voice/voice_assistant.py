"""Assistant laptop voice sidecar.

Wake word (sherpa-onnx, on-device) -> record until silence -> faster-whisper (CPU, local)
-> Hermes OpenAI-compatible API on 127.0.0.1 (streamed) -> Piper TTS (local) -> speaker.

Privacy rules this file enforces:
- Audio before the wake word is only fed to the detector in memory; it is never stored or sent.
- In button/off mode the microphone is closed until you ask to talk.
- Recorded speech lives in memory until transcribed, then is discarded. Nothing is written to disk.
- The only network peer is Hermes on 127.0.0.1.
"""
from __future__ import annotations

import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from pathlib import Path

import httpx
import numpy as np
import sounddevice as sd
import yaml

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # start.cmd runs Python with -I, which leaves the script folder off the path
from speech_text import SentenceStream  # noqa: E402
from telemetry import StageTimer  # noqa: E402
from wake_stt import SttWake, match_wake  # noqa: E402
from waiting import WaitUpdates  # noqa: E402
from waitplan import WaitPlanner, needs_reasoning  # noqa: E402
from guest import Router  # noqa: E402
from clock import clock_line  # noqa: E402
from conversation import is_break, is_goodbye, offer_sign_up  # noqa: E402

SR = 16000
FRAME = 1280  # 80 ms at 16 kHz


def load_config() -> dict:
    cfg = yaml.safe_load((HERE / "config.yaml").read_text(encoding="utf-8"))
    cfg["models_dir"] = Path(os.path.expandvars(cfg["models_dir"]))
    cfg["metrics_file"] = Path(os.path.expandvars(cfg.get("metrics_file", "%USERPROFILE%\\.assistant\\logs\\voice-metrics.jsonl")))
    return cfg


def log_metrics(cfg: dict, **fields) -> None:
    """Append one JSON line of timings/levels. Never pass transcripts or audio here."""
    try:
        p = cfg["metrics_file"]
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **fields}, default=float) + "\n")
    except Exception as e:  # metrics must never take the assistant down
        say(f"(metrics not written: {e})")


def say(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def beep(freq: int, ms: int = 120) -> None:
    try:
        import winsound
        winsound.Beep(freq, ms)
    except Exception:
        pass


# ---------------------------------------------------------------- wake word
class WakeDetector:
    def __init__(self, cfg: dict):
        import sherpa_onnx
        import sentencepiece as spm
        d = cfg["models_dir"] / "sherpa-kws"
        phrase = cfg["wake"]["phrase"].strip().upper()
        toks = spm.SentencePieceProcessor(model_file=str(d / "bpe.model")).encode(phrase, out_type=str)
        self._kw = HERE / ".keywords.txt"  # tokens only, no audio
        self._kw.write_text(" ".join(toks) + f" @{phrase.replace(' ', '_')}\n", encoding="utf-8")
        pick = lambda part: str(sorted(d.glob(f"{part}-*[!8].onnx"))[0])
        self.spotter = sherpa_onnx.KeywordSpotter(
            tokens=str(d / "tokens.txt"), encoder=pick("encoder"), decoder=pick("decoder"), joiner=pick("joiner"),
            keywords_file=str(self._kw), keywords_threshold=float(cfg["wake"]["threshold"]),
            keywords_score=float(cfg["wake"].get("boost", 1.0)), num_threads=1)
        self.stream = self.spotter.create_stream()
        say(f"wake phrase '{cfg['wake']['phrase']}' -> {' '.join(toks)}")

    def feed(self, frame_i16: np.ndarray) -> bool:
        self.stream.accept_waveform(SR, frame_i16.astype(np.float32) / 32768.0)
        fired = False
        while self.spotter.is_ready(self.stream):
            self.spotter.decode_stream(self.stream)
            if self.spotter.get_result(self.stream):
                fired = True
                self.spotter.reset_stream(self.stream)
        return fired

    def reset(self) -> None:
        self.stream = self.spotter.create_stream()


# ---------------------------------------------------------------- microphone
class Mic:
    """One 16 kHz mono int16 input stream; frames go to a queue. Closed when not needed."""

    def __init__(self, device):
        self.device, self.q, self.stream = device, queue.Queue(maxsize=400), None

    def _cb(self, indata, frames, t, status):
        try:
            self.q.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    def open(self) -> None:
        if self.stream is None:
            self.stream = sd.InputStream(device=self.device, samplerate=SR, channels=1, dtype="int16",
                                         blocksize=FRAME, callback=self._cb)
            self.stream.start()

    def close(self) -> None:
        if self.stream is not None:
            self.stream.stop(); self.stream.close(); self.stream = None
        self.drain()

    def drain(self) -> None:
        while not self.q.empty():
            self.q.get_nowait()

    def backlog(self) -> list:
        """Every frame already waiting, oldest first."""
        frames = []
        while not self.q.empty():
            frames.append(self.q.get_nowait())
        return frames

    def read(self, timeout: float = 0.5):
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None


def db(frame: np.ndarray) -> float:
    return float(20 * np.log10(np.sqrt(np.mean((frame.astype(np.float32) / 32768.0) ** 2)) + 1e-9))


NOISE_MIN_DB, NOISE_MAX_DB = -65.0, -30.0


def noise_floor(levels: list[float]) -> float:
    """Room level from recent idle frames; ignores digital-silence start-up frames, clamped to a sane range."""
    real = [v for v in levels if v > -90.0]
    if not real:
        return -55.0
    return float(min(max(np.percentile(real, 30), NOISE_MIN_DB), NOISE_MAX_DB))


def record_utterance(mic: Mic, cfg: dict, noise_db: float, wait_s: float | None = None,
                     cancelled=lambda: False, strict: bool = False) -> np.ndarray | None:
    """Record from the (already open) mic until silence. Returns int16 audio or None if nothing said."""
    a = cfg["audio"]
    thresh = noise_db + float(a["speech_margin_db"])
    # In a conversation it takes clearer speech to start; once started, soft endings still count.
    start_at, need = thresh, 1
    if strict:
        start_at = max(noise_db + float(a.get("conversation_margin_db", 18.0)),
                       float(a.get("conversation_min_db", -40.0)))
        need = 2
    lead: list = []
    frames, started, silent_s, t0 = [], False, 0.0, time.time()
    fdur = FRAME / SR
    while True:
        if cancelled():
            return None
        f = mic.read()
        if f is None:
            continue
        loud = db(f) > thresh
        if started:
            frames.append(f)
            silent_s = 0.0 if loud else silent_s + fdur
            if silent_s >= float(a["end_silence_s"]) or len(frames) * fdur >= float(a["max_record_s"]):
                break
        elif db(f) > start_at:
            lead.append(f)
            if len(lead) >= need:
                started = True
                frames.extend(lead)
        else:
            lead.clear()
        if not started and time.time() - t0 > float(wait_s or a["start_timeout_s"]):
            return None
    return np.concatenate(frames)


# ---------------------------------------------------------------- STT / TTS
class STT:
    def __init__(self, cfg: dict):
        from faster_whisper import WhisperModel
        s = cfg["stt"]
        self.lang = s["language"]
        self.model = WhisperModel(s["model"], device="cpu", compute_type=s["compute_type"],
                                  cpu_threads=int(s.get("cpu_threads", 4)),
                                  download_root=str(cfg["models_dir"] / "whisper"))

    def transcribe(self, audio_i16: np.ndarray, quick: bool = False) -> str:
        """quick: one pass only. Retries on a hard clip can take 20 s, too long for a stop word."""
        return self.transcribe_scored(audio_i16, quick)[0]

    def transcribe_scored(self, audio_i16: np.ndarray, quick: bool = False) -> tuple[str, float | None]:
        """The words and how sure the recogniser is of them (0-1), or None when nothing was recognised."""
        once = {"temperature": 0.0, "condition_on_previous_text": False, "without_timestamps": True} if quick else {}
        segs, _ = self.model.transcribe(audio_i16.astype(np.float32) / 32768.0, language=self.lang,
                                        beam_size=1, vad_filter=True, **once)
        segs = list(segs)
        return " ".join(s.text.strip() for s in segs).strip(), speech_confidence(segs)


def speech_confidence(segments) -> float | None:
    """Whisper's average token probability over the words, lowered by how likely each part was not speech at all."""
    total = sum(max(1, len(s.text.split())) for s in segments)
    if not total:
        return None
    score = sum(math.exp(min(0.0, s.avg_logprob)) * (1.0 - s.no_speech_prob) * max(1, len(s.text.split()))
                for s in segments)
    return round(score / total, 3)


def stt_for(cfg: dict, main: "STT", key: str) -> "STT":
    """The model set under `stt.<key>`, or the main one if that is unset or the same."""
    name = cfg["stt"].get(key)
    if not name or name == cfg["stt"]["model"]:
        return main
    return STT({**cfg, "stt": {**cfg["stt"], "model": name}})


def deepen(pcm, rate: int, semitones: float, hall: float) -> np.ndarray:
    """Lower the voice by some semitones (it also gets slower) and add a soft echo, as in a great hall."""
    pcm = np.asarray(pcm).reshape(-1)
    x = pcm.astype(np.float32) / (32768 if pcm.dtype == np.int16 else 1)
    if semitones:
        f = 2 ** (semitones / 12)
        x = np.interp(np.arange(int(len(x) / f)) * f, np.arange(len(x)), x).astype(np.float32)
    if hall:
        taps = ((47, 0.5), (83, 0.35), (131, 0.25), (197, 0.15))
        y = np.concatenate([x, np.zeros(int(rate * 0.25), np.float32)])  # room for the echo to fade
        for ms, gain in taps:
            d = int(rate * ms / 1000)
            y[d:d + len(x)] += gain * hall * x
        x = np.clip(y / (1 + 0.5 * hall), -1, 1)
    return x


class Speaker:
    """Speaks sentences in order on a background thread (Kokoro or Piper, both local)."""
    synth_ms = 0.0  # time spent making speech, for the stage timings

    def __init__(self, cfg: dict):
        t = cfg["tts"]
        self.engine, self.name = t.get("engine", "piper"), t["voice"]
        self.speed, self.lang = float(t.get("speed", 1.0)), t.get("lang", "en-gb")
        self.pitch, self.hall = float(t.get("pitch", 0)), float(t.get("hall", 0))  # Assistant's deeper voice
        if self.engine == "kokoro":
            from kokoro_onnx import Kokoro
            d = cfg["models_dir"] / "kokoro"
            self.voice = Kokoro(str(d / "kokoro-v1.0.onnx"), str(d / "voices-v1.0.bin"))
            self.synth("Ready.")  # warm up so the first real reply is not slower
        else:
            from piper import PiperVoice
            self.voice = PiperVoice.load(str(cfg["models_dir"] / "piper" / f"{self.name}.onnx"))
        self.enabled = bool(cfg["tts"]["speak"])
        self.generation = 0  # bumped by stop(); older sentences are dropped
        self.speaking = ""  # text queued or playing, so the mic check can ignore our own words
        self.start()

    def start(self) -> None:
        """One thread makes speech ahead of time, another plays it, so sentences follow without gaps."""
        self.q: queue.Queue = queue.Queue()  # (generation, sentence); a task stays open until it has been played
        self.audio: queue.Queue = queue.Queue(maxsize=3)  # (generation, [(samples, rate), ...])
        threading.Thread(target=self._make, daemon=True).start()
        threading.Thread(target=self._play, daemon=True).start()

    def _make(self):
        while True:
            generation, text = self.q.get()
            if generation != self.generation:
                self.q.task_done()
                continue
            t = time.perf_counter()
            try:
                chunks = list(self.synth(text))
            except Exception as e:  # keep speaking later sentences
                say(f"(could not speak that sentence: {e})")
                chunks = []
            self.synth_ms += (time.perf_counter() - t) * 1000
            self.audio.put((generation, chunks))

    def open_output(self, rate: int, dtype: str):
        stream = sd.OutputStream(samplerate=rate, channels=1, dtype=dtype)
        stream.start()
        return stream

    def _play(self):
        stream, form = None, None
        while True:
            try:
                generation, chunks = self.audio.get(timeout=0.5)
            except queue.Empty:
                if stream is not None and not self.busy():  # nothing more coming: release the device
                    stream.stop()
                    stream.close()
                    stream = None
                continue
            try:
                for pcm, rate in chunks:
                    if generation != self.generation:
                        break
                    pcm = np.asarray(pcm).reshape(-1)
                    if stream is None or form != (rate, pcm.dtype.name):
                        if stream is not None:
                            stream.close()
                        form = (rate, pcm.dtype.name)
                        stream = self.open_output(*form)
                    pause = np.zeros(rate // 10, dtype=pcm.dtype)  # a short breath between sentences
                    data = np.concatenate([pcm, pause]).reshape(-1, 1)
                    for i in range(0, len(data), rate // 10):  # small blocks, so a stop is quick
                        if generation != self.generation:
                            stream.abort()
                            stream.close()
                            stream = None
                            break
                        stream.write(data[i:i + rate // 10])
            except Exception as e:
                say(f"(could not play that sentence: {e})")
                stream = None
            finally:
                self.q.task_done()

    def synth(self, text: str):
        """Return a list or iterator of (samples, sample_rate)."""
        if self.engine == "kokoro":
            # spoken faster here, so it is back to normal pace once deepened
            speed = self.speed / 2 ** (self.pitch / 12)
            chunks = [self.voice.create(text, voice=self.name, speed=speed, lang=self.lang)]
        else:
            chunks = ((c.audio_int16_array, c.sample_rate) for c in self.voice.synthesize(text))
        if not (self.pitch or self.hall):
            return chunks
        return [(deepen(pcm, rate, self.pitch, self.hall), rate) for pcm, rate in chunks]

    def say(self, text: str):
        if self.enabled and text.strip():
            if not self.busy():
                self.speaking = ""
            self.speaking = f"{self.speaking} {text}"
            self.q.put((self.generation, text))

    def stop(self):
        self.generation += 1  # the player notices within a tenth of a second
        for waiting in (self.q, self.audio):
            while True:
                try:
                    waiting.get_nowait()
                except queue.Empty:
                    break
                self.q.task_done()

    def busy(self) -> bool:
        return self.q.unfinished_tasks > 0


# ---------------------------------------------------------------- Hermes
class AgentClient:
    timer = None  # a StageTimer for the current turn, if any: tool time is counted on it

    def __init__(self, cfg: dict):
        h = cfg["agent"]
        key = subprocess.run(h["key_command"], capture_output=True, text=True, timeout=30).stdout.strip()
        if not key:
            sys.exit("Could not read the Hermes API key from Ubuntu.")
        self.client = httpx.Client(base_url=h["base_url"], timeout=float(h["timeout_s"]),
                                   headers={"Authorization": f"Bearer {key}"})
        del key
        self.voice_prompt = h.get("voice_prompt", "")
        self.on_tool = None  # called with a tool name when one starts
        self.session =f"{h['session_prefix']}-{time.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6]}"
        models = self.client.get("/models").json().get("data", [])
        self.model = models[0]["id"] if models else "hermes-agent"
        say(f"Hermes reachable, model '{self.model}', session {self.session}")

    def ask_stream(self, text: str):
        """Yield reply text deltas from a streamed chat completion (reasoning excluded)."""
        # The clock rides with the question, not in the system prompt: Hermes puts the system
        # prompt first, so a time that changed every minute made the model re-read the whole
        # day's conversation (30+ s) before each answer.
        messages = [{"role": "user", "content": f"({clock_line()})\n{text}"}]
        if self.voice_prompt:
            messages.insert(0, {"role": "system", "content": self.voice_prompt})
        body = {"model": self.model, "stream": True, "messages": messages,
                # reasoning delays the first word, so voice uses it only for sums
                "model_options": {"reasoning_effort": "low" if needs_reasoning(text) else "none"}}
        with self.client.stream("POST", "/chat/completions", json=body,
                                headers={"X-Hermes-Session-Id": self.session}) as r:
            r.raise_for_status()
            # Leaving early closes the stream, and Hermes then ends the turn.
            yield from reply_pieces(r.iter_lines(), self.on_tool, self.timer)


# A reply this long is an answer, not a "let me check" before a tool.
ANSWER_CHARS = 120


def reply_pieces(lines, on_tool=None, timer=None):
    """Reply text deltas from Hermes's SSE lines, one answer per question.

    Hermes streams every step of a turn, including text the model writes beside a
    tool call. A model stuck in a loop writes its whole answer, calls the same tool
    again and writes the answer again, so the listener heard it many times. Once an
    answer has gone out, a further tool call ends the reply instead; and a step that
    only repeats what an earlier step said (a short answer, under that length) is
    held back and dropped.
    """
    said = 0
    earlier: list[str] = []  # what each finished step said, simplified
    step, held, holding = "", [], False

    def end_step():
        nonlocal step, held, holding
        if step.strip():
            earlier.append(_plain(step))
        step, held, holding = "", [], bool(earlier)

    for line in lines:
        if not line or line.startswith(":") or not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            if timer:
                timer.tool_ended()
            return
        try:
            evt = json.loads(data)
        except json.JSONDecodeError:
            continue
        if isinstance(evt, dict) and evt.get("tool") and evt.get("status") == "running":
            if said >= ANSWER_CHARS:
                return
            end_step()
            if timer:
                timer.tool_started()
            if on_tool:
                on_tool(evt["tool"])
            continue
        if not isinstance(evt, dict) or evt.get("object", "chat.completion.chunk") != "chat.completion.chunk":
            continue  # e.g. hermes.tool.progress events
        choices = evt.get("choices")
        for ch in choices if isinstance(choices, list) else []:
            delta = ch.get("delta") if isinstance(ch, dict) else None
            piece = delta.get("content") if isinstance(delta, dict) else None
            if not (isinstance(piece, str) and piece):
                continue
            if timer:
                timer.tool_ended()  # the agent is writing again: a running tool has answered
            step += piece
            if holding:
                now = _plain(step)
                if any(e.startswith(now) for e in earlier):
                    held.append(piece)  # so far only a repeat: wait and see
                    continue
                holding, piece = False, "".join(held) + piece  # something new: say it all
            said += len(piece)
            yield piece


def _plain(text: str) -> str:
    """Words only, for spotting a repeat that differs in spacing or punctuation."""
    return re.sub(r"\W+", " ", text).lower().strip()


def strip_think(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S)


# ---------------------------------------------------------------- main loop
def only_one(name: str = r"Local\AssistantLaptopVoice"):
    """Windows named mutex: two copies would both hear the wake word and answer over each other."""
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, False, name)
    return handle if handle and ctypes.get_last_error() != 183 else None  # 183: already exists


class Assistant:
    def __init__(self):
        self.cfg = load_config()
        self.mode = self.cfg["mode"]
        self.talk_now = threading.Event()
        say("loading speech models (local)...")
        self.stt = STT(self.cfg)
        self.tts = Speaker(self.cfg)
        self.wake_stt = stt_for(self.cfg, self.stt, "wake_model")
        self.stop_stt = stt_for(self.cfg, self.stt, "stop_model")
        if self.cfg["wake"].get("method") == "stt":
            self.wake = SttWake(self.cfg, self.wake_stt.transcribe, db, noise_floor)
        else:
            self.wake = WakeDetector(self.cfg)
        self.agent = AgentClient(self.cfg)
        self.router = Router(self.cfg, "laptop")
        self.mic = Mic(self.cfg["audio"]["input_device"])
        self.noise_db = -55.0
        self.talk = self.cfg.get("conversation") or {}
        self.planner = WaitPlanner(self.cfg["metrics_file"])

    def keyboard(self):
        for line in sys.stdin:
            c = line.strip().lower()
            if c in ("w", "b", "o"):
                self.mode = {"w": "wake", "b": "button", "o": "off"}[c]
                say(f"mode -> {self.mode}")
            elif c == "q":
                os._exit(0)
            elif c == "":
                if self.mode == "button":
                    self.talk_now.set()
                else:
                    self.tts.stop()

    def calibrate(self):
        frames = [self.mic.read(1.0) for _ in range(14)]
        self.noise_db = noise_floor([db(f) for f in frames[4:] if f is not None])  # skip mic start-up frames

    def turn(self, wake_db: float | None = None, wait_s: float | None = None, heard: tuple | None = None) -> str:
        """One exchange. Returns "ok", "silence", "unclear" or "bye"."""
        if heard is None:
            say(">>> LISTENING (speak now; stops after silence) <<<" if wait_s is None else
                ">>> IN CONVERSATION - mic on (say goodbye to end) <<<")
        if wait_s is None and heard is None:
            beep(880)
        t_rec = time.time()
        mode = self.mode
        if heard is None:
            audio = record_utterance(self.mic, self.cfg, self.noise_db, wait_s, lambda: self.mode != mode,
                                     strict=wait_s is not None)
        else:
            audio = heard[0]  # the question came in the same breath as the wake phrase
        if wait_s is None:
            beep(440)
        if audio is None:
            say("no speech heard")
            log_metrics(self.cfg, event="turn", outcome="no_speech", mode=self.mode, wake_db=wake_db,
                        noise_db=round(self.noise_db, 1))
            return "silence"
        t_end = time.time()
        speech_db = round(float(np.percentile([db(audio[i:i + FRAME]) for i in range(0, len(audio) - FRAME, FRAME)] or [-99], 90)), 1)
        rec_s = round(len(audio) / SR, 2)
        confidence = None  # the recogniser's, when this turn's own recording was read
        if heard and self.wake_stt is not self.stt:  # read the question again with the accurate model
            wake = self.cfg["wake"]
            again = match_wake(self.stt.transcribe(audio), [wake["phrase"], *wake.get("also", [])])
            text = again or heard[1]
        elif heard:
            text = heard[1]
        else:
            text, confidence = self.stt.transcribe_scored(audio)
        who = self.router.who(audio)
        del audio  # discard the recording
        t_stt = time.time()
        timer = StageTimer()
        timer.add("stt_ms", (t_stt - t_end) * 1000)
        tts_before = self.tts.synth_ms
        if not text:
            say("could not make out any words"); return "unclear"
        say(f"you: {text}   (stt {t_stt - t_end:.2f}s)")
        if is_goodbye(text):
            self.tts.say("Goodbye. Call me when you need me.")  # never speak the wake phrase itself
            return "bye"
        sentences, reply, first = SentenceStream(), "", None
        try:
            wait_kind, phrases, first_after = self.planner.plan(text)
            if float(self.talk.get("wait_update_s", 2.0)) <= 0:
                first_after = 0  # switched off
            reply_after = None
            with WaitUpdates(self.tts, first_after, since=t_end, phrases=phrases,
                             gap_s=float(self.talk.get("wait_gap_s", 2.0))) as waiting:
                self.agent.on_tool = waiting.on_tool
                self.agent.timer = timer
                if who is not None:
                    say(f"speaker: {who.name or who.level} ({who.role}, score {who.score:.2f})")
                for piece in timer.timed(self.router.reply(who, text, self.agent.ask_stream, confidence=confidence)):
                    if first is None:
                        first = time.time()
                        reply_after = first - t_end
                    reply += piece
                    for s in sentences.feed(piece):
                        waiting.before_reply()
                        self.tts.say(s)
                for s in sentences.flush():
                    waiting.before_reply()
                    self.tts.say(s)
        except httpx.HTTPError as e:
            say(f"Hermes error: {e}"); return "unclear"
        t_done = time.time()
        self.agent.on_tool = None
        self.agent.timer = None
        timer.add("tts_ms", self.tts.synth_ms - tts_before)  # speech made so far; the rest is still playing
        if reply_after is not None:
            self.planner.record(wait_kind, reply_after)
        say(f"assistant: {strip_think(reply).strip()}")
        stt_s, first_s, full_s = t_stt - t_end, (first or t_done) - t_stt, t_done - t_stt
        say(f"timing: stt {stt_s:.2f}s | first token {first_s:.2f}s | full reply {full_s:.2f}s | "
            f"end of speech -> first token {stt_s + first_s:.2f}s")
        log_metrics(self.cfg, event="turn", outcome="ok", mode=self.mode, wake_db=wake_db,
                    wait_kind=wait_kind, reply_after_s=reply_after and round(reply_after, 2),
                    who_role=who and who.role, who_level=who and who.level, who_score=who and round(who.score, 2),
                    noise_db=round(self.noise_db, 1), speech_db=speech_db, record_s=rec_s,
                    wait_after_wake_s=round(t_end - t_rec - rec_s, 2), stt_s=round(stt_s, 2),
                    first_token_s=round(first_s, 2), full_reply_s=round(full_s, 2),
                    words_in=len(text.split()), words_out=len(strip_think(reply).split()),
                    stt_confidence=confidence, **timer.fields())
        if who is not None and who.level == "unknown" and rec_s >= 1.5 and self.talk.get("offer_sign_up") \
                and not self.router.offered and not self.router.session_name:
            self.sign_up()
        return "ok"

    def finish_speaking(self) -> bool:
        """Wait for the reply to be spoken. A break word cuts it off; returns True if it did.

        The mic also hears the reply itself, so only break words that the reply does not contain count.
        """
        self.mic.drain()
        recent: deque = deque(maxlen=31)  # 2.5 s, in memory only
        since, cut = 0, False
        while self.tts.busy():
            f = self.mic.read(0.1)
            if f is None:
                continue
            late = self.mic.backlog()  # a check takes over 1 s: catch up, so the next one hears the newest audio
            recent.extend([f, *late])
            since += 1 + len(late)
            if since >= 8 and any(db(x) > self.noise_db + float(self.cfg["audio"]["speech_margin_db"]) for x in recent):
                since = 0
                if is_break(self.stop_stt.transcribe(np.concatenate(recent), quick=True), self.tts.speaking):
                    say("(stopped - listening)")
                    self.tts.stop()
                    cut = True
                    break
        time.sleep(0.5 if cut else 0.25)  # let the room go quiet, and the break word finish
        self.mic.drain()
        self.wake.reset()
        return cut

    def converse(self):
        """After a wake: keep listening until goodbye, silence, the time limit, or the mode changes."""
        idle = float(self.talk.get("idle_s", 60))
        end_by = time.time() + float(self.talk.get("max_minutes", 10)) * 60
        last_heard = time.time()
        while self.mode == "wake" and time.time() < end_by:
            self.finish_speaking()
            outcome = self.turn(wait_s=max(1.0, idle - (time.time() - last_heard)))
            if outcome == "ok":
                last_heard = time.time()
            elif outcome in ("bye", "silence") or time.time() - last_heard >= idle:
                break
        self.finish_speaking()
        beep(440)
        say("conversation ended - say the wake word to start again")

    def sign_up(self):
        def tell(text):
            say(f"assistant: {text}")
            self.tts.say(text)
            self.finish_speaking()

        def ask(question, pause_s=None):
            tell(question)
            cfg = self.cfg
            if pause_s:  # spelling: allow gaps between letters
                cfg = {**cfg, "audio": {**cfg["audio"], "end_silence_s": pause_s, "max_record_s": 30}}
            audio = record_utterance(self.mic, cfg, self.noise_db, 10.0, lambda: self.mode == "off")
            if audio is None:
                return None
            heard = self.stt.transcribe(audio)
            say(f"heard: {heard}")
            return heard

        def record(seconds):
            beep(880)
            say(">>> RECORDING for sign-up <<<")
            self.mic.drain()
            frames, end = [], time.time() + seconds
            while time.time() < end and self.mode != "off":
                f = self.mic.read()
                if f is not None:
                    frames.append(f)
            beep(440)
            say("recording stopped")
            return np.concatenate(frames) if frames else np.zeros(0, dtype=np.int16)

        r = self.router
        r.offered = True
        name, temporary = offer_sign_up(r.store, r.embedder, (r.sure, r.unsure), ask, tell, record,
                             lambda text: print(f"\n{text}\n", flush=True),
                             spell=lambda question: ask(question, pause_s=2.0))
        if name:
            r.greeted.add(name)
            r.adopt(name)  # keep what they already said in this conversation
        r.session_name = temporary

    def run(self):
        threading.Thread(target=self.keyboard, daemon=True).start()
        say("commands: w=wake word, b=button (Enter to talk), o=off, Enter=stop speaking, q=quit")
        say(f"mode: {self.mode}")
        last_fire = 0.0
        recent: list[float] = []
        while True:
            if self.mode == "off":
                self.mic.close(); time.sleep(0.3); continue
            if self.mode == "button":
                self.mic.close()
                if not self.talk_now.wait(0.3):
                    continue
                self.talk_now.clear()
                self.mic.open(); self.calibrate(); self.turn(); self.mic.close()
                continue
            # wake mode: mic open, frames go only to the in-memory detector
            if self.mic.stream is None:
                self.mic.open(); self.calibrate(); self.wake.reset()
                say(f"wake word listening - say '{self.cfg['wake']['phrase']}'")
            f = self.mic.read()
            if f is None:
                continue
            recent.append(db(f)); del recent[:-25]  # ~2 s of levels (numbers only, no audio kept)
            if self.wake.feed(f) and time.time() - last_fire > float(self.cfg["wake"]["cooldown_s"]):
                last_fire = time.time()
                wake_db = round(max(recent), 1)
                history = list(getattr(self.wake, "levels", ())) or recent[:-10]
                self.noise_db = noise_floor(history)  # room level from the quieter recent frames
                say(f"wake word detected (your level {wake_db} dB, room {self.noise_db:.1f} dB)")
                self.tts.stop()
                self.mic.drain()
                self.router.keep_history = bool(self.talk.get("enabled"))
                asked = getattr(self.wake, "remainder", "")
                outcome = self.turn(wake_db, heard=(self.wake.audio, asked) if asked else None)
                self.wake.audio, self.wake.remainder = None, ""
                if self.talk.get("enabled") and outcome in ("ok", "unclear"):
                    self.converse()
                self.router.end_conversation()
                self.mic.drain(); self.wake.reset()
                last_fire = time.time()


if __name__ == "__main__":
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    lock = only_one()  # held until this process exits
    if lock is None:
        sys.exit("Assistant voice is already running in another window. Use that one, or close it first (q + Enter).")
    try:
        Assistant().run()
    except KeyboardInterrupt:
        pass
