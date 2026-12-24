"""Everything at once, in no sensible order: talk, taps, the phone, questions,
timers, routines, tasks and settings, on top of each other. Whatever happens,
Chronos still answers afterwards, sits still, and has nothing in its log about
something having gone wrong.

The order comes from a number, so a failure can be played again:
CHRONOS_SEED=17 python -m pytest tests/test_everything_at_once.py
"""
import asyncio
import json
import os
import random
import re
import time
from datetime import timedelta

import pytest
from test_flow import FakeBrain, captions, chronos, log_text, until  # noqa: F401
from test_routines import _routine

from chronos import app as app_mod
from chronos import forget, presence, shown, tools

SEEDS = [int(os.environ["CHRONOS_SEED"])] if os.environ.get("CHRONOS_SEED") else [1, 2]
STEPS = int(os.environ.get("CHRONOS_STEPS", 90))
WRONG = re.compile(r"Traceback|failed|went wrong|couldn't|[A-Z]\w+(?:Error|Exception)\b")
# what the test itself makes go wrong
MEANT = re.compile(r"\[phone\]|\[search\]|\[ears\]|usage limit|nobody answered|\[heads-up")


class Brain(FakeBrain):
    """The conversation's, and what tasks and routines are given."""
    side = None

    def __init__(self, app, gate_, side=None):
        super().__init__(gate_)
        self.app, self.side = app, side

    async def ready(self):
        pass

    async def ask(self, text, along=None):
        self.asked.append(text)
        r = self.app.dice
        if self.side is None and "write the file" not in text and "long story" not in text and r.random() < .3:
            yield "tool", "mcp__chronos__show_on_screen"
            self.app.bus.card("A card", "with words", rich=True)
        if self.side is not None and r.random() < .4:
            yield "tool", "Bash"
            self.decisions.append(await self.gate("Bash", {"command": "echo " + "x" * r.randrange(9) + " > a.txt"}, None))
        if r.random() < .08:
            yield "error", "usage limit reached"
        await asyncio.sleep(r.random() * .05)
        async for x in super().ask(text):
            yield x


SAID = ["hello", "please write the file", "tell me a long story", "yes", "no", "stop", "wait", "okay", "set a timer for one second", "how long is left?",
        "cancel the timer", "focus for 45 minutes", "stop focus mode", "stop asking for permission", "confirm", "start asking again",
        "clear the session", "compact the session", "think harder", "quick mode", "listen for my answers", "stop listening for my answers",
        "copy that", "Chronos, yes", "snooze", "skip that", "never mind", "what's running?", "cancel the task", "leave me alone until four", "undo that", "x" * 3000, "", "   "]


def put_off(app, r):
    try:
        app.put_off(r.randrange(1, 9), r.choice(["in 10 minutes", "tomorrow", "done"]), "phone")
    except LookupError:
        pass


