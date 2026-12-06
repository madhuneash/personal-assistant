import time

from waiting import FIRST, LATER, MAX_UPDATES, WaitUpdates


class Speaker:
    def __init__(self):
        self.said, self.talking = [], False

    def say(self, text):
        self.said.append(text)

    def busy(self):
        return self.talking


def test_quick_replies_get_no_update():
    s = Speaker()
    with WaitUpdates(s, first_s=0.5):
        time.sleep(0.2)
    assert s.said == []


def test_slow_replies_get_updates_up_to_a_limit_and_none_afterwards():
    s = Speaker()
    with WaitUpdates(s, first_s=0.2, repeat_s=0.3):
        time.sleep(1.8)
    assert s.said[0] in FIRST and all(x in LATER for x in s.said[1:]) and len(s.said) == MAX_UPDATES
    time.sleep(0.5)
    assert len(s.said) == MAX_UPDATES


def test_nothing_is_added_while_already_speaking():
    s = Speaker()
    s.talking = True
    with WaitUpdates(s, first_s=0.2):
        time.sleep(0.6)
    assert s.said == []


def test_the_reply_waits_two_beats_after_an_update_only():
    s = Speaker()
    with WaitUpdates(s, first_s=0.2, gap_s=0.5) as waiting:
        t = time.time()
        waiting.before_reply()  # nothing was said yet: no pause
        assert time.time() - t < 0.1
        time.sleep(0.4)
        t = time.time()
        waiting.before_reply()
        assert 0.1 <= time.time() - t < 0.45 and len(s.said) == 1  # only what is left of the 0.5 s since the update
        t = time.time()
        waiting.before_reply()  # only once per update
        assert time.time() - t < 0.1


def test_time_already_waited_counts_and_zero_switches_off():
    s = Speaker()
    with WaitUpdates(s, first_s=1.0, since=time.time() - 1.0):
        time.sleep(0.3)
    assert len(s.said) == 1
    with WaitUpdates(s, first_s=0):
        time.sleep(0.3)
    assert len(s.said) == 1


def test_a_reply_arriving_after_the_pause_is_not_held():
    s = Speaker()
    with WaitUpdates(s, first_s=0.2, gap_s=0.3) as waiting:
        time.sleep(0.9)
        t = time.time()
        waiting.before_reply()
        assert time.time() - t < 0.1 and len(s.said) == 1
