"""Push to talk, with "listen for my answer" on: Chronos asks, you just answer.
In real time, in the pretend room of test_natural_voice."""
import asyncio
import time

import pytest
from test_flow import chronos as _chronos, until  # noqa: F401
from test_natural_voice import desk, running, sound  # noqa: F401

from chronos import app as app_mod
from chronos import console, risk

ASKS = "Shall I move the reminder to half past four?"


class Voice:
    """Says everything in a real voice, right up to the end."""
    name, voice, device = "recorded", "", ""

    def synth(self, text):
        yield sound("chronos0")[-int(1.6 * 24000):]


@pytest.fixture
def room(desk, monkeypatch):              # noqa: F811
    d, app = desk
    app.mic_mode, app.cfg["mic_mode"], app.cfg["listen_for_answers"], app.cfg["greeting"] = "ptt", "ptt", True, "Chronos is online."
    app.mouth.engine = Voice()

    async def ask(text):
        app.brain.asked.append(text)
        yield "say", ASKS if "remind" in text else "Right."
        yield "done", None
    app.brain.ask = ask
    return d, app


def scene(app, go):
    async def all_of_it():
        runner = await running(app)
        await until(lambda: not app.mouth.speaking and not app.answer_until, 20)
        try:
            await go()
        finally:
            app._from_thread("quit", True)
            await asyncio.wait_for(runner, 20)
    asyncio.run(all_of_it())


def test_you_can_just_answer(room):
    d, app = room

    async def go():
        assert d.opened == 0                                          # the greeting isn't a question
        app._from_thread("typed", "remind me about the boiler")
        await until(lambda: app.answer_until, 20)
        now = app.bus.snapshot()
        assert now["state"] == "listening" and now["activity"] == "for your answer"
        await until(lambda: d.opened == 1)
        d.talk(sound("yes"), .2)
        await until(lambda: len(app.brain.asked) == 2, 10)
        assert app.brain.asked[1].endswith("] Yes.")                    # (and never its own last words)
        await until(lambda: app._quiet() and not app.answer_until and app.hands_free is None, 15)
        await asyncio.sleep(.6)
        assert d.opened == 1 and app.bus.snapshot()["state"] == "idle" and not app.bus.snapshot()["activity"]      # "Right." isn't a question
    scene(app, go)
    assert len(app.brain.asked) == 2


def test_nobody_answers(room, monkeypatch):
    d, app = room
    monkeypatch.setattr(app_mod, "ANSWER_S", 1.2)

    async def go():
        app._from_thread("typed", "remind me about the boiler")
        await until(lambda: app.answer_until, 20)
        end = app.answer_until
        await until(lambda: not app.answer_until and app.hands_free is None)
        assert d.opened == 1 and -.05 < time.monotonic() - end < 3 and app.bus.snapshot()["state"] == "idle"
        await asyncio.sleep(.5)
        assert d.opened == 1 and len(app.brain.asked) == 1
    scene(app, go)


@pytest.mark.parametrize("why", ["switched off", "on the phone", "the key is held", "it said something else"])
def test_otherwise_the_microphone_stays_shut(room, why):
    d, app = room

    async def go():
        if why == "switched off":
            app.cfg["listen_for_answers"] = False
        if why == "the key is held":
            app.key = type("Key", (), {"is_held": lambda s: True, "wait_press": lambda s, timeout=None: time.sleep(.05), "stop": lambda s: None})()
        await app.handle_text("hello" if why == "it said something else" else "remind me", via="phone" if why == "on the phone" else "pc")
        await until(lambda: app.brain.asked and app._quiet(), 20)
        await asyncio.sleep(.6)
        assert d.opened == 0 and not app.answer_until
    scene(app, go)


def test_a_television_doesnt_keep_it_talking(room, monkeypatch):
    d, app = room
    monkeypatch.setattr(app_mod, "ANSWERS_MAX", 1)

    async def ask(text):
        app.brain.asked.append(text)
        yield "say", ASKS
        yield "done", None
    app.brain.ask = ask

    async def go():
        app._from_thread("typed", "remind me")
        await until(lambda: d.opened == 1, 20)
        d.talk(sound("yes"), .2)
        await until(lambda: len(app.brain.asked) == 2 and app._quiet() and app.hands_free is None, 20)
        await asyncio.sleep(.8)
        assert d.opened == 1 and app.bus.snapshot()["state"] == "idle"       # it asked again, and leaves it at that
        app._from_thread("typed", "remind me")
        await until(lambda: d.opened == 2, 20)
    scene(app, go)


def test_a_high_risk_yes_still_needs_the_name(room):
    d, app = room
    said = []

    async def go():
        r = risk.Risk(risk.HIGH, "deletes files")
        asked = asyncio.create_task(app._ask(r, "delete the folder", "x", {"tool": "Bash", "tier": "high", "reason": "", "what": "", "detail": ""}, ""))
        await until(lambda: d.opened == 1, 20)
        said.append(app.bus.snapshot()["captions"][-1]["text"])
        d.talk(sound("yes"), .2)
        await until(lambda: app.pending.get("hinted"), 15)
        assert not asked.done()
        await until(lambda: d.opened == 2 and not app.mouth.speaking, 20)        # it listens again after saying how
        d.talk(sound("cyes"), .3)
        got = await asyncio.wait_for(asked, 15)
        assert got.behavior == "allow"
    scene(app, go)
    assert "Chronos, yes" in said[0]


def test_a_broken_microphone_only_means_no_shortcut(room):
    d, app = room
    d.broken = True

    async def go():
        app._from_thread("typed", "remind me about the boiler")
        await until(lambda: d.opened and not app.answer_until, 20)
        tried = d.opened
        await asyncio.sleep(.5)
        assert app.bus.snapshot()["state"] == "idle" and d.opened == tried and not app.mouth.speaking
    scene(app, go)


def test_switching_it_by_voice(room):
    _, app = room
    assert console.match("Listen for my answers.") == "answers" and console.match("don't listen for my answers") == "noanswers"

    async def go():
        for text, on in (("stop listening for my answers", False), ("listen for my answers", True)):
            await app.handle_text(text)
            assert app.cfg["listen_for_answers"] is on and app._listening() is on
    scene(app, go)
