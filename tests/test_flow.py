"""The whole voice line, end to end, with a scripted brain and a fake voice:
turns stream into captions and speech, permission asks are answered by click
and by voice, interruption cancels and re-aligns, reminders fire, the face
server guards its door, and goodbye hangs up."""
import asyncio
import json
import socket
import time
import urllib.request
from datetime import timedelta

import numpy as np
import pytest

from chronos import app as app_mod
from chronos import clock, server as server_mod
from chronos.config import load


class FakeEngine:
    name = "fake"

    def synth(self, text):
        n = int(24000 * min(0.4, 0.02 * len(text)))
        yield (np.sin(np.arange(n) * 0.05) * 0.2).astype(np.float32)


class FakeBrain:
    def __init__(self, gate):
        self.gate = gate
        self.asked, self.decisions, self.resets = [], [], 0
        self.effort = None

    async def start(self, resume=None):
        return False

    async def ask(self, text):
        self.asked.append(text)
        if "write the file" in text:
            yield "say", "Let me write that file."
            yield "tool", "Write"
            result = await self.gate("Write", {"file_path": "C:/elsewhere/x.txt"}, None)
            self.decisions.append(result)
            yield "say", "Done." if result.behavior == "allow" else "Okay, I won't."
        elif "long story" in text:
            yield "say", "Starting a long answer."
            await asyncio.sleep(60)
        else:
            yield "say", "Hello there."
            yield "say", "All systems steady."
            yield "say", "Third thought."
        yield "done", None

    async def reset(self):
        self.resets += 1

    async def interrupt(self):
        pass

    async def stop(self):
        pass

    async def restart(self, fresh=False):
        pass

    async def set_effort(self, effort, model=None):
        self.effort = effort
        self.model = model


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


async def until(pred, timeout=10.0, more=None):
    end = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < end:
        if pred():
            return True
        await asyncio.sleep(0.05)
    said = "".join(line for line in log_text().splitlines(True)[-40:] if "[face]" not in line)
    raise AssertionError(f"condition never became true. {more() if more else ''}\nThe log:\n{said}")


def log_text() -> str:
    from chronos import log
    if not log._file:
        return ""
    log._file.flush()
    return open(log._file.name, encoding="utf-8").read()


def captions(app, who="chronos"):
    return [c["text"] for c in app.bus.snapshot()["captions"] if c["who"] == who]


@pytest.fixture
def chronos(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "STATE_DIR", tmp_path)
    monkeypatch.setattr(server_mod, "FACE_FILE", tmp_path / "face.json")
    monkeypatch.setattr(server_mod, "STATE_DIR", tmp_path)
    monkeypatch.setattr(app_mod, "claude_logged_in", lambda: True)
    monkeypatch.setattr(app_mod, "save_key", lambda *a: None)
    cfg = load()
    cfg.update(face_port=free_port(), resume_last_session=False, permission_mode="ask")
    a = app_mod.Chronos(cfg, text_only=True, mute=True, open_browser=False)
    a.mouth.engine = FakeEngine()
    a.brain = FakeBrain(a._gate)
    return a


