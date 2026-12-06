"""Opt-in voice recognition: who is speaking, and what that person may reach.

A recognised voice only ever *restricts* or names. It never unlocks anything. Only a voiceprint (numbers),
the name, role and consent record are stored, encrypted for this Windows account. No audio is kept.

  python voiceid.py enrol <name> [--admin]    record consent and a voiceprint on this PC
  python voiceid.py list
  python voiceid.py delete <name>
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SR = 16000
MIN_SPEECH_S = 1.0  # shorter than this cannot be judged
DEFAULT_FILE = Path(os.path.expanduser("~")) / ".assistant" / "voiceid" / "prints.bin"
NOTICE = ("I am about to record your voice so I can recognise you and use your name. "
          "I keep a voiceprint, which is a list of numbers, encrypted on this computer. I do not keep the audio. "
          "The owner of this computer can see who is enrolled. You can ask to be deleted at any time.")
PASSAGE = ("The morning train was late again, so I walked to the station with a cup of tea. "
           "My neighbour asked whether the weather would stay dry for the weekend. "
           "I told her that I had seven things to finish before lunch, and then we both laughed. "
           "Later I wrote a short list: bread, oranges, batteries, and a birthday card.")


# ---------------------------------------------------------------- encryption (Windows DPAPI)
class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(function: str, data: bytes) -> bytes:
    buffer = ctypes.create_string_buffer(data, len(data))
    source, out = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), _Blob()
    if not getattr(ctypes.windll.crypt32, function)(ctypes.byref(source), None, None, None, None, 1,
                                                    ctypes.byref(out)):
        raise OSError(f"{function} failed")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(out.data)


# ---------------------------------------------------------------- store and decisions
@dataclass(frozen=True)
class Who:
    role: str  # "admin" or "guest"
    name: str | None  # only set when the match is sure
    level: str  # "off", "sure", "unsure", "unknown"
    score: float = 0.0
    same: float | None = None  # a follow-up: how close to the voice already verified in this conversation


def _unit(v) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32)
    return v / (np.linalg.norm(v) + 1e-9)


class VoiceStore:
    def __init__(self, path: Path = DEFAULT_FILE):
        self.path = path

    def people(self) -> dict:
        try:
            return json.loads(_dpapi("CryptUnprotectData", self.path.read_bytes()))
        except FileNotFoundError:
            return {}

    def _save(self, people: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(_dpapi("CryptProtectData", json.dumps(people).encode()))
        os.replace(tmp, self.path)

    def enrol(self, name: str, role: str, prints: list, consent: bool, agreed_to: str = NOTICE) -> None:
        if consent is not True:
            raise PermissionError("no consent, nothing stored")
        name = re.sub(r"[^\w .'-]", "", name).strip()[:30]
        if not name or role not in ("admin", "guest") or not prints:
            raise ValueError("need a name, a role and at least one voiceprint")
        people = self.people()
        if role == "admin" and any(p["role"] == "admin" and n != name for n, p in people.items()):
            raise ValueError("there is already an admin")
        people[name] = {"role": role, "prints": [_unit(p).tolist() for p in prints],
                        "consent": {"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "agreed_to": agreed_to}}
        self._save(people)

    def delete(self, name: str) -> bool:
        people = self.people()
        if people.pop(name, None) is None:
            return False
        self._save(people)
        return True

    def identify(self, embedding, sure: float, unsure: float, margin: float = 0.05) -> Who:
        """No admin enrolled: recognition is off. Otherwise anything short of a sure admin match is a guest."""
        people = self.people()
        if not any(p["role"] == "admin" for p in people.values()):
            return Who("admin", None, "off")
        if embedding is None:
            return Who("guest", None, "unsure")
        scores = self.ranked(embedding)
        best, name = scores[0]
        if best < unsure:
            return Who("guest", None, "unknown", best)
        if best < sure or (len(scores) > 1 and best - scores[1][0] < margin):
            return Who("guest", None, "unsure", best)
        return Who(people[name]["role"], name, "sure", best)


    def ranked(self, embedding) -> list[tuple[float, str]]:
        """(best score, name) for everyone enrolled, closest first."""
        e = _unit(embedding)
        return sorted(((max(float(np.dot(e, _unit(v))) for v in p["prints"]), n) for n, p in self.people().items()),
                      reverse=True)


class Embedder:
    def __init__(self, model: Path):
        import sherpa_onnx

        self.extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model), num_threads=2))

    def embed(self, audio_i16: np.ndarray) -> np.ndarray | None:
        if len(audio_i16) < MIN_SPEECH_S * SR:
            return None
        stream = self.extractor.create_stream()
        stream.accept_waveform(SR, audio_i16.astype(np.float32) / 32768.0)
        stream.input_finished()
        return _unit(self.extractor.compute(stream))


def speech_pieces(audio_i16: np.ndarray, seconds: float = 5.0) -> list[np.ndarray]:
    """Cut an enrolment recording into pieces, dropping the mostly silent ones."""
    n = int(seconds * SR)
    pieces = [audio_i16[i:i + n] for i in range(0, len(audio_i16) - n + 1, n)]
    return [p for p in pieces if np.sqrt(np.mean((p / 32768.0) ** 2)) > 0.01]


MAX_PEOPLE = 20
NAME_OK = re.compile(r"^[A-Za-z][A-Za-z .'-]{0,29}$")


def prints_from(embedder, audio_i16: np.ndarray) -> list:
    """Voiceprints from an enrolment recording; the caller drops the audio afterwards."""
    return [e for e in (embedder.embed(piece) for piece in speech_pieces(audio_i16)) if e is not None]


def enrol_guest(store: VoiceStore, embedder, thresholds: tuple, name: str, audio_i16: np.ndarray) -> tuple[bool, str]:
    """A new guest from a recording made after they agreed to the notice. Never an admin, never replaces anyone."""
    name = " ".join(name.split())
    if not NAME_OK.match(name):
        return False, "Use a first name with letters only."
    people = store.people()
    if name.lower() in {n.lower() for n in people}:
        return False, f"Someone called {name} is already enrolled."
    if len(people) >= MAX_PEOPLE:
        return False, "Assistant can't remember any more people."
    prints = prints_from(embedder, audio_i16)
    if len(prints) < 3:
        return False, "Not enough speech was heard. Nothing was saved. Try again closer to the phone."
    if any(store.identify(p, *thresholds).score >= thresholds[0] for p in prints):
        return False, "That voice sounds like someone already enrolled, so nothing was saved."
    store.enrol(name, "guest", prints, consent=True)
    return True, f"Saved {name} as a guest."


def add_admin_prints(store: VoiceStore, embedder, thresholds: tuple, audio_i16: np.ndarray) -> tuple[bool, str]:
    """The admin's voice as this microphone hears it, added to their existing voiceprints (password checked first)."""
    people = store.people()
    admin = next((n for n, p in people.items() if p["role"] == "admin"), None)
    if admin is None:
        return False, "There is no owner voice to add to. Enrol on the PC first."
    prints = prints_from(embedder, audio_i16)
    if len(prints) < 3:
        return False, "Not enough speech was heard. Nothing was saved."
    for p in prints:
        who = store.identify(p, *thresholds)
        if who.level == "sure" and who.name != admin:
            return False, "That sounds like someone else who is enrolled, so nothing was saved."
    owner = people[admin]
    had = owner.get("phone_prints", 0)
    base, phone = owner["prints"][:len(owner["prints"]) - had], owner["prints"][len(owner["prints"]) - had:]
    phone = (phone + [_unit(p).tolist() for p in prints])[-30:]  # the newest phone prints; the PC's stay
    owner["prints"], owner["phone_prints"] = base + phone, len(phone)
    store._save(people)
    return True, "Added your voice as this phone hears it."