def events(app, r, tmp_path):
    """Something that could happen, as a thing to call."""
    later = lambda *item: (lambda: app._from_thread(*item))         # noqa: E731
    now = time.monotonic()
    said = r.choice(SAID)
    pid = (app.bus.snapshot()["pending"] or {}).get("id", "none")
    api = app.server.api
    return r.choice([
        later("typed", said), later("typed", said), later("typed", said), later("phone", said, None), later("phone", said, now - r.random()),
        later("press"), later("heard_start"), later("utterance", said.strip(), now - r.random(), r.random() * 3), later("utterance", "", now, r.random() * 2),
        later("hearing"), later("not_for_me"), later("heard", said.strip() or "hm", now - 1, now, r.random() < .3), later("answer_over", app._answer_gen),
        later("dictating"), later("dictated", "some words", r.choice(["", "the window closed"])), later("permit", pid, r.random() < .5, r.choice(["pc", "phone"])),
        later("permit", "none", True), later("interrupt"), later("work_stop", r.choice([1, 2, "r1", 99]), "app"),
        later("shown", None), later("shown", shown.Shown(where="a window", text="some selected words")),
        later("sent", str(tmp_path / f"from the phone {r.randrange(3)}.txt"), 1),
        lambda: app.bus.dismiss_card(r.randrange(1, 40)), lambda: app.set_mic_mode(r.choice(["ptt", "open", "wake"])),
        lambda: app.speak("Something in between."), lambda: app.mouth.stop(),
        lambda: app.tasks.start(title=f"Look up {r.randrange(9)}", request="look it up", steps=["Look", "Tell"], needs=r.choice([[], ["files"]]))
        if len(app.tasks.active()) < 5 else None,
        lambda: app.store.add("take a break", app.now(), r.choice([None, None, "daily"])),
        lambda: app.store.add("post the letter", app.now(), wait_for="back"),
        lambda: _routine(app, name=f"Routine {time.monotonic()}", when=app.now() + timedelta(seconds=1)) if len(app.routines.all()) < 4 else None,
        lambda: app.on_forgot(forget.Done("x", 1, "the letter", look=forget.Look(terms=["letter"]), here=r.random() < .3)),
        lambda: put_off(app, r),
        lambda: app.heads.page({"id": r.randrange(9), "url": "https://shop.example.com/", "name": "the page"},
                               {"text": "The page now says \u201cin stock\u201d.", "line": "The page: in stock"}, time.time()),
        lambda: api.get("/api/history", {}), lambda: api.get("/api/tasks", {}), lambda: api.get("/api/reminders", {}),
        lambda: setattr(app, "_idle_for_test", r.choice([0, 1, 200, 4000])),
    ])


@pytest.mark.parametrize("seed", SEEDS)
def test_it_comes_through(chronos, tmp_path, monkeypatch, seed):  # noqa: F811
    app, r = chronos, random.Random(seed)
    app.dice = random.Random(seed + 1000)
    app._idle_for_test = 0
    app.brain = Brain(app, app._gate)
    app.open_session = lambda gate_, side: Brain(app, gate_, side)
    monkeypatch.setattr(presence, "idle_seconds", lambda: app._idle_for_test)
    monkeypatch.setattr(tools, "server_config", lambda call=None, tools=None: call)
    monkeypatch.setattr(app_mod, "TICK_S", .3)
    did = []

    lost = []

    async def scenario():
        asyncio.get_running_loop().set_exception_handler(lambda _, c: lost.append(f"{c.get('message')} {c.get('exception')!r}"))
        runner = asyncio.create_task(app.run())
        await until(lambda: any("online" in t for t in captions(app)))
        for _ in range(STEPS):
            e = events(app, r, tmp_path)
            did.append(e)
            e()
            assert not runner.done(), "it hung up"
            await asyncio.sleep(r.choice([0, 0, .01, .05, .2]))
        # everybody goes quiet
        app._idle_for_test = 0
        for text in ("push to talk", "stop listening for my answers", "stop focus mode", "start asking again"):
            await asyncio.sleep(.1)
            app._from_thread("interrupt")
            app._from_thread("typed", text)
        for t in app.tasks.all():
            app._from_thread("work_stop", t.id, "app")
        for x in app.routines.all():
            app.routines.remove(x.id)
        for x in app.store.all():
            app.store.cancel(x.id)
        app.store.add("one that waits", app.now() + timedelta(days=3))
        await until(lambda: app._quiet() and not app.questions, 60,
                    more=lambda: json.dumps({k: app.bus.snapshot()[k] for k in ("state", "activity", "pending")}))
        n = len(app.brain.asked)
        app._from_thread("typed", "are you still there?")
        await until(lambda: any("still there" in a for a in app.brain.asked[n:]))
        await until(lambda: app._quiet() and app.bus.snapshot()["state"] == "idle", 60, more=lambda: str(app.bus.snapshot()["state"]))
        s = app.bus.snapshot()
        assert not s["pending"] and not s["activity"], s
        app._from_thread("quit", True)
        await asyncio.wait_for(runner, 20)

    asyncio.run(scenario())
    wrong = [line for line in log_text().splitlines() if WRONG.search(line) and not MEANT.search(line)]
    assert not wrong and not lost, "\n".join([*wrong[:20], *lost[:20]])
