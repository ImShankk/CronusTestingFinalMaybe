"""A reminder that has just gone off: put off with a button or a word, or done with."""
import asyncio
import json
import urllib.error
import urllib.request
from datetime import timedelta

import pytest
from test_flow import captions, chronos, until  # noqa: F401 (chronos is a fixture)

from chronos import app as app_mod
from chronos import clock, console
from chronos.reminders import FOLLOW_UP


@pytest.mark.parametrize("said, when", [
    ("Snooze.", "10 minutes"), ("snooze it", "10 minutes"), ("Remind me again, please.", "10 minutes"),
    ("Snooze for five minutes", "5 minutes"), ("Remind me again in an hour.", "1 hours"),
    ("Snooze that for half an hour", "30 minutes"), ("again in 20 minutes", "20 minutes"),
    ("Remind me again tomorrow", "tomorrow"), ("snooze for forty-five minutes", "45 minutes"),
    ("Snooze for a couple of hours.", "2 hours"),
])
def test_words_that_put_it_off(said, when):
    assert console.again(said) == when and console.match(said) is None
    assert when == "tomorrow" or clock.parse_when(when, clock.now(clock.zone("America/Denver")))


@pytest.mark.parametrize("said", ["again", "snooze until five", "remind me to call Sam", "remind me in ten minutes to eat",
                                  "say that again", "what does snooze mean", "again in 0 minutes", ""])
def test_everything_else_is_for_claude(said):
    assert console.again(said) == ""


def rings(app, text="take the bins out", **kw):
    rem, _ = app.store.add(text, app.now() + timedelta(minutes=1), now=app.now(), **kw)
    [(rem, due)] = app.store.pop_due(app.now() + timedelta(minutes=2))
    app._has_rung(rem, due)
    return rem


def test_putting_it_off(chronos):  # noqa: F811
    app = chronos
    rem = rings(app, origin="phone", device=3)
    assert app.bus.snapshot()["rang"] == [{"id": rem.id, "text": "take the bins out", "kind": "reminder", "at": app.rang[0]["at"]}]
    at = app.put_off(rem.id, "10 minutes", "test")
    [new] = app.store.all()
    assert new.text == "take the bins out" and new.due_dt == at.replace(microsecond=0) and (new.origin, new.device) == ("phone", 3)
    assert app.bus.snapshot()["rang"] == [] and "put \u201ctake the bins out\u201d off until" in app.told[-1]
    with pytest.raises(LookupError):                    # pressed on another screen as well
        app.put_off(rem.id, "1 hour", "test")
    assert len(app.store.all()) == 1
    rem = rings(app, "stretch", repeat="daily")         # one that repeats goes on as it was
    app.put_off(rem.id, "1 hour", "test")
    assert sorted(bool(r.repeat) for r in app.store.all() if r.text == "stretch") == [False, True]
    rem = rings(app, "how was the exam?", kind=FOLLOW_UP)
    with pytest.raises(ValueError):
        app.put_off(rem.id, "whenever", "test")
    assert app.rang                                     # still there to try again
    app.put_off(rem.id, "done", "test")
    assert not app.rang and not any("exam" in r.text for r in app.store.all())
    app.mouth.shutdown()


@pytest.mark.parametrize("due, now, then", [
    ("2026-12-23T08:00", "2026-12-23T08:02", "2026-12-24T08:00"),
    ("2026-12-23T23:55", "2026-12-24T00:10", "2026-12-24T23:55"),
    ("2026-10-31T08:00", "2026-10-31T08:00", "2026-11-01T08:00"),       # the clocks go back that night
])
def test_tomorrow_is_the_same_time_by_the_clock(chronos, monkeypatch, due, now, then):  # noqa: F811
    app = chronos
    app.tz = clock.zone("America/Denver")
    due, now, then = (clock.parse_when(t, clock.now(app.tz)) for t in (due, now, then))
    monkeypatch.setattr(app, "now", lambda: now)
    rem, _ = app.store.add("tablets", due, now=due - timedelta(hours=1))
    app._has_rung(app.store.pop_due(now)[0][0], due)
    assert app.put_off(rem.id, "tomorrow", "test") == then
    app.mouth.shutdown()


