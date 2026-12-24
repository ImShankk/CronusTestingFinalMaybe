"""Pure-logic tests: no audio, no network, no Claude."""
import threading
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from chronos import clock, config, console, gate, reminders
from chronos.reminders import RecurrenceError, ReminderStore, next_after, parse_recurrence
from chronos.speech import SentenceStream, for_speech, normalize

TZ = clock.zone("America/Denver")      # any fixed zone; Mountain Time here


# ---- speech -----------------------------------------------------------------
def feed_all(chunks):
    s = SentenceStream()
    out = []
    for c in chunks:
        out += s.feed(c)
    tail = s.flush()
    return out + ([tail] if tail else [])


def test_sentences_stream_as_they_complete():
    s = SentenceStream()
    assert s.feed("Hello there") == []
    assert s.feed(". How are") == ["Hello there."]
    assert s.feed(" you? Fine") == ["How are you?"]
    assert s.flush() == "Fine"


def test_sentences_ignore_decimals_and_abbreviations():
    out = feed_all(["It costs 3.5 dollars. Ask Dr. Smith about it, e.g. on Monday. Done!"])
    assert out == ["It costs 3.5 dollars.", "Ask Dr. Smith about it, e.g. on Monday.", "Done!"]


def test_sentences_survive_token_by_token_streaming():
    text = "First one. Second one! Third? Last"
    assert feed_all(list(text)) == ["First one.", "Second one!", "Third?", "Last"]


def test_first_clause_starts_early_only_once():
    s = SentenceStream()
    assert s.feed("Pick one task,") == []                 # comma not yet followed by a space
    assert s.feed(" set a timer for twenty-five minutes,") == ["Pick one task,"]
    assert s.feed(" and put your phone away. Then") == ["set a timer for twenty-five minutes, and put your phone away."]
    assert s.flush() == "Then"


def test_short_openers_and_numbers_wait_for_the_sentence():
    assert feed_all(["Going well, thanks. What's up?"]) == ["Going well, thanks.", "What's up?"]
    assert feed_all(list("About 1,000 people came, which surprised everyone. Yes.")) == [
        "About 1,000 people came,", "which surprised everyone.", "Yes."]


def test_for_speech_strips_markup():
    raw = "## Plan\n- **Bold** step with `code`\n- see [docs](https://x.y/z) or https://a.b/c 🎉"
    said = for_speech(raw)
    for bad in ("#", "*", "`", "https", "🎉", "[", "]("):
        assert bad not in said
    assert "Bold step with code" in said and "docs" in said


def test_normalize():
    assert normalize("Yes, go ahead!") == "yes go ahead"
    assert normalize("What's the time?") == "whats the time"


# ---- mouth pacing -----------------------------------------------------------
def _pieces(text, size=3):
    st = SentenceStream()
    out = [p for i in range(0, len(text), size) for p in st.feed(text[i:i + size])]
    return [x for x in map(for_speech, [*out, st.flush()]) if x]


def test_code_is_never_read_out():
    """It was dropped only if it had no full stops followed by a space."""
    assert _pieces("Run this:\n```python\nprint('hi there. ok')\nx = 1. \ny = 2\n```\nThat prints hi. Done.") == [
        "Run this:", "That prints hi.", "Done."]


def test_a_list_is_said_line_by_line():
    assert _pieces("Here's your list:\n- Milk\n- Eggs, free range\n- Bread\n\nAnything else?") == [
        "Here's your list:", "Milk", "Eggs, free range", "Bread", "Anything else?"]
    assert _pieces("1. First thing\n2. Second thing. It matters.\n") == ["First thing", "Second thing.", "It matters."]
    assert for_speech("# Today\nTwo things\n- Milk\n- Eggs") == "Today. Two things, Milk, Eggs"      # all at once


def test_no_can_end_a_sentence():
    assert _pieces("The answer is no. You should wait. No. 5 is next.") == [
        "The answer is no.", "You should wait.", "No. 5 is next."]


