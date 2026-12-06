"""Why is the wake word missed with this microphone? Compares, on the same spoken tries:

  A  keyword detector on the current capture (Windows converts to 16 kHz)
  B  keyword detector on a native-rate capture, converted here with a proper filter
  C  speech-to-text of that audio (what the PC actually hears)

Audio stays in memory. Saved: counts, levels and the text heard during these test prompts only.
The microphone opens only after you press Enter.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import voice_assistant as z  # noqa: E402

PHRASES = ["hey buddy", "okay computer", "hello assistant"]
TRIES = 5
SECONDS = 3.0
RESULT = Path(os.path.expanduser("~")) / ".assistant" / "logs" / "wake-test2.json"


def to_16k(x: np.ndarray, rate: int) -> np.ndarray:
    """Low-pass (windowed sinc) then resample. x is float in -1..1."""
    if rate == z.SR:
        return x
    taps = 255
    n = np.arange(taps) - (taps - 1) / 2
    cutoff = 0.45 * z.SR / rate
    kernel = 2 * cutoff * np.sinc(2 * cutoff * n) * np.hamming(taps)
    y = np.convolve(x, kernel / kernel.sum(), mode="same")
    return np.interp(np.arange(0, len(y), rate / z.SR), np.arange(len(y)), y)


def wasapi_input():
    for api in sd.query_hostapis():
        if "WASAPI" in api["name"] and api["default_input_device"] >= 0:
            index = api["default_input_device"]
            info = sd.query_devices(index)
            return index, int(info["default_samplerate"]), min(2, info["max_input_channels"])
    return None


def record(current_device) -> tuple[np.ndarray, np.ndarray | None]:
    """Capture the same moment both ways. Returns (current 16 kHz int16, native-rate version as 16 kHz int16)."""
    a, b = [], []
    first = sd.InputStream(device=current_device, samplerate=z.SR, channels=1, dtype="int16",
                           callback=lambda d, *_: a.append(d[:, 0].copy()))
    native = wasapi_input()
    second = None
    if native:
        index, rate, channels = native
        second = sd.InputStream(device=index, samplerate=rate, channels=channels, dtype="float32",
                                callback=lambda d, *_: b.append(d[:, 0].copy()))
    streams = [s for s in (first, second) if s is not None]
    for s in streams:
        s.start()
    time.sleep(SECONDS)
    for s in streams:
        s.stop()
        s.close()
    current = np.concatenate(a)
    better = None
    if b:
        better = (np.clip(to_16k(np.concatenate(b), native[1]), -1, 1) * 32767).astype(np.int16)
    return current, better


def detect(detector, audio) -> bool:
    detector.reset()
    padded = np.concatenate([np.zeros(8000, np.int16), audio, np.zeros(16000, np.int16)])
    return any([detector.feed(padded[i:i + z.FRAME]) for i in range(0, len(padded) - z.FRAME, z.FRAME)])


def main() -> None:
    cfg = z.load_config()
    quiet, z.say = z.say, lambda message: None
    detectors = {}
    for phrase in PHRASES:
        cfg["wake"] = {**cfg["wake"], "phrase": phrase, "threshold": 0.15, "boost": 1.0}
        detectors[phrase] = z.WakeDetector(cfg)
    z.say = quiet
    stt = z.STT(cfg)
    print("\nClose the Assistant voice window first (q + Enter).")
    print("Speak normally, from where you usually sit. The text heard is shown and saved for these prompts only.")
    input("Press Enter to start. ")
    results = {}
    for phrase in PHRASES:
        input(f"\nNext: \"{phrase}\". Press Enter when ready. ")
        r = {"A_current": 0, "B_native": 0, "C_text": 0, "heard": [], "tries": TRIES}
        for i in range(TRIES):
            print(f"  {i + 1}/{TRIES}  SAY NOW: {phrase}", flush=True)
            current, better = record(cfg["audio"]["input_device"])
            r["A_current"] += int(detect(detectors[phrase], current))
            best = better if better is not None else current
            r["B_native"] += int(better is not None and detect(detectors[phrase], better))
            text = stt.transcribe(best)
            r["C_text"] += int(phrase in " ".join(re.findall(r"[a-z]+", text.lower())))
            r["heard"].append(text)
            print(f"        text heard: {text!r}")
            del current, better, best
        results[phrase] = r
    RESULT.parent.mkdir(parents=True, exist_ok=True)
    native = wasapi_input()
    RESULT.write_text(json.dumps({"when": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                  "native_rate": native and native[1], "results": results}, indent=1),
                      encoding="utf-8")
    print(f"\n{'phrase':16s} A-current  B-native  C-text")
    for phrase, r in results.items():
        print(f"{phrase:16s} {r['A_current']}/{TRIES}        {r['B_native']}/{TRIES}       {r['C_text']}/{TRIES}")
    print("\nDone. The microphone is off.")


if __name__ == "__main__":
    main()
