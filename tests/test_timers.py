"""Timers, quiet time and the start of the day, through the engine."""
import asyncio
import json
import time
from datetime import datetime, timedelta

import numpy as np
import pytest
from test_routines import _app, _routine

from chronos import app as app_mod
from chronos import calendars, history, presence, today, tools
from chronos.reminders import FOCUS, FOLLOW_UP, TIMER, ReminderStore


def said(app):
    return [c["text"] for c in app.bus.snapshot()["captions"] if c["who"] == "chronos"]


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(presence, "idle_seconds", lambda: 1.0)
    a = _app(tmp_path, monkeypatch)
    a.clock = a.now()
    a.now = lambda: a.clock
    a.heard = []
    monkeypatch.setattr(a.mouth, "ring", lambda to=None: a.heard.append(("bell", to or a.mouth.target)))
    monkeypatch.setattr(a, "speak", lambda text, caption=True, to=None, exact=False: (
        a.heard.append((text, to or a.mouth.target)), caption and a.bus.caption("chronos", text)))
    monkeypatch.setattr(a, "_quiet", lambda: True)
    yield a
    a.mouth.shutdown()


def go(a, *steps):
    async def run():
        a.loop = asyncio.get_running_loop()
        for s in steps:
            out = s()
            if asyncio.iscoroutine(out):
                await out
    asyncio.run(run())


def tick(a, seconds=0.0):
    async def step():
        a.clock += timedelta(seconds=seconds)
        await a._reminder_tick(False)
    return step


def ask(a, text, via="pc"):
    return lambda: a.handle_text(text, via=via)


def test_a_timer_from_asking_to_ringing_without_claude(app):
    go(app, ask(app, "Set a pasta timer for nine minutes."), tick(app, 1))
    [r] = app.store.all()
    assert (r.kind, r.text, r.length) == (TIMER, "pasta timer", 540) and app._nap == 2.0
    assert app.heard == [("Pasta timer: 9 minutes, starting now.", "pc")] and app.brain.asked == []      # Claude wasn't asked
    assert "Pasta timer" in app._meanwhile()                                                             # but knows about it
    go(app, ask(app, "how long is left?"), tick(app, 537.5))
    assert app.heard[-1][0] == "8 minutes and 59 seconds left."
    assert 1 < app._nap <= 1.5                                                                           # to the second
    go(app, tick(app, app._nap))
    assert app.heard[-2:] == [("bell", "pc"), ("Your pasta timer is done.", "pc")] and app.store.all() == []
    assert [r["kind"] for r in app.bus.snapshot()["rang"]] == ["timer"]
    assert [t["source"] for t in history.recent(9)] == ["timer", "timer", "timer"]


def ring(app):
    app.store.add("pasta timer", app.clock + timedelta(seconds=60), now=app.clock, kind=TIMER, length=60)
    go(app, tick(app, 60))
    assert app.heard[-1] == ("Your pasta timer is done.", "pc")
    app.heard.clear()


def test_it_rings_again_until_you_answer_and_not_for_ever(app):
    ring(app)
    for n, expected in ((10, 0), (app_mod.RING_AGAIN_S, 2), (5, 2), (app_mod.RING_AGAIN_S, 4), (app_mod.RING_AGAIN_S * 3, 4)):
        app.rang[0]["rung"] -= n
        go(app, tick(app))
        assert len(app.heard) == expected
    assert len(said(app)) == 1                      # on the screen once


def test_anything_you_do_is_an_answer(app):
    ring(app)
    app._active()
    app.rang[0]["rung"] -= 100
    go(app, tick(app))
    assert app.heard == []
    ring(app)
    go(app, ask(app, "stop"))
    assert app.rang == [] and app.bus.snapshot()["rang"] == []


def test_more_time_before_and_after(app):
    go(app, ask(app, "set a timer for ten minutes"), tick(app, 60), ask(app, "add five minutes"))
    assert app.heard[-1][0] == "Added. 14 minutes left on the 10 minute timer." and app.store.all()[0].length == 900
    go(app, tick(app, 14 * 60), ask(app, "two more minutes, please"))
    assert app.brain.asked                                                       # not quite the words: Claude's job
    go(app, ask(app, "give me two more minutes"))
    assert app.heard[-1][0] == "2 minutes more on the 10 minute timer."
    [r] = app.store.all()
    assert r.kind == TIMER and r.length == 120 and app.rang == []