def test_words_on_a_screen_have_no_asterisks():
    from chronos.bus import Bus
    from chronos.speech import plain
    assert plain("**Two** *big* things, `ok`:\n- one\n- 2*3*4") == "Two big things, ok:\n• one\n• 2*3*4"
    assert plain("**Half of it.") == "Half of it."                      # its other half is in the next sentence
    assert plain("[The site](https://x.org)") == "The site (https://x.org)"
    assert plain("```py\ndef f(**kw): pass\n```") == "def f(**kw): pass"    # code stays code
    assert plain("ls **/*.txt and __init__.py") == "ls **/*.txt and __init__.py"
    bus = Bus()
    seq = bus.caption("chronos", "**Done.**")
    bus.caption("you", "what does ** do")
    bus.card("List", "- **Milk**", rich=True)
    bus.card("A command", "del **/*.tmp `x` # all")              # what you're asked about is shown to the letter
    assert bus.snapshot()["cards"][-1]["text"] == "del **/*.tmp `x` # all" and "rich" not in bus.snapshot()["cards"][-1]
    assert bus.snapshot()["cards"][0]["rich"] == "- **Milk**"
    assert [c["text"] for c in bus.snapshot()["captions"]] == ["Done.", "what does ** do"]
    bus.update_caption(seq, "**Done.** *Really.*")
    assert bus.snapshot()["captions"][0]["text"] == "Done. Really." and bus.snapshot()["cards"][0]["text"] == "• Milk"


def test_clauses_split_long_sentences_only():
    from chronos.mouth import clauses
    short = clauses("Doing well, thanks. What's next?")
    assert [p for p, _ in short] == ["Doing well, thanks.", "What's next?"]
    long = clauses("I can work with files and run commands on this machine, search and read the web, "
                   "and set reminders that I'll say out loud.")
    assert len(long) >= 2 and all(len(p) >= 28 for p, _ in long)
    assert " ".join(p for p, _ in long).startswith("I can work with files")
    assert long[-1][1] > long[0][1]           # a full stop pauses longer than a comma


def test_gpu_keeps_sentences_whole_and_pauses_are_short():
    from chronos.mouth import _PAUSE, clauses
    long = ("I can work with files and run commands on this machine, search and read the web, "
            "and set reminders that I'll say out loud.")
    assert clauses(long, split_long=False) == [(long, _PAUSE["."])]
    assert len(clauses(long, split_long=True)) >= 2           # CPU still streams clause by clause
    assert _PAUSE["."] <= 0.2 and _PAUSE[","] <= 0.08          # conversation, not dictation


def test_output_prefers_wasapi_then_falls_back():
    from chronos.mouth import _output_paths

    class FakeSD:
        @staticmethod
        def query_hostapis():
            return [{"name": "MME", "default_output_device": 3},
                    {"name": "Windows WASAPI", "default_output_device": 7}]

        class WasapiSettings:
            def __init__(self, auto_convert=False):
                self.auto_convert = auto_convert

    paths = _output_paths(FakeSD)
    assert [p[0] for p in paths] == ["WASAPI", "default (MME)"]
    assert paths[0][1]["device"] == 7 and paths[0][1]["extra_settings"].auto_convert
    FakeSD.query_hostapis = staticmethod(lambda: [{"name": "MME", "default_output_device": 3}])
    assert [p[0] for p in _output_paths(FakeSD)] == ["default (MME)"]


def test_brisker_default_speed_and_short_mic_tail():
    from chronos.config import DEFAULTS
    from chronos.ears import FRAME, RATE, TAIL_FRAMES
    assert 1.1 <= DEFAULTS["speed"] <= 1.25
    assert TAIL_FRAMES * FRAME / RATE <= 0.1


