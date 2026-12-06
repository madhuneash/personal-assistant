import numpy as np

from voice_eval import compare, load_wav, rate, save_wav, word_errors


def test_word_errors():
    assert word_errors("Call at half past four.", "call at 4:30") == (0, 5)
    assert word_errors("add oat milk", "add old milk please") == (2, 3)


def test_rate_and_wav_round_trip(tmp_path):
    assert rate(1, 3) == 33.3 and rate(0, 0) is None
    audio = np.arange(-500, 500, dtype=np.int16)
    save_wav(tmp_path / "a.wav", audio)
    assert np.array_equal(load_wav(tmp_path / "a.wav"), audio)


def test_comparison_knows_which_direction_is_better():
    lines = compare({"x_wake_percent": 90.0, "x_false_wake_percent": 5.0, "first_sentence_seconds": 2.0},
                    {"x_wake_percent": 80.0, "x_false_wake_percent": 0.0, "first_sentence_seconds": 3.0})
    assert "better" in lines[0] and "WORSE" in lines[1] and "better" in lines[2]
