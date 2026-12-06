"""Try wake phrases with your own voice. Saves counts and sound levels only: no audio, no words.

For each phrase you say it 5 times, one per prompt. Every phrase is listened for at two sensitivities.
Then talk normally for 40 seconds to count false wakes. The microphone opens only after you press Enter.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import voice_assistant as z  # noqa: E402

PHRASES = ["hey buddy", "hello computer", "okay computer", "hello krishna", "hello assistant", "hello buddy"]
LEVELS = {"normal": 0.25, "sensitive": 0.10}
TRIES = 5
WINDOW_S = 3.0
TALK_S = 40.0
RESULT = Path(os.path.expanduser("~")) / ".assistant" / "logs" / "wake-test.json"


def listen(mic, detectors, seconds):
    """Feed the detectors for a while. Returns (times each fired, peak dB, share of clipped samples, floor dB)."""
    for d in detectors.values():
        d.reset()
    mic.drain()
    fired = {k: 0 for k in detectors}
    levels, clipped, total = [], 0, 0
    end = time.time() + seconds
    while time.time() < end:
        frame = mic.read(0.5)
        if frame is None:
            continue
        levels.append(z.db(frame))
        clipped += int(np.sum(np.abs(frame.astype(np.int32)) > 32000))
        total += len(frame)
        for key, d in detectors.items():
            fired[key] += int(d.feed(frame))
    if not levels:
        return fired, -99.0, 0.0, -99.0
    return fired, round(max(levels), 1), round(clipped / max(total, 1), 4), round(float(np.percentile(levels, 20)), 1)


def main() -> None:
    cfg = z.load_config()
    quiet, z.say = z.say, lambda message: None
    detectors = {}
    for phrase in PHRASES:
        for level, threshold in LEVELS.items():
            cfg["wake"] = {**cfg["wake"], "phrase": phrase, "threshold": threshold, "boost": 1.0}
            detectors[(phrase, level)] = z.WakeDetector(cfg)
    z.say = quiet
    print("\nClose the Assistant voice window first (q + Enter), so it does not answer during the test.")
    print(f"You will say each phrase {TRIES} times, in your normal voice, from where you usually sit.")
    input("Press Enter to turn the microphone on. ")
    mic = z.Mic(cfg["audio"]["input_device"])
    mic.open()
    results = {}
    try:
        for phrase in PHRASES:
            input(f"\nNext: \"{phrase}\". Press Enter when ready. ")
            hits = {level: 0 for level in LEVELS}
            peaks, clips, floors = [], [], []
            for i in range(TRIES):
                print(f"  {i + 1}/{TRIES}  SAY NOW: {phrase}", flush=True)
                fired, peak, clip, floor = listen(mic, detectors, WINDOW_S)
                for level in LEVELS:
                    hits[level] += int(fired[(phrase, level)] > 0)
                peaks.append(peak)
                clips.append(clip)
                floors.append(floor)
                print(f"        {'heard' if fired[(phrase, 'normal')] else 'heard only when sensitive' if fired[(phrase, 'sensitive')] else 'missed'}"
                      f"  (your level {peak} dB)")
            results[phrase] = {"hits": hits, "tries": TRIES, "peak_db": float(np.median(peaks)),
                               "noise_db": float(np.median(floors)), "clipped": max(clips)}
        input("\nLast: talk normally for 40 seconds (read anything, but do not say the phrases). Press Enter. ")
        print("  talk now...", flush=True)
        fired, peak, clip, floor = listen(mic, detectors, TALK_S)
        for phrase in PHRASES:
            results[phrase]["false_wakes"] = {level: fired[(phrase, level)] for level in LEVELS}
        device = mic.stream.device
    finally:
        mic.close()
    RESULT.parent.mkdir(parents=True, exist_ok=True)
    RESULT.write_text(json.dumps({"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "device": device,
                                  "results": results}, indent=1), encoding="utf-8")
    print(f"\n{'phrase':16s} normal  sensitive  false(normal/sensitive)")
    for phrase, r in results.items():
        print(f"{phrase:16s} {r['hits']['normal']}/{TRIES}     {r['hits']['sensitive']}/{TRIES}        "
              f"{r['false_wakes']['normal']}/{r['false_wakes']['sensitive']}")
    print("\nDone. The microphone is off.")


if __name__ == "__main__":
    main()