def test_trim_silence_keeps_the_sound():
    import numpy as np
    from chronos.mouth import RATE, trim_silence
    sound = np.sin(np.arange(RATE // 2) * 0.1).astype(np.float32) * 0.3
    padded = np.concatenate([np.zeros(RATE // 4, np.float32), sound, np.zeros(RATE // 2, np.float32)])
    out = trim_silence(padded)
    assert sound.size <= out.size <= sound.size + int(0.06 * RATE)
    assert trim_silence(np.zeros(1000, np.float32)).size == 0


def test_spectrum_is_bounded_and_quiet_for_silence():
    import numpy as np
    from chronos.bus import N_BANDS, spectrum
    tone = (np.sin(2 * np.pi * 220 * np.arange(960) / 24000) * 0.3).astype(np.float32)
    s = spectrum(tone)
    assert s.shape == (N_BANDS,) and 0 <= s.min() and s.max() <= 1 and s.max() > 0.5
    assert spectrum(np.zeros(960, np.float32)).max() == 0


def test_what_is_playing_is_only_drawn_when_a_page_asks(monkeypatch):
    import numpy as np
    from chronos import bus as bus_mod
    drawn = []
    monkeypatch.setattr(bus_mod, "spectrum", lambda b: drawn.append(1) or np.ones(32))
    bus, block = bus_mod.Bus(), np.full(960, .1, np.float32)
    bus.feed_audio(block)
    bus.feed_mic(np.full(512, .05, np.float32))
    assert not drawn                                         # the thread that plays it doesn't
    s = bus.snapshot()
    assert s["state"] == "speaking" and s["bands"] == [1.0] * 32 and abs(s["level"] - .4) < .01 and abs(s["mic"] - .4) < .01
    bus.snapshot()
    assert len(drawn) == 1                                   # two pages, one drawing


def test_wrapped_token_paste_is_cleaned(monkeypatch):
    import os
    from chronos.quiet import clean_token_env
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "fake-token-abc\r\n  def_GHI-123 ")
    assert clean_token_env() is True
    assert os.environ["CLAUDE_CODE_OAUTH_TOKEN"] == "fake-token-abcdef_GHI-123"
    assert clean_token_env() is False                      # already clean: untouched
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", '"fake-token-xyz"')
    assert clean_token_env() and os.environ["CLAUDE_CODE_OAUTH_TOKEN"] == "fake-token-xyz"
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN")
    assert clean_token_env() is False                      # no variable: nothing to do


def test_offline_only_when_every_model_is_cached(tmp_path, monkeypatch):
    from chronos.quiet import models_cached
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    cfg = {"voice": "bm_george", "stt_model": "small.en"}
    k = tmp_path / "models--hexgrad--Kokoro-82M" / "snapshots" / "abc"
    w = tmp_path / "models--Systran--faster-whisper-small.en" / "snapshots" / "def"
    (k / "voices").mkdir(parents=True)
    w.mkdir(parents=True)
    for f in (k / "config.json", k / "kokoro-v1_0.pth", k / "voices" / "bm_george.pt"):
        f.write_text("x")
    assert not models_cached(cfg)                      # whisper missing
    (w / "model.bin").write_text("x")
    assert models_cached(cfg)
    assert not models_cached(dict(cfg, voice="am_onyx"))   # a new voice must download


# ---- gate -------------------------------------------------------------------
@pytest.mark.parametrize("text", ["yes", "Yes.", "go ahead", "Yeah!", "do it", "okay"])
def test_yes_is_yes(text):
    assert gate.is_yes(text)


@pytest.mark.parametrize("text", ["yesterday", "yes or no", "yes but don't overwrite it",
                                  "no", "not yet", "maybe", "", "go ahead and delete everything"])
def test_anything_else_is_no(text):
    assert not gate.is_yes(text)


def test_memory_writes_are_silent_only_inside_the_vault(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    inside = {"file_path": str(vault / "note.md")}
    escape = {"file_path": str(vault / ".." / "CLAUDE.md")}
    outside = {"file_path": str(tmp_path / "code.py")}
    assert gate.silent_allow("Write", inside, str(vault))
    assert gate.silent_allow("Edit", inside, str(vault))
    assert not gate.silent_allow("Write", escape, str(vault))
    assert not gate.silent_allow("Write", outside, str(vault))
    assert not gate.silent_allow("Bash", {"command": "echo hi > note.md"}, str(vault))


def test_describe_speaks_names_not_paths():
    what, detail = gate.describe("Bash", {"command": "Remove-Item x", "description": "Delete the temp file"})
    assert what == "run a command to delete the temp file" and detail == "Remove-Item x"
    what, _ = gate.describe("Write", {"file_path": "C:/Users/me/project/app.py"})
    assert what == "create app.py"
    what, _ = gate.describe("WebFetch", {"url": "https://example.com/a?b=c"})
    assert what == "open a page on example.com"


# ---- console ----------------------------------------------------------------
def test_console_needs_exact_phrases():
    assert console.match("Stop.") == "stop"
    assert console.match("What time is it?") == "time"
    assert console.match("think harder") == "deep"
    assert console.match("Stop the music in the kitchen") is None
    assert console.match("what time is it in Tokyo") is None


def test_wake_word_must_open_the_sentence():
    w = console.wake_split
    assert w("Hey Chronos, what time is it?") == (True, "what time is it?")
    assert w("ok cronus remind me at 5") == (True, "remind me at 5")
    assert w("Kronos.") == (True, "")
    assert w("I read about Chronos today") == (False, "")
    assert w("chronosphere is cool") == (False, "")
    assert console.match("wake word mode") == "wake"


def test_stale_sessions_are_not_resumed(tmp_path, monkeypatch):
    import os
    import time
    from chronos import brain
    f = tmp_path / "session.txt"
    f.write_text("abc-123")
    monkeypatch.setattr(brain, "SESSION_FILE", f)
    assert brain.saved_session(12) == "abc-123"
    old = time.time() - 13 * 3600
    os.utime(f, (old, old))
    assert brain.saved_session(12) is None
    assert brain.saved_session(0) == "abc-123"          # 0 = no age limit


def test_a_dead_session_is_forgotten_after_one_failed_resume(tmp_path, monkeypatch):
    import asyncio
    from chronos import brain
    f = tmp_path / "session.txt"
    f.write_text("dead-session")
    monkeypatch.setattr(brain, "SESSION_FILE", f)

    class FakeClient:
        def __init__(self, options):
            self.options = options

        async def connect(self):
            if self.options.resume:
                raise RuntimeError("No conversation found with session ID: dead-session")

        async def disconnect(self):
            pass

    monkeypatch.setattr(brain, "ClaudeSDKClient", FakeClient)
    b = brain.Brain({"model": "m", "vault_dir": str(tmp_path)})
    assert asyncio.run(b.start("dead-session")) is False      # fell back to a fresh session
    assert not f.exists()                                     # and won't retry it next launch


def test_quit_phrases():
    q = ("goodbye chronos", "hang up")
    assert console.is_quit("Goodbye, Chronos!", q)
    assert not console.is_quit("don't hang up yet", q)


# ---- clock ------------------------------------------------------------------
def test_parse_when_relative_and_iso():
    ref = datetime(2026, 10, 23, 16, 0, tzinfo=TZ)
    assert clock.parse_when("in 20 minutes", ref) == ref + timedelta(minutes=20)
    assert clock.parse_when("+1h30m", ref) == ref + timedelta(hours=1, minutes=30)
    assert clock.parse_when("2 hours and 15 minutes", ref) == ref + timedelta(hours=2, minutes=15)
    iso = clock.parse_when("2026-10-24T09:00", ref)
    assert (iso.hour, iso.day, iso.utcoffset()) == (9, 24, ref.utcoffset())
    with pytest.raises(ValueError):
        clock.parse_when("sometime soon", ref)


def test_in_five_hours_is_five_hours_when_the_clocks_change():
    denver = ZoneInfo("America/Denver")
    night = datetime(2026, 10, 31, 23, 0, tzinfo=denver)             # they go back at 2 AM
    later = clock.parse_when("in 5 hours", night)
    assert (later.astimezone(timezone.utc) - night.astimezone(timezone.utc)) == timedelta(hours=5)
    assert (later.day, later.hour) == (1, 3)
    assert clock.parse_when("in 1 day", night).hour == 23             # the same time tomorrow
    assert clock.parse_when("1 day and 2 hours", night).day == 2


def test_spoken_when():
    ref = datetime(2026, 10, 23, 16, 0, tzinfo=TZ)
    assert clock.spoken_when(ref.replace(hour=17, minute=30), ref) == "today at 5:30 PM"
    assert clock.spoken_when(ref + timedelta(days=1, hours=-7), ref) == "tomorrow at 9 AM"
    assert clock.spoken_when(ref + timedelta(days=3), ref).startswith("Monday")


# ---- reminders --------------------------------------------------------------
def test_recurrence_parsing():
    assert parse_recurrence("weekly:fri,mon") == "weekly:monday,friday"
    assert parse_recurrence("every:30m") == "every:30m"
    assert parse_recurrence("") is None
    for bad in ("weekly", "every:1m", "fortnightly", "weekly:funday"):
        with pytest.raises(RecurrenceError):
            parse_recurrence(bad)


def test_next_after_keeps_clock_time():
    fri9 = datetime(2026, 10, 23, 9, 0, tzinfo=TZ)              # a Friday
    nxt = next_after("weekly:monday,friday", fri9, fri9)
    assert (nxt.strftime("%A"), nxt.hour) == ("Monday", 9)
    nxt = next_after("weekdays", fri9, fri9)
    assert nxt.strftime("%A") == "Monday"
    assert next_after("every:30m", fri9, fri9 + timedelta(minutes=95)) == fri9 + timedelta(minutes=120)


DENVER = ZoneInfo("America/Denver")


def _at(*when) -> datetime:
    return datetime(*when, tzinfo=DENVER)


def test_a_daily_reminder_keeps_its_time_when_the_clocks_change(tmp_path):
    """It's stored with the offset of the day it was worked out."""
    for rec, start, days in (("daily", (2027, 3, 12, 8), 5), ("daily", (2027, 11, 5, 8), 5),
                             ("weekdays", (2027, 3, 12, 8), 5), ("every:2d", (2027, 3, 12, 8), 6),
                             ("weekly:friday", (2027, 3, 12, 8), 15), ("daily", (2027, 3, 13, 2, 30), 4)):
        store = ReminderStore(tmp_path / f"{rec.replace(':', '')}{start[1]}{len(start)}.json")
        store.add("vitamins", _at(*start), rec, now=_at(*start) - timedelta(hours=1))
        rang, now = [], _at(*start).astimezone(timezone.utc)
        for _ in range(days * 48):
            rang += [now.astimezone(DENVER) for _ in store.pop_due(now.astimezone(DENVER))]
            now += timedelta(minutes=30)
        assert len(rang) >= 3 or rec == "weekly:friday" and len(rang) == 3, rec
        # 2:30 doesn't exist on the night they go forward: then it's an hour later, that day only
        odd = [r for r in rang if (r.hour, r.minute) != (start[3], start[4] if len(start) > 4 else 0)]
        assert len(odd) == (1 if start[3] == 2 else 0), (rec, rang)


def test_one_that_had_already_slipped_an_hour_comes_right(tmp_path):
    """Set in summer, and carried into winter by an earlier version."""
    due = datetime.fromisoformat("2026-12-24T08:00:00-06:00")
    assert next_after("daily", due, _at(2026, 12, 24, 7, 0, 5)) == _at(2026, 12, 25, 8)
    # but a real move to another time zone keeps the moment, not the numbers
    assert next_after("daily", datetime.fromisoformat("2026-12-24T08:00:00+00:00"), _at(2026, 12, 24, 1, 5)) == \
        _at(2026, 12, 25, 1)


def test_every_month_every_year_and_every_other_week():
    jan31 = _at(2027, 1, 31, 9)
    rec, at, seen = reminders.pinned("monthly", jan31), jan31, []
    for _ in range(4):
        at = next_after(rec, at, at)
        seen.append((at.month, at.day, at.hour))
    assert rec == "monthly:31" and seen == [(2, 28, 9), (3, 31, 9), (4, 30, 9), (5, 31, 9)]      # not stuck on the 28th
    leap = _at(2028, 2, 29, 9)
    assert reminders.pinned("yearly", leap) == "yearly:02-29"
    assert next_after("yearly:02-29", leap, leap) == _at(2029, 2, 28, 9)
    assert next_after("every:2w", _at(2027, 1, 7, 9), _at(2027, 1, 20, 9)) == _at(2027, 1, 21, 9)
    assert next_after("daily", _at(2025, 1, 1, 8), _at(2027, 1, 7, 9)) == _at(2027, 1, 8, 8)          # off for years
    assert parse_recurrence("monthly:last") == "monthly:31" and parse_recurrence("every:1d") == "daily"
    for bad in ("monthly:0", "monthly:32", "yearly:02-30", "yearly:13-01", "every:0d", "every:99999h", "every:2000d"):
        with pytest.raises(RecurrenceError):
            parse_recurrence(bad)
    words = {"monthly:1": "on the 1st of every month", "monthly:31": "on the last day of every month",
             "monthly:12": "on the 12th of every month", "yearly:03-14": "every year on March 14", "every:2w": "every 2 weeks",
             "every:3d": "every 3 days", "every:1h": "every hour", "every:1w": "every week",
             "weekends": "every Saturday and Sunday"}
    assert {k: reminders.describe_repeat(k) for k in words} == words


def test_a_repeating_reminder_starts_on_a_day_that_counts(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    sat = _at(2027, 1, 9, 10)
    assert store.add("post", sat + timedelta(hours=1), "weekdays", now=sat)[0].due_dt == _at(2027, 1, 11, 11)
    # "every day at 8", said at 10: tomorrow, not straight away
    assert store.add("pills", _at(2027, 1, 9, 8), "daily", now=sat)[0].due_dt == _at(2027, 1, 10, 8)
    assert store.add("rent", _at(2027, 1, 9, 8), "monthly:1", now=sat)[0].due_dt == _at(2027, 2, 1, 8)
    assert store.pop_due(sat) == []


def test_changing_a_reminder(tmp_path):
    store, now = ReminderStore(tmp_path / "r.json"), _at(2027, 1, 9, 10)
    a, _ = store.add("dentist", _at(2027, 1, 10, 9), now=now, origin="phone", device=2)
    got = store.change(a.id, now=now, due=_at(2027, 1, 12, 15), text="call the  dentist")
    assert (got.id, got.text, got.due_dt, got.origin, got.device) == (a.id, "call the dentist", _at(2027, 1, 12, 15), "phone", 2)
    with pytest.raises(ValueError):
        store.change(a.id, now=now, due=_at(2027, 1, 1, 9))
    with pytest.raises(ValueError):
        store.change(a.id, now=now, skip=True)
    assert store.change(99, now=now, text="x") is None and [r.text for r in store.all()] == ["call the dentist"]
    b, _ = store.add("bins", _at(2027, 1, 11, 19), "weekly:monday", now=now)
    assert store.change(b.id, now=now, skip=True).due_dt == _at(2027, 1, 18, 19)
    assert store.change(b.id, now=now, repeat="every:2w").due_dt == _at(2027, 1, 18, 19)
    assert store.change(b.id, now=now, repeat="once").repeat is None
    c, _ = store.add("rent", _at(2027, 1, 15, 9), "monthly", now=now)
    assert store.change(c.id, now=now, due=_at(2027, 1, 20, 9)).repeat == "monthly:20"


def test_settings_changed_at_the_same_moment_both_stick(tmp_path):
    path = tmp_path / "chronos.json"
    threads = [threading.Thread(target=config.save_key, args=(f"k{i}", i, path)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert {f"k{i}": i for i in range(20)}.items() <= config.load(path).items()


def test_store_add_dedupe_cancel(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    now = datetime(2026, 10, 23, 16, 0, tzinfo=TZ)
    a, created = store.add("Stretch", now + timedelta(minutes=10), now=now)
    assert created
    b, created = store.add("stretch", now + timedelta(minutes=10, seconds=20), now=now)
    assert not created and b.id == a.id
    with pytest.raises(ValueError):
        store.add("too late", now - timedelta(minutes=5), now=now)
    assert store.cancel(a.id).text == "Stretch"
    assert store.cancel(a.id) is None
    assert store.all() == []


def test_pop_due_fires_once_and_rolls_repeats(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    now = datetime(2026, 10, 23, 16, 0, tzinfo=TZ)
    store.add("once", now + timedelta(minutes=1), now=now)
    store.add("water", now + timedelta(minutes=1), "every:30m", now=now)
    later = now + timedelta(hours=2)                      # missed several repeats
    fired = store.pop_due(later)
    assert sorted(r.text for r, _ in fired) == ["once", "water"]
    left = store.all()
    assert [r.text for r in left] == ["water"] and left[0].due_dt > later
    assert store.pop_due(later) == []


def test_store_is_safe_across_threads(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    now = datetime(2026, 10, 23, 16, 0, tzinfo=TZ)

    def add(i):
        store.add(f"task {i}", now + timedelta(hours=1, minutes=i), now=now)

    threads = [threading.Thread(target=add, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    items = store.all()
    assert len(items) == 12 and len({r.id for r in items}) == 12


def test_with_no_zone_set_the_pcs_own_clock_changes_are_followed(monkeypatch):
    """A blank time zone means this PC's, on the day in question: not today's offset all year."""
    import time as time_
    from datetime import datetime, timezone

    from chronos import clock
    tz = clock.zone("")
    for month in (1, 7, 12):
        moment = datetime(2026, month, 15, 23, 30, tzinfo=timezone.utc)
        local = moment.astimezone(tz)
        assert local.replace(tzinfo=None) == moment.astimezone().replace(tzinfo=None) and local == moment
    if hasattr(time_, "tzset"):
        try:
            with monkeypatch.context() as m:
                m.setenv("TZ", "America/Denver")
                time_.tzset()
                hours = [datetime(2026, m, 15, 17, tzinfo=tz).utcoffset().total_seconds() / 3600 for m in (1, 7)]
                shift = datetime(2026, 3, 10, 23, tzinfo=timezone.utc).astimezone(tz)
                assert hours == [-7, -6] and shift.hour == 17 and shift.tzname() == "MDT"
        finally:
            time_.tzset()