def test_full_voice_line(chronos):
    app = chronos

    async def scenario():
        runner = asyncio.create_task(app.run())
        await until(lambda: app.inbox is not None and any("online" in t for t in captions(app)))

        # a normal turn: timestamped, streamed, captioned, spoken
        app._from_thread("typed", "hello")
        await until(lambda: "Hello there. All systems steady. Third thought." in captions(app))
        assert app.brain.asked[0].startswith("[") and app.brain.asked[0].endswith("hello")
        await until(lambda: not app.mouth.speaking and app.bus.snapshot()["state"] == "idle")

        # permission asked, answered by a click on the face
        app._from_thread("typed", "please write the file")
        await until(lambda: app.bus.snapshot()["pending"] is not None)
        pending = app.bus.snapshot()["pending"]
        assert pending["what"] == "create x.txt"
        await until(lambda: any("Quick check: I want to create x.txt" in t for t in captions(app)))
        app._from_thread("permit", pending["id"], True)
        await until(lambda: any(t.endswith("Done.") for t in captions(app)))
        assert app.brain.decisions[-1].behavior == "allow"

        # that yes is remembered: the same folder isn't asked about again...
        assert any(k.startswith("edit:") for k in app.approvals.all())
        # ...until you say "forget my approvals"
        app.approvals.clear()

        # permission denied by voice; the words go back to the model
        app._from_thread("typed", "now write the file again")
        await until(lambda: app.bus.snapshot()["pending"] is not None)
        app._from_thread("typed", "no, put it in drafts instead")
        await until(lambda: any(t.endswith("Okay, I won't.") for t in captions(app)))
        assert app.brain.decisions[-1].behavior == "deny"
        assert "put it in drafts instead" in app.brain.decisions[-1].message

        # "stop" cancels a running turn and re-aligns the brain
        resets = app.brain.resets
        app._from_thread("typed", "tell me a long story")
        await until(lambda: "Starting a long answer." in captions(app))
        assert app._turn_running()
        app._from_thread("typed", "stop")
        await until(lambda: not app._turn_running())
        assert app.brain.resets > resets

        # console verbs never reach the model
        n = len(app.brain.asked)
        app._from_thread("typed", "What time is it?")
        await until(lambda: any(t.startswith("It's ") and ("AM" in t or "PM" in t) for t in captions(app)))
        app._from_thread("typed", "think harder")
        await until(lambda: app.brain.effort == "high")
        assert len(app.brain.asked) == n

        # a reminder comes due and is spoken
        now = clock.now(app.tz)
        app.store.add("stretch your legs", now + timedelta(seconds=1), now=now)
        await until(lambda: "Reminder: stretch your legs." in captions(app), timeout=8)

        # the face server: typed input works with the token, not without
        port = app.server.port
        token = app.server.token
        req = urllib.request.Request(f"http://127.0.0.1:{port}/ask", method="POST",
                                     data=json.dumps({"text": "hi from the face"}).encode(),
                                     headers={"X-Chronos-Token": token, "Content-Type": "application/json"})
        await asyncio.to_thread(urllib.request.urlopen, req)
        await until(lambda: "hi from the face" in captions(app, "you"))
        await until(lambda: app.brain.asked[-1].endswith("hi from the face"))      # (shown a moment before it's asked)
        bad = urllib.request.Request(f"http://127.0.0.1:{port}/ask", method="POST",
                                     data=b'{"text":"evil"}', headers={"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as e:
            await asyncio.to_thread(urllib.request.urlopen, bad)
        assert e.value.code == 403

        # wake word: room talk is ignored, the name wakes it, follow-ups flow
        app.mic_mode = "wake"
        app.attentive_until = 0
        await until(lambda: not app.mouth.speaking and not app._turn_running())
        app.attentive_until = 0
        n = len(app.brain.asked)
        app._from_thread("heard", "so anyway I told him the game was on", 0.0)
        app._from_thread("heard", "Hey Chronos, are you there?", 0.0)
        await until(lambda: len(app.brain.asked) == n + 1)
        assert app.brain.asked[-1].endswith("are you there?")
        assert not any("game was on" in a for a in app.brain.asked)
        await until(lambda: not app.mouth.speaking and not app._turn_running())
        app._from_thread("heard", "and one more thing", 0.0)          # no name needed right after a reply
        await until(lambda: len(app.brain.asked) == n + 2)
        await until(lambda: not app.mouth.speaking and not app._turn_running())

        # a question while the mic is always on: the room can't answer it
        n_dec = len(app.brain.decisions)
        app._from_thread("typed", "please write the file")
        await until(lambda: app.bus.snapshot()["pending"] is not None)
        app._from_thread("heard", "so anyway the game was on", time.monotonic())
        app._from_thread("heard", "okay", time.monotonic())
        await until(lambda: any("say \u201cChronos, yes\u201d" in t for t in captions(app)))
        assert app.bus.snapshot()["pending"] is not None and len(app.brain.decisions) == n_dec
        assert not any("game was on" in t for t in captions(app, "you"))
        app._from_thread("heard", "Chronos, yes", time.monotonic())
        await until(lambda: len(app.brain.decisions) == n_dec + 1)
        assert app.brain.decisions[-1].behavior == "allow"
        await until(lambda: not app.mouth.speaking and not app._turn_running())
        assert "game was on" not in log_text()               # what the room said is kept nowhere

        app.attentive_until = 0
        app._from_thread("heard", "Chronos.", 0.0)                    # just the name
        await until(lambda: "Yes?" in captions(app))

        # the face's quit button hangs up cleanly
        app._from_thread("quit")
        assert await asyncio.wait_for(runner, 20) == 0

    asyncio.run(scenario())


def test_a_restart_nobody_asked_for_makes_no_sound(chronos, monkeypatch):
    """After an update or a crash, possibly in the middle of the night: no
    greeting, no goodbye, but reminders are still spoken."""
    app = chronos
    monkeypatch.setenv("CHRONOS_QUIET_START", "1")
    said = []
    speak = app.speak
    monkeypatch.setattr(app, "speak", lambda text, *a, **k: (said.append(text), speak(text, *a, **k)))

    async def scenario():
        runner = asyncio.create_task(app.run())
        await until(lambda: app.bus.snapshot()["info"].get("up"))
        await asyncio.sleep(0.3)
        assert said == []
        app.store.add("stretch", app.now() + timedelta(seconds=0), now=app.now())
        await until(lambda: said == ["Reminder: stretch."])
        app.store.path.write_text("{ damaged")             # and a damaged file is mended, and mentioned on screen
        await until(lambda: any("was damaged" in c["text"] for c in app.bus.snapshot()["cards"]))
        app._from_thread("quit", True)
        assert await asyncio.wait_for(runner, 20) == 0
        assert said == ["Reminder: stretch."]

    asyncio.run(scenario())


def test_the_health_page_says_how_updates_are_going(chronos, monkeypatch):
    from chronos import update
    from chronos.api import DesktopApi
    monkeypatch.setattr(update, "record", lambda root=None: {"status": "undone", "why": "went back to abc1234: it never came up",
                                                             "checked": 5.0})
    u = DesktopApi(chronos)._health()["update"]
    assert u["status"] == "undone" and "went back" in u["why"] and u["checked"] == 5.0 and u["on"] is True
