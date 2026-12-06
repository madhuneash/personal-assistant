from datetime import datetime, timedelta, timezone

from clock import clock_line


def test_says_date_time_and_zone():
    tz = timezone(timedelta(0), "GMT")
    line = clock_line(datetime(2026, 12, 2, 0, 5, tzinfo=tz))
    assert "Wednesday 2 December 2026, 12:05 am (GMT)" in line
    assert "10:24 pm" in clock_line(datetime(2026, 12, 2, 22, 24, tzinfo=tz))
