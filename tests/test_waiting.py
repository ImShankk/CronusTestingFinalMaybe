"""Reminders that wait for something to happen: you coming back, an app opening."""
import asyncio
import time
from datetime import datetime, timedelta, timezone

import pytest
from test_flow import FakeBrain, captions, chronos, until  # noqa: F401

from chronos import computer, dictate, presence, today, tools, waiting
from chronos.reminders import ReminderStore

NOW = datetime(2026, 3, 9, 14, 0, tzinfo=timezone(timedelta(hours=-6)))
win = lambda app, title="": computer.Win(1, title or app, app, 1)


class Day:
    """A desk where the test says what time it is and who's there."""

    def __init__(self, tmp_path, monkeypatch):
        self.now, self.idle, self.front, self.asked = NOW, 0.0, None, 0
        self.path = tmp_path
        self.store = ReminderStore(tmp_path / "reminders.json")
        self.waiting = waiting.Waiting(self.store, tmp_path / "last_seen.txt")
        monkeypatch.setattr(waiting.time, "time", lambda: self.now.timestamp())

    def add(self, wait_for, text="water the plants", after=None):
        return self.store.add(text, (after or self.now) + waiting.GIVE_UP, now=self.now, wait_for=wait_for, after=after)[0]

    def go(self, seconds=2.0, idle=0.0, front=None, every=2.0):
        """This much time passes like that. What was due, in that time?"""
        out = []

        def look():
            self.asked += 1
            return front
        for _ in range(int(seconds / every)):
            self.now += timedelta(seconds=every)
            self.waiting.look(self.now, idle, look)
            out += [r.text for r, _ in self.store.pop_due(self.now)]
        return out


@pytest.fixture
def day(tmp_path, monkeypatch):
    return Day(tmp_path, monkeypatch)


def test_when_youre_back(day):
    day.add("back")
    assert not day.go(600) and not day.go(100, idle=100)           # still here; and just sitting still
    assert not day.go(60, idle=130) and day.go(2) == ["water the plants"]
    assert not day.store.all() and day.asked == 0                  # and it never looked at a window


def test_set_on_the_phone_while_away(day):
    day.add("back")
    assert not day.go(60, idle=5000) and day.go(2) == ["water the plants"]


def test_the_pc_was_asleep_or_off(day):
    day.add("back")
    assert not day.go(10)
    day.now += timedelta(hours=8)                                  # nobody was counting in between
    assert day.go(2) == ["water the plants"]
    day.add("back")
    assert not day.go(120)
    day.waiting = waiting.Waiting(day.store, day.path / "last_seen.txt")
    day.now += timedelta(seconds=40)                               # restarted into an update: you never left
    assert not day.go(120)
    day.waiting = waiting.Waiting(day.store, day.path / "last_seen.txt")
    day.now += timedelta(minutes=30)
    assert day.go(2) == ["water the plants"]


def test_an_old_note_of_when_it_last_ran_doesnt_count(day):
    (day.path / "last_seen.txt").write_text(f"{(day.now - timedelta(days=9)).timestamp()}")
    day.add("back")
    assert not day.go(60)


def test_leaving_is_remembered_across_a_restart(day):
    day.add("back")
    day.go(10, idle=500)
    day.waiting = waiting.Waiting(ReminderStore(day.path / "reminders.json"), day.path / "last_seen.txt")
    assert day.go(2) == ["water the plants"]


def test_when_i_sit_down_tomorrow(day):
    day.add("back", after=NOW + timedelta(hours=15))
    assert not day.go(600, idle=400) and not day.go(60)            # back today doesn't count
    day.now = NOW + timedelta(hours=18)
    assert not day.go(60, idle=9000) and day.go(2) == ["water the plants"]


def test_when_an_app_opens(day):
    day.add("app:Photoshop")
    ps = win("Photoshop", "poster.psd @ 100%")
    assert not day.go(10, front=ps)                                # you're in it now: the next time
    assert not day.go(10, front=win("chrome", "Mail")) and not day.go(4, front=None)
    assert day.go(2, front=ps) == ["water the plants"]
    looked = day.asked
    assert not day.go(20, front=ps) and day.asked == looked        # nothing waits: it doesn't look


@pytest.mark.parametrize("name, w, same", [
    ("YouTube", win("chrome", "Cats - YouTube - Google Chrome"), True), ("Visual Studio Code", win("Code", "app.py - Visual Studio Code"), True),
    ("Power Point", win("PowerPoint", "x"), True), ("discord", win("Discord", "#general"), True), ("Notepad++", win("notepad++", "new 1"), True),
    ("Word", win("chrome", "Passwords"), False), ("Notepad", win("chrome", "Mail"), False), ("Notepad", None, False)])
def test_which_window_that_is(name, w, same):
    assert waiting.is_it(name, w) is same


def test_it_gives_up_waiting_aloud(day):
    r = day.add("app:Blender")
    day.now += timedelta(days=30)
    ((gone, _),) = day.store.pop_due(day.now)
    assert gone.wait_for and gone.id == r.id


def test_not_knowing_whether_youre_there(day):
    day.add("back")
    assert not day.go(600, idle=None) and not day.store.all()[0].ready