def test_it_stops_being_offered(chronos, monkeypatch):  # noqa: F811
    app = chronos
    rings(app, "one")
    rings(app, "two")
    app.rang[0]["at"] -= app_mod.RANG_S + 1
    app._tidy_rang()
    assert [r["text"] for r in app.rang] == ["two"]
    app.rang[0]["at"] -= 5
    app.store.add("Two", app.now() + timedelta(hours=3), now=app.now())     # you asked for it again in words
    app._tidy_rang()
    assert app.rang == [] and app.bus.snapshot()["rang"] == []
    for i in range(9):
        rings(app, f"no {i}")
    assert len(app.rang) == 4                           # a pile of them doesn't fill the screen
    app.mouth.shutdown()


def test_what_you_had_forgotten_isnt_offered(chronos):  # noqa: F811
    app = chronos
    rings(app, "ring Priya")
    rings(app, "take the bins out")

    class Look:
        def hits(self, text):
            return "Priya" in text
    app.forgot = [type("Done", (), {"look": Look(), "here": False, "n": 1, "id": "x"})()]
    asyncio.run(app.after_forgetting())
    assert [r["text"] for r in app.bus.snapshot()["rang"]] == ["take the bins out"]
    app.mouth.shutdown()


def test_by_voice_and_by_button(chronos):  # noqa: F811
    app = chronos

    def press(path, body, token=None):
        req = urllib.request.Request(app.server.url.rstrip("/") + path, json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "X-Chronos-Token": token or app.server.token})
        try:
            return 200, json.load(urllib.request.urlopen(req, timeout=5))
        except urllib.error.HTTPError as e:
            return e.code, {}

    async def scenario():
        runner = asyncio.create_task(app.run())
        await until(lambda: any("online" in t for t in captions(app)))
        app._from_thread("typed", "snooze")             # nothing has gone off: Claude can work out what's meant
        await until(lambda: len(app.brain.asked) == 1)
        now = app.now()
        app.store.add("take the bins out", now + timedelta(seconds=1), now=now)
        await until(lambda: app.bus.snapshot()["rang"])
        outline = json.load(urllib.request.urlopen(app.server.url.rstrip("/") + "/state", timeout=5))
        assert outline["locked"] and outline["rang"] == [] and "bins" not in json.dumps(outline)
        app._from_thread("typed", "Snooze for five minutes.")
        await until(lambda: any(t.startswith("Okay, again today at") or t.startswith("Okay, again tomorrow at") for t in captions(app)))
        [r] = app.store.all()
        assert 280 < (r.due_dt - app.now()).total_seconds() <= 301 and len(app.brain.asked) == 1
        # with a button, once
        app.store.cancel(r.id)
        app.store.add("water the plants", app.now() + timedelta(seconds=1), now=app.now(), repeat="daily")
        await until(lambda: app.bus.snapshot()["rang"])
        rid = app.bus.snapshot()["rang"][0]["id"]
        go = lambda *a: asyncio.to_thread(press, *a)
        assert (await go("/api/reminders/again", {"id": rid, "when": "1 hour"}, "nope"))[0] in (401, 403)
        assert (await go("/api/reminders/again", {"id": rid, "when": "soon"}))[0] == 400
        code, said = await go("/api/reminders/again", {"id": rid, "when": "1 hour"})
        assert code == 200 and " at " in said["when"] and len(app.store.all()) == 2
        assert (await go("/api/reminders/again", {"id": rid, "when": "1 hour"}))[0] == 404
        # and the page of reminders can change them
        code, r = await go("/api/reminders/change", {"id": rid, "text": "water the ferns", "skip": True})
        assert code == 200 and r["text"] == "water the ferns" and r["repeat"] and r["due_edit"][:10] in r["due"]
        assert (await go("/api/reminders/change", {"id": 999, "text": "x"}))[0] == 404
        once = next(r.id for r in app.store.all() if not r.repeat)
        assert (await go("/api/reminders/change", {"id": once, "when": "2001-01-01T10:00"}))[0] == 400
        app._from_thread("typed", "hello")
        await until(lambda: len(app.brain.asked) == 2)
        assert "off until" in app.brain.asked[1]        # Claude knows what you did
        app._from_thread("quit", True)
        await runner
    asyncio.run(asyncio.wait_for(scenario(), 40))
