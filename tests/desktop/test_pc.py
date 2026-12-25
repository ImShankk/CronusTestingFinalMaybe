"""How this PC is doing, asked of a real Windows, and a calendar fetched from
the real internet. Only looks; changes nothing."""
import os
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from chronos import pages, sound, turns, weather
from chronos.calendars import CalendarError, fetch, read
from chronos.health import Watch, biggest, busiest, drives, graphics, read as read_pc, report
from chronos.presence import full_screen
from test_natural_voice import at_the_desk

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


def test_finding_a_file_by_name_and_by_whats_in_it():
    """The folders Windows names, a file that arrived today, and Windows' own index if it runs here."""
    import subprocess

    from chronos import find
    docs, down = find._known(find._KNOWN["Documents"]), find.downloads()
    print("Windows says:", docs, down)
    assert docs.is_dir() and down.is_dir() and docs in find.places()
    f = docs / "chronos heating letter.txt"
    f.write_text("About the zanzibarquux boiler.")
    os.utime(f, (time.time() - 400 * 86400,) * 2)          # an old date, as on a file copied from elsewhere
    try:
        t = time.perf_counter()
        said = find.find("heating letters", changed_after=time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400)))
        print(f"took {time.perf_counter() - t:.1f} s:\n{said}")
        assert str(f) in said and time.perf_counter() - t < 12
        for c in (["sc", "config", "WSearch", "start=", "demand"], ["net", "start", "WSearch"]):       # (off on GitHub's machines)
            print(" ".join(c), "->", subprocess.run(c, capture_output=True, text=True).stdout.strip()[:200])
        ask, there = find._query(["zanzibarquux"], {".txt"}, None, None, None), None
        for _ in range(12):
            there = find._indexed(ask, 20)
            if there is None or there:
                break
            time.sleep(4)
        print("the index says:", there)
        if there is None:
            said = find.find("zanzibarquux")
            assert "Only names were searched" in said, said
            print("::warning::Windows' search index isn't on this machine, so asking it wasn't tested")
        elif there:
            said = find.find("zanzibarquux")
            assert "The words are in these:" in said and str(f) in said, said
        else:
            print("::warning::Windows' index took the question, but hadn't got to the file within a minute")
    finally:
        f.unlink()


FETCH = pages.fetch              # (conftest takes it away from every test: this one is about the real thing)


def test_a_real_web_page_is_read(monkeypatch):
    monkeypatch.setattr(pages, "fetch", FETCH)
    page = pages.read(pages.fetch("example.com"))
    print(page)
    assert page.title == "Example Domain" and any("domain" in x for x in page.lines)
    with pytest.raises(pages.PageError):
        pages.fetch("https://localhost/")


def test_the_real_weather_is_read(monkeypatch):
    monkeypatch.setattr(pages, "fetch", FETCH)
    said = {}
    for place, units in (("Portland, Maine", ""), ("Reykjavik", ""), ("Denver", "metric")):
        for left in (2, 1, 0):
            try:
                said[place] = weather.look(place, 3, units)
                break
            except weather.Unreachable as e:           # (that it's sometimes down says nothing about this)
                print(place, e)
                if not left:
                    pytest.skip(f"the weather service can't be reached from here: {e}")
                time.sleep(10)
    print("\n\n".join(said.values()))
    assert said["Portland, Maine"].startswith("Portland, Maine, United States. Now (") and "\u00b0F" in said["Portland, Maine"]
    assert "Iceland. Now (" in said["Reykjavik"] and "km/h" in said["Reykjavik"] and said["Denver"].startswith("Denver, Colorado") and "\u00b0C" in said["Denver"]
    for x in said.values():
        assert "Today, " in x and "Tomorrow, " in x and x.count("high ") == 3 and "unknown" not in x and "By the hour: " in x


def test_a_busy_thread_does_not_hold_up_the_ones_that_play_and_listen():
    voice, (mic, played) = turns.Voice(), at_the_desk({5.0: "stop"})

    def work(done, n=0):
        while not done.is_set():
            sum(range(2000))
            n += 1
        work.did = n

    def beside(turn: float, busy: bool = True) -> tuple[float, float, int]:
        """How much longer than asked a thread sleeps, and how long 32 ms of listening takes, in ms;
        and how much the busy thread got done meanwhile."""
        sound.keep_up()
        sys.setswitchinterval(turn)
        done, took = threading.Event(), []
        if busy:
            t = threading.Thread(target=work, args=(done,), daemon=True)
            t.start()
        try:
            began = time.perf_counter()
            for _ in range(200):
                at = time.perf_counter()
                time.sleep(.002)
                took.append(time.perf_counter() - at - .002)
            voice.reset()
            listener, at = turns.Listener(voice), time.perf_counter()
            for i in range(0, 200 * 512, 512):
                listener.feed(mic[i:i + 512], played[i:i + 512])
            listening = (time.perf_counter() - at) / 200
        finally:
            done.set()
        if busy:
            t.join()
        return sorted(took)[150] * 1000, listening * 1000, busy and round(work.did / (time.perf_counter() - began))
    was = sys.getswitchinterval()
    try:
        got = {"alone": beside(.005, busy=False)}
        got |= {f"turns of {s * 1000:g} ms": beside(s) for s in (.005, .001, sound.TURN_S)}
    finally:
        sys.setswitchinterval(was)
    for how, (late, listening, did) in got.items():
        print(f"{how}: kept waiting {late:.1f} ms, 32 ms of listening takes {listening:.1f} ms, the other did {did} a second")
    late, listening, _ = got[f"turns of {sound.TURN_S * 1000:g} ms"]
    if listening > 12:                       # GitHub's machines differ, and share: once more before that's believed
        sys.setswitchinterval(was)
        try:
            listening = min(listening, beside(sound.TURN_S)[1])
        finally:
            sys.setswitchinterval(was)
    assert late < 4 and listening < 16       # it has 32 ms for them, or it falls behind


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