def test_a_window_it_cant_look_at_doesnt_stop_the_others(day, monkeypatch):
    said = []
    monkeypatch.setattr(waiting, "log", said.append)
    day.add("app:Blender", "export it")
    day.add("back")

    def broken():
        raise OSError("no")
    for idle in (0, 500, 500, 0):
        day.now += timedelta(seconds=2)
        day.waiting.look(day.now, idle, broken)
    assert [r.text for r, _ in day.store.pop_due(day.now)] == ["water the plants"]
    assert len(day.store.all()) == 1 and not day.store.all()[0].ready and sum("in front" in x for x in said) == 1


# ---- asking for one -------------------------------------------------------------------------
@pytest.fixture
def ask(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "STORE", ReminderStore(tmp_path / "reminders.json"))
    monkeypatch.setattr(computer, "WINDOWS", True)
    monkeypatch.setitem(tools.CFG, "away_detection", True)

    def call(t, **args):
        out = asyncio.run(t.handler(args))
        return out["content"][0]["text"], bool(out.get("is_error"))
    return call


def test_asking(ask, monkeypatch):
    text, bad = ask(tools.set_reminder, text="take the washing out", wait_for="back")
    assert not bad and "#1 'take the washing out' when you're back at the computer." in text
    assert "Already had it" in ask(tools.set_reminder, text="Take the washing out", wait_for="Back")[0]
    text, bad = ask(tools.set_reminder, text="export it as PNG", wait_for="app:  Photoshop", when="in 2 hours")
    assert not bad and "when you open Photoshop, from today at" in text
    listed = ask(tools.list_reminders)[0]
    assert "#1 'take the washing out' when you're back at the computer (or" in listed and "if that hasn't happened" in listed
    assert "it waits for something" in ask(tools.change_reminder, id=1, later="5 minutes")[0]
    text, bad = ask(tools.change_reminder, id=1, when="in 3 hours")               # a time makes it an ordinary one
    assert not bad and "computer" not in text and not tools.STORE.all()[0].wait_for
    for wrong, why in (({"wait_for": "rain"}, "'back'"), ({"wait_for": "app: "}, "'back'"), ({"wait_for": "back", "timer": True}, "timer"),
                       ({"wait_for": "back", "repeat": "daily"}, "once"), ({}, "say when, or")):
        text, bad = ask(tools.set_reminder, text="x", **wrong)
        assert bad and why in text, text
    monkeypatch.setitem(tools.CFG, "away_detection", False)
    assert "switched off" in ask(tools.set_reminder, text="x", wait_for="back")[0]
    monkeypatch.setattr(tools, "load", lambda: {"screen_access": False})
    assert "switched off" in ask(tools.set_reminder, text="x", wait_for="app: Word")[0]
    monkeypatch.setattr(computer, "WINDOWS", False)
    text, bad = ask(tools.set_reminder, text="x", wait_for="back")
    assert bad and "only on Windows" in text


def test_it_isnt_one_of_todays_reminders(day):
    r = day.add("back")
    assert today.compose(day.now + timedelta(days=30, hours=-1), reminders=[r]) is None


def test_its_own_restart_isnt_you(chronos, monkeypatch):  # noqa: F811
    """An update restarts it while you're out."""
    app, idle = chronos, [900.0]
    monkeypatch.setattr(presence, "idle_seconds", lambda: idle[0])
    monkeypatch.setattr(dictate, "front", lambda: None)
    app.store.add("take the washing out", app.now() + waiting.GIVE_UP, now=app.now(), wait_for="back")
    app.store.mark({1}, set(), app.now())
    app._look_out(app.now())
    assert app.store.all()[0].wait_for and app._where() == "away"
    app._active()                                                   # you say something, without touching the keyboard
    assert app._where() == "pc"
    app._look_out(app.now())
    assert not app.store.all()[0].wait_for


# ---- all of it -------------------------------------------------------------------------------
def test_said_when_you_come_back(chronos, monkeypatch):  # noqa: F811
    app = chronos
    app.brain = FakeBrain(app._gate)
    idle = [500.0]
    monkeypatch.setattr(presence, "idle_seconds", lambda: idle[0])
    monkeypatch.setattr(dictate, "front", lambda: None)

    async def scenario():
        runner = asyncio.create_task(app.run())
        await until(lambda: any("online" in t for t in captions(app)))
        app.last_via = "phone"
        now = app.now()
        app.store.add("take the washing out", now + waiting.GIVE_UP, now=now, wait_for="back")
        app.store.add("export it", now + waiting.GIVE_UP, now=now, wait_for="app:Photoshop")
        await until(lambda: all(r.ready for r in app.store.all()), 10)
        await until(lambda: len(app.bus.snapshot()["reminders"]) == 2, 10)
        assert {r["when"] for r in app.bus.snapshot()["reminders"]} == {"when you're back at the computer", "when you open Photoshop"}
        await asyncio.sleep(2.5)
        assert not any("washing" in t for t in captions(app))
        idle[0] = 1.0
        await until(lambda: any(t == "Reminder: take the washing out." for t in captions(app)), 10)
        assert [r["text"] for r in app.rang] == ["take the washing out"] and len(app.store.all()) == 1      # and it can be put off, like any other
        app._from_thread("quit", True)
        await asyncio.wait_for(runner, 20)
    t = time.monotonic()
    asyncio.run(scenario())
    assert time.monotonic() - t < 40
