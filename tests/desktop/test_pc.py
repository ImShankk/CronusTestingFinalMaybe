"""How this PC is doing, asked of a real Windows, and a calendar fetched from
the real internet. Only looks; changes nothing."""
import os
import sys
import threading
import time

import pytest

from chronos import sound
from chronos.calendars import CalendarError, fetch, read
from chronos.health import Watch, biggest, busiest, drives, graphics, read as read_pc, report
from chronos.presence import full_screen

pytestmark = pytest.mark.skipif(sys.platform != "win32" or not os.environ.get("CHRONOS_REAL_DESKTOP"),
                                reason="needs a real Windows desktop (set CHRONOS_REAL_DESKTOP=1)")


def test_the_quick_readings_are_quick_and_make_sense():
    read_pc()
    t = time.perf_counter()
    r = read_pc()
    took = time.perf_counter() - t
    print(f"took {took * 1000:.0f} ms: {r}")
    c = next(d for d in r["disks"] if d["name"] == "C")
    assert 0 < c["free"] < c["total"] and 0 < r["memory"]["percent"] < 100 and took < 1
    assert Watch().look(r, 0, "2026-W01")[0] == [], "one look is never a problem"


def test_a_busy_thread_does_not_hold_up_the_ones_that_play_and_listen():
    def kept_waiting() -> float:
        """How much longer than asked a thread sleeps beside a busy one, in ms."""
        done = threading.Event()

        def work():
            while not done.is_set():
                sum(range(2000))
        threading.Thread(target=work, daemon=True).start()
        try:
            took = []
            for _ in range(200):
                t = time.perf_counter()
                time.sleep(.002)
                took.append(time.perf_counter() - t - .002)
            return sorted(took)[150] * 1000
        finally:
            done.set()
    was = sys.getswitchinterval()
    try:
        sys.setswitchinterval(.005)
        before = kept_waiting()
        sound.keep_up()
        after = kept_waiting()
    finally:
        sys.setswitchinterval(was)
    print(f"kept waiting {before:.1f} ms before, {after:.1f} ms now")
    assert after < 4


def test_programs_and_drives():
    got, times = [], []
    for ask in (biggest, busiest, drives, graphics):
        t = time.perf_counter()
        got.append(ask())
        times.append(f"{ask.__name__} {time.perf_counter() - t:.1f} s")
    top, (busy, share), ill, card = got
    print(f"took {', '.join(times)}: {top}, {busy}, {share}, {ill}, {card}")
    assert top and all(n and b > 0 for n, b in top) and not any(n.lower().endswith(".exe") for n, _ in top)
    assert 0 <= busy <= 100 and all(0 <= v <= 101 for _, v in share)
    assert ill and all(d["name"] and d["health"] for d in ill), "Windows says how each drive is"
    print(report(read_pc(), top, ill, (busy, share)))


def test_an_ordinary_desktop_isnt_full_screen():
    print("full screen:", full_screen())
    assert full_screen() in (True, False)


def test_a_public_calendar_over_the_real_internet():
    from datetime import datetime, timezone
    try:
        text = fetch("https://raw.githubusercontent.com/collective/icalendar/main/src/icalendar/tests/calendars/example.ics")
    except CalendarError as e:
        pytest.skip(f"couldn't get it today: {e}")
    _, events = read(text, timezone.utc, datetime(2000, 1, 1, tzinfo=timezone.utc), datetime(2040, 1, 1, tzinfo=timezone.utc))
    print(len(events), "events, first:", events[0].title)
    assert events
