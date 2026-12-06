import numpy as np

from voice_assistant import deepen


def test_deepen_lowers_pitch_and_adds_a_short_echo():
    rate = 24000
    t = np.arange(rate) / rate
    tone = (0.5 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)
    out = deepen(tone, rate, -3, 0.5)
    # 3 semitones lower plays about 19% longer, plus a quarter second for the echo to fade
    assert len(out) == int(rate / 2 ** (-3 / 12)) + rate // 4
    assert out.dtype == np.float32 and np.abs(out).max() <= 1
    spectrum = np.abs(np.fft.rfft(out[: rate]))
    peak = np.argmax(spectrum) * rate / rate  # 1 Hz bins over the first second
    assert abs(peak - 200 * 2 ** (-3 / 12)) < 3


def test_deepen_reads_int16_samples():
    pcm = (np.ones(100) * 16384).astype(np.int16)
    assert abs(deepen(pcm, 24000, 0, 0)[0] - 0.5) < 1e-6