def test_which_one(app):
    go(app, ask(app, "set a tea timer for 4 minutes"), ask(app, "set a pasta timer for 9 minutes"), ask(app, "how long is left?"))
    assert app.heard[-1][0] == "The tea timer has 4 minutes left. The pasta timer has 9 minutes left."
    go(app, ask(app, "cancel the timer"))
    assert app.brain.asked and len(app.store.all()) == 2                         # two it could be: Claude asks
    go(app, ask(app, "cancel the tea timer"))
    assert app.heard[-1][0] == "Cancelled the tea timer." and [r.text for r in app.store.all()] == ["pasta timer"]
    go(app, ask(app, "set a timer for a minute"), ask(app, "cancel all timers"))
    assert app.heard[-1][0] == "Cancelled both timers." and app.store.all() == []


def test_one_that_ended_while_chronos_was_off(app):
    app.store.add("pasta timer", app.clock + timedelta(seconds=60), now=app.clock, kind=TIMER, length=60)

    async def later():
        app.clock += timedelta(hours=1)
        await app._reminder_tick(True)
    go(app, later)
    assert app.heard[0][0] == "While you were away," and app.heard[1][0].startswith("Your pasta timer finished at ") and len(app.heard) == 2
    app.rang[0]["rung"] -= 100
    go(app, tick(app))
    assert len(app.heard) == 2                      # no bell for something long over


def test_a_timer_set_on_the_phone_rings_there(app, monkeypatch):
    monkeypatch.setattr(app, "_on_phone", lambda: True)
    app.phone_device = 4
    go(app, ask(app, "timer for 5 minutes", via="phone"))
    [r] = app.store.all()
    assert (r.origin, r.device) == ("phone", 4)
    app.heard.clear()
    go(app, tick(app, 300))
    assert app.heard == [("bell", "phone"), ("Your 5 minute timer is done.", "phone")] and app.rang[0]["rings"] == "phone"


def test_what_waits_during_quiet_time(app, monkeypatch):
    a = app
    r = _routine(a, name="Muse", template="muse")
    a.routines.hold(r, "Here's an idea.", None)
    a.store.add("did you call the landlord?", a.clock + timedelta(minutes=5), now=a.clock, kind=FOLLOW_UP)
    a.store.add("take the bins out", a.clock + timedelta(minutes=5), now=a.clock)
    monkeypatch.setattr(a, "_settled", lambda: True)
    asked = []
    monkeypatch.setattr(a.heads, "ready", lambda now, **k: (asked.append(k["quiet"]), ([], ""))[1])
    a._heads_at = a.up_since = -1e9
    go(a, ask(a, "Don't disturb me for 45 minutes"), tick(a, 1), a._hand_over)
    assert a.heard[0][0].startswith("Okay, quiet until ") and len(a.heard) == 1 and a.routines.notices()
    assert asked == [a.quiet_till] != [None]
    assert FOCUS in [x["kind"] for x in a.upcoming(a.clock)]
    go(a, tick(a, 300), a._hand_over)
    assert [h[0] for h in a.heard[1:]] == ["Reminder: take the bins out."] and a.routines.notices()          # a reminder still rings
    go(a, tick(a, 40 * 60), a._hand_over)
    assert [h[0] for h in a.heard[2:]] == ["That's your 45 minutes of quiet time.", "Following up: did you call the landlord?",
                                           "Here's an idea."]


def test_ending_quiet_time_early_and_only_one_at_a_time(app):
    go(app, ask(app, "focus for an hour"), ask(app, "focus for two hours"))
    assert [r.length for r in app.store.all()] == [7200] and app._hushed()
    go(app, ask(app, "I'm done focusing"))
    assert app.store.all() == [] and not app._hushed() and app.heard[-1][0] == "Okay, quiet time's over."
    go(app, ask(app, "stop focus mode"))
    assert app.brain.asked                          # it wasn't on: Claude can say so


# ---- the tools -----------------------------------------------------------------------------------