# ---------------------------------------------------------------- command line
def _enrol_here(store: VoiceStore, name: str, role: str) -> int:
    import sounddevice as sd

    from voice_assistant import Speaker, load_config

    cfg = load_config()
    cfg["tts"] = {**cfg["tts"], "speak": False}
    voice = Speaker(cfg)
    print(f"\nFor {name} ({role}):\n{NOTICE}\n")
    for pcm, rate in voice.synth(NOTICE):
        sd.play(pcm, samplerate=rate, blocking=True)
    if input(f"{name}, do you agree? Type yes to agree: ").strip().lower() != "yes":
        print("Nothing recorded, nothing stored.")
        return 1
    print(f"\nRead this aloud in your normal voice:\n\n{PASSAGE}\n")
    input("Press Enter, then read. Recording lasts 30 seconds. ")
    print(">>> RECORDING <<<")
    audio = sd.rec(30 * SR, samplerate=SR, channels=1, dtype="int16", device=cfg["audio"]["input_device"])
    sd.wait()
    print("Recording stopped.")
    embedder = Embedder(cfg["models_dir"] / "speaker" / "campplus_en.onnx")
    prints = [embedder.embed(p) for p in speech_pieces(audio[:, 0])]
    del audio  # the recording is never written anywhere
    if len(prints) < 3:
        print("Too little speech heard. Nothing stored. Try again closer to the microphone.")
        return 1
    store.enrol(name, role, prints, consent=True)
    print(f"Enrolled {name}. The audio has been discarded.")
    return 0


def main(argv: list[str]) -> int:
    store = VoiceStore()
    if len(argv) >= 2 and argv[0] == "enrol":
        return _enrol_here(store, argv[1], "admin" if "--admin" in argv else "guest")
    if argv == ["list"]:
        for name, p in store.people().items():
            print(f"{name}  {p['role']}  agreed {p['consent']['when']}")
        return 0
    if len(argv) == 2 and argv[0] == "delete":
        print("deleted" if store.delete(argv[1]) else "no such person")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main(sys.argv[1:]))
