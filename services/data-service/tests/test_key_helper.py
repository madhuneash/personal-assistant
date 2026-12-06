"""Windows only. Uses throwaway keys in a temporary folder, never the real master key."""
import secrets

import pytest

from key_helper import init, matches, only_one, parse_recovery, restore


def spaced(key):
    return " ".join(key.hex()[i:i + 8] for i in range(0, 64, 8))


def test_paper_copy_is_checked_without_changing_the_file(tmp_path):
    f = tmp_path / "master.bin"
    key = init(f)
    before = f.read_bytes()
    assert matches(spaced(key), f) and matches(spaced(key).upper(), f)
    assert not matches(spaced(secrets.token_bytes(32)), f)
    assert f.read_bytes() == before


def test_restore_rebuilds_the_same_key_and_keeps_the_old_file(tmp_path):
    f = tmp_path / "master.bin"
    key = init(f)
    f.unlink()
    assert restore(spaced(key), f) is None and matches(spaced(key), f)
    old = f.read_bytes()
    kept = restore(spaced(secrets.token_bytes(32)), f)
    assert kept.read_bytes() == old and not matches(spaced(key), f)


def test_bad_input_changes_nothing(tmp_path):
    f = tmp_path / "master.bin"
    for bad in ("", "abcd", "z" * 64):
        with pytest.raises(ValueError):
            restore(bad, f)
        with pytest.raises(ValueError):
            parse_recovery(bad)
    assert not f.exists()


def test_only_one_helper():
    name = r"Local\AssistantKeyHelperTest"
    first = only_one(name)
    assert first is not None and only_one(name) is None