def call(t, **args):
    out = asyncio.run(t.handler(args))
    return out["content"][0]["text"], bool(out.get("is_error"))


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "STORE", ReminderStore(tmp_path / "r.json"))
    return tools.STORE


def test_the_timer_tool(store):
    text, bad = call(tools.set_reminder, text="pasta", when="in 9 minutes", timer=True)
    assert not bad and text.startswith("Set: timer #1 'pasta timer' for 9 minutes, until ")
    assert "'pasta timer' 9 minutes left, ends today at" in call(tools.list_reminders)[0].replace("8 minutes and 59 seconds", "9 minutes") \
        or "tomorrow" in call(tools.list_reminders)[0]                  # run just before midnight
    text, bad = call(tools.change_reminder, id=1, later="5 minutes")
    assert not bad and "'pasta timer'" in text and store.all()[0].length == 840
    call(tools.change_reminder, id=1, later="-2 minutes")
    assert store.all()[0].length == 720
    assert call(tools.change_reminder, id=1, later="a bit")[1]
    for wrong in (dict(when="3 days"), dict(when="10 minutes", repeat="daily"), dict(when="whenever")):
        text, bad = call(tools.set_reminder, text="x", timer=True, **wrong)
        assert bad, text
    assert len(store.all()) == 1


def test_the_quiet_time_tool(store):
    text, bad = call(tools.quiet_time, length="45 minutes")
    assert not bad and text.startswith("Quiet until ") and store.all()[0].kind == FOCUS
    assert "quiet time until" in call(tools.list_reminders)[0]
    assert not call(tools.quiet_time)[1] and store.all()[0].length == 3600 and len(store.all()) == 1
    assert call(tools.quiet_time, length="a while")[1] and call(tools.quiet_time, length="3 days")[1]
    assert call(tools.quiet_time, on=False) == ("Quiet time is over.", False) and store.all() == []
    assert call(tools.quiet_time, on=False)[0] == "It wasn't on."


def test_the_list_tools(store):
    assert call(tools.read_lists)[0] == "There are no lists yet."
    text, bad = call(tools.change_list, list="shopping list", add=["two pints of milk", "eggs"])
    assert not bad and "Made a new list, \u201cShopping\u201d." in text and text.endswith("Shopping now has 2 open.")
    assert "- [ ] eggs" in call(tools.read_lists, list="the shopping")[0]
    assert call(tools.change_list, list="shopping", tick="milk")[0].startswith("Ticked \u201ctwo pints of milk\u201d.")
    text, bad = call(tools.change_list, list="shopping", tick=["bread"])
    assert bad and "isn't on that list" in text and "Nothing was changed" in text
    call(tools.change_list, list="shopping", delete=True)
    assert "can be put back: Shopping" in call(tools.read_lists)[0]
    assert not call(tools.change_list, list="shopping", put_back=True)[1]


def test_work_beside_the_conversation_only_adds(store):
    call(tools.change_list, list="gifts", add=["scarf"])
    beside = tools._bound(tools.change_list, tools.Call())
    assert not call(beside, list="gifts", add=["book"])[1]
    for more in (dict(delete=True), dict(remove=["scarf"]), dict(tick=["scarf"]), dict(rename="x"), dict(clear_ticked=True)):
        assert call(beside, list="gifts", **more)[1]
    assert [t["text"] for t in tools.LISTS.named("gifts")["things"]] == ["scarf", "book"]


# ---- the bell --------------------------------------------------------------------------------------

def test_the_bell_takes_its_turn_and_needs_no_voice(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    try:
        played = []
        put = a.mouth.pc._audio_q.put
        monkeypatch.setattr(a.mouth.pc._audio_q, "put", lambda x, *k, **kw: (played.append(x), put(x, *k, **kw)))
        a.mouth.engine = None
        a.mouth.ring()
        assert a.mouth.speaking
        assert a.mouth.wait_done(10)
        assert sum(x[1].size for x in played if x[1] is not None) > 24000 and played[-1][1] is None
        a.mouth.phone.wanted = True
        a.mouth.ring("phone")
        assert a.mouth.phone.wait_done(10) and a.mouth.phone.clips[-1]["ms"] > 1000
    finally:
        a.mouth.shutdown()


# ---- the start of the day --------------------------------------------------------------------------

MORNING = datetime.fromisoformat("2026-10-27T08:10:00-06:00")


def event(title, start, hours=1.0, day=False):
    at = datetime.fromisoformat(start)
    return ("Work", calendars.Event(uid=title, slot=start, title=title, start=at, end=at + timedelta(hours=hours), all_day=day))


def test_what_is_said_in_the_morning(tmp_path):
    from chronos.lists import Lists
    store, lists = ReminderStore(tmp_path / "r.json"), Lists(tmp_path / "l.json")
    store.add("call the dentist", MORNING + timedelta(hours=3), now=MORNING)
    store.add("tomorrow's thing", MORNING + timedelta(days=1), now=MORNING)
    store.add("pasta timer", MORNING + timedelta(minutes=9), now=MORNING, kind=TIMER)
    lists.change("to do", now=MORNING, add=["post the parcel", "water the plants"])
    said, card = today.compose(MORNING, events=[
        event("Shift", "2026-10-27T12:00:00-06:00", 8), event("Shift", "2026-10-27T12:00:00-06:00", 8),      # in two calendars
        event("Stand-up", "2026-10-27T09:00:00-06:00", .5), event("Early swim", "2026-10-27T06:00:00-06:00"),    # over by now
        event("Tomorrow", "2026-10-28T09:00:00-06:00"), event("Bin day", "2026-10-27T00:00:00-06:00", 24, day=True)],
        reminders=store.all(), lists=lists.all(), hello="Good morning, Sam.")
    assert said == ("Good morning, Sam. Two things in your calendar today: Stand-up at 9 AM and Shift at 12 PM. All day: Bin day. "
                    "One reminder: call the dentist at 11:10 AM. Two things open on your to do list."), said
    assert "**9 AM** Stand-up" in card["text"] and "- [ ] water the plants" in card["text"] and "pasta" not in card["text"]
    assert card["title"] == "Tuesday, October 27"
    assert today.compose(MORNING, reminders=[r for r in store.all() if "tomorrow" in r.text]) is None


def test_once_in_the_morning_and_not_otherwise(app, monkeypatch):
    a = app
    monkeypatch.setattr(today, "FROM", 5)
    monkeypatch.setattr(a, "_settled", lambda: True)
    monkeypatch.setattr(a.heads, "ready", lambda *x, **k: ([], ""))
    a.up_since = time.monotonic() - 3600
    a.clock = MORNING.replace(hour=4)
    a.store.add("call the dentist", MORNING + timedelta(hours=3), now=a.clock)
    go(a, a._hand_over)
    assert a.heard == []                                    # still night
    a.clock = MORNING
    a.cfg["day_start"] = False
    go(a, a._hand_over)
    a.cfg["day_start"], a.full = True, True
    go(a, a._hand_over)
    assert a.heard == []                                    # switched off; a game is on
    a.full = False
    go(a, a._hand_over, a._hand_over)
    assert a.heard == [("Good morning, Sam. One reminder: call the dentist at 11:10 AM.", "pc")]
    assert a.bus.snapshot()["cards"][-1]["title"] == "Tuesday, October 27"
    assert json.loads(today.FILE.read_text())["date"] == "2026-10-27"
    a.clock = MORNING + timedelta(days=1, hours=6)          # the first time you're here that day is in the afternoon
    go(a, a._hand_over)
    a.clock = MORNING + timedelta(days=2)                   # nothing on
    go(a, a._hand_over)
    assert len(a.heard) == 1


def test_a_morning_briefing_does_it_instead(app, monkeypatch):
    monkeypatch.setattr(today, "FROM", 5)
    monkeypatch.setattr(app, "_settled", lambda: True)
    monkeypatch.setattr(app.heads, "ready", lambda *x, **k: ([], ""))
    app.clock = MORNING
    app.store.add("call the dentist", MORNING + timedelta(hours=3), now=app.clock)
    _routine(app)
    go(app, app._hand_over)
    assert app.heard == []


def test_the_bell_is_soft_and_ends_clean():
    from chronos.mouth import RATE, bell
    b = bell()
    assert b.dtype == np.float32 and 1.5 < b.size / RATE < 3 and .1 < np.abs(b).max() < .5 and abs(b[0]) < .001 and abs(b[-1]) < .001
