"""When things break: Claude Code's process dies, the internet goes, the
sign-in runs out, the graphics card is full, the speakers are unplugged.
Chronos has to say so, and be there for the next thing you ask."""
import asyncio
import sys
import threading
import time
import types

import numpy as np
import pytest
from test_flow import FakeEngine, captions, chronos, log_text, until  # noqa: F401 (chronos is a fixture)

from chronos import app as app_mod
from chronos import brain as brain_mod
from chronos import sound
from chronos.brain import Brain, trouble
from chronos.bus import Bus


# ---- what went wrong: these are Claude Code's own words, copied from real failures --------------------
@pytest.mark.parametrize("words, kind", [
    ("API Error: Connection refused \u2014 a firewall or proxy may be blocking it (ECONNREFUSED)", "offline"),
    ("API Error: Unable to connect to API (ENOTFOUND)", "offline"),
    ("API Error: 529 Overloaded. This is a server-side issue, usually temporary \u2014 try again in a moment.", "busy"),
    ("API Error: 500 Internal server error. This is a server-side issue, usually temporary", "busy"),
    ("API Error: Server is temporarily limiting requests (not your usage limit) \u00b7 This request would exceed your "
     "account's rate limit", "busy"),
    ("You've hit your session limit \u00b7 resets 8pm (America/Denver)", "limit"),
    ("Claude AI usage limit reached", "limit"),
    ("OAuth token has expired. Please run /login", "signin"),
    ("Invalid API key \u00b7 Please run /login", "signin"),
    ("Not logged in", "signin"),
    ("error_max_turns", ""), ("something odd", ""), ("", "")])
def test_failures_are_told_apart(words, kind):
    assert trouble(words) == kind


# ---- the brain, with a pretend Claude Code ----------------------------------------------------------------
def message(kind, **kw):
    return type(kind, (), {**kw, "__init__": lambda self: None})()


def says(text):
    return message("StreamEvent", parent_tool_use_id=None, event={
        "type": "content_block_delta", "delta": {"type": "text_delta", "text": text}})


DONE = message("ResultMessage", session_id="s-1", is_error=False, total_cost_usd=0)


class Cli:
    """Stands in for ClaudeSDKClient. `turns` is what it does with each
    question, over all the processes there are: a list of messages, or an
    exception raised once those are read; "dead" can't even be asked."""
    turns: list = []
    started: list = []

    def __init__(self, options):
        self.options = options
        self.dead = False

    async def connect(self):
        Cli.started.append(self.options.resume)

    async def disconnect(self):
        pass

    async def interrupt(self):
        pass

    async def query(self, text):
        if self.dead or Cli.turns and Cli.turns[0] == "dead":
            if not self.dead:
                Cli.turns.pop(0)
            self.dead = True
            raise RuntimeError("Cannot write to terminated process (exit code: 1)")
        self.now = list(Cli.turns.pop(0))

    async def receive_response(self):
        if self.dead:
            return                               # what the real one does: nothing, and no error
        for m in self.now:
            if isinstance(m, Exception):
                self.dead = True
                raise m
            yield m
            if type(m).__name__ == "ResultMessage":
                return
        self.dead = True


@pytest.fixture
def real_brain(tmp_path, monkeypatch):
    monkeypatch.setattr(brain_mod, "ClaudeSDKClient", Cli)
    monkeypatch.setattr(brain_mod, "SESSION_FILE", tmp_path / "session.txt")
    Cli.turns, Cli.started = [], []
    return Brain({"model": "m", "vault_dir": str(tmp_path)})


async def ask(b, text):
    return [(k, v if k != "done" else "") async for k, v in b.ask(text)]


def test_a_session_that_died_in_the_meantime_is_started_again_unnoticed(real_brain):
    Cli.turns = [[says("Hello. "), DONE], "dead", [says("Still here. "), DONE]]

    async def go():
        await real_brain.start()
        assert await ask(real_brain, "hi") == [("say", "Hello."), ("done", "")]
        assert await ask(real_brain, "still there?") == [("say", "Still here."), ("done", "")]
    asyncio.run(go())
    assert Cli.started == [None, "s-1"]              # ...with the same conversation


def test_dying_halfway_is_an_error_and_the_next_question_works(real_brain):
    """It used to look recovered when it wasn't: every question after that was
    met with silence, until Chronos was started again."""
    Cli.turns = [[DONE], [says("One. "), RuntimeError("Command failed with exit code 1")], [says("Fine. "), DONE]]

    async def go():
        await real_brain.start()
        await ask(real_brain, "hi")
        heard = []
        with pytest.raises(RuntimeError):
            async for k, v in real_brain.ask("count"):
                heard.append(v)
        assert heard == ["One."]                     # not asked again: something may have been done already
        await real_brain.reset()                     # what the app does before the next turn
        assert Cli.started == [None, "s-1"]
        assert await ask(real_brain, "and now?") == [("say", "Fine."), ("done", "")]
    asyncio.run(go())


def test_ending_without_an_answer_is_an_error_too(real_brain):
    Cli.turns = [[says("One. ")]]

    async def go():
        await real_brain.start()
        with pytest.raises(brain_mod.SessionEnded):
            await ask(real_brain, "hi")
    asyncio.run(go())


def test_it_says_when_claude_cant_be_reached(real_brain):
    def retry(n, status, error):
        return message("SystemMessage", data={"subtype": "api_retry", "attempt": n, "error_status": status, "error": error})
    Cli.turns = [[retry(1, None, "unknown"), retry(2, 529, "overloaded"), retry(3, 401, "authentication_failed"),
                  message("SystemMessage", data={"subtype": "init"}), DONE]]

    async def go():
        await real_brain.start()
        assert await ask(real_brain, "hi") == [("retry", ("offline", 1)), ("retry", ("busy", 2)),
                                               ("retry", ("signin", 3)), ("done", "")]
    asyncio.run(go())


def test_when_the_plans_limit_resets_is_remembered(real_brain):
    info = types.SimpleNamespace(status="rejected", resets_at=1234567890)
    Cli.turns = [[message("RateLimitEvent", rate_limit_info=info), DONE]]

    async def go():
        await real_brain.start()
        await ask(real_brain, "hi")
    asyncio.run(go())
    assert real_brain.limit_until == 1234567890


# ---- the app ---------------------------------------------------------------------------------------------
def _line(app, *steps):
    async def scenario():
        runner = asyncio.create_task(app.run())
        await until(lambda: app.bus.snapshot()["info"].get("up"))
        await until(lambda: not app.mouth.speaking)
        for step in steps:
            await step()
        app._from_thread("typed", "goodbye chronos")
        assert await asyncio.wait_for(runner, 20) == 0
    asyncio.run(scenario())


def _script(app, turns):
    """Each question gets the next thing in `turns`: events, or an exception."""
    async def ask_(text):
        app.brain.asked.append(text)
        now = turns.pop(0) if turns else [("say", "Hello there.")]
        for x in now:
            if isinstance(x, Exception):
                raise x
            yield x
        yield "done", None
    app.brain.ask = ask_


def test_a_broken_turn_is_said_and_the_next_one_works(chronos):  # noqa: F811
    app = chronos
    _script(app, [[RuntimeError("boom")]])

    async def broken():
        app._from_thread("typed", "one")
        await until(lambda: any("Something went wrong" in t for t in captions(app)))
        app._from_thread("typed", "two")
        await until(lambda: "Hello there." in captions(app))
    _line(app, broken)


def test_one_bad_moment_doesnt_end_the_line(chronos, monkeypatch):  # noqa: F811
    """An error while dealing with one thing used to close the whole engine."""
    app = chronos
    real, bad = app.handle_text, ["bad one"]

    async def handle(text, *a, **k):
        if text in bad:
            raise KeyError("nobody saw this coming")
        return await real(text, *a, **k)
    monkeypatch.setattr(app, "handle_text", handle)

    async def go():
        app._from_thread("typed", "bad one")
        await until(lambda: any("Something went wrong" in t for t in captions(app)))
        app._from_thread("permit")                       # not even a proper message
        app._from_thread("typed", "hello")
        await until(lambda: any("Hello there." in t for t in captions(app)))
    _line(app, go)
    assert "nobody saw this coming" in log_text()


def test_it_connects_when_asked_if_it_couldnt_at_the_start(chronos, monkeypatch):  # noqa: F811
    app, signed_in, restarts = chronos, [False], []
    monkeypatch.setattr(app_mod, "claude_logged_in", lambda: signed_in[0])

    async def restart(fresh=False):
        restarts.append(fresh)
    app.brain.restart = restart

    async def go():
        assert not app.brain_ok
        await until(lambda: any("isn't signed in" in t for t in captions(app)))
        app._from_thread("typed", "hello?")
        await until(lambda: sum("claude auth login" in t for t in captions(app)) == 2)
        assert not app.brain.asked and not restarts
        signed_in[0] = True                              # you ran it: no need to start Chronos again
        await until(lambda: not app.mouth.speaking)
        app._from_thread("typed", "and now?")
        await until(lambda: any("Hello there." in t for t in captions(app)))
        assert app.brain_ok and restarts == [False]
    _line(app, go)


def test_it_tries_again_by_itself_too(chronos):  # noqa: F811
    app = chronos

    async def go():
        app.brain_ok, app._brain_at = False, time.monotonic() + 60
        await app._brain_tick()
        assert not app.brain_ok                          # not yet
        app._brain_at = 0.0
        await app._brain_tick()
        assert app.brain_ok
        await until(lambda: "I'm connected again." in captions(app))
    _line(app, go)


def test_a_signin_that_runs_out_gets_a_fresh_start(chronos):  # noqa: F811
    app, restarts = chronos, []
    _script(app, [[("error", "OAuth token has expired. Please run /login")]])

    async def restart(fresh=False):
        restarts.append(fresh)
    app.brain.restart = restart

    async def go():
        app._from_thread("typed", "one")
        await until(lambda: any("claude auth login" in t for t in captions(app)))
        assert not app.brain_ok
        await until(lambda: not app.mouth.speaking and not app._turn_running())
        app._from_thread("typed", "two")
        await until(lambda: any("Hello there." in t for t in captions(app)))
        assert restarts == [False] and app.brain_ok
    _line(app, go)


def test_no_internet_is_said_while_its_still_trying(chronos):  # noqa: F811
    app = chronos
    _script(app, [[("retry", ("offline", n)) for n in range(1, 7)]
                  + [("error", "API Error: Connection refused (ECONNREFUSED)")]])

    async def go():
        app._from_thread("typed", "hello")
        await until(lambda: any("I couldn't reach the internet" in t for t in captions(app)))
        assert sum("I'll keep trying" in t for t in captions(app)) == 1
    _line(app, go)


def test_the_limit_says_when_it_resets(chronos):  # noqa: F811
    app = chronos
    said = []
    app.speak = lambda text, **k: said.append(text)
    app.brain.limit_until = time.time() + 26 * 3600
    app.report_error("You've hit your weekly limit")
    assert said[-1].startswith("I've hit the plan's usage limit. It resets tomorrow at") or "resets" in said[-1]
    app.brain.limit_until = time.time() - 60                 # an old one says nothing about this one
    app.report_error("You've hit your weekly limit")
    assert said[-1].endswith("Try me again a little later.")
    app.mouth.shutdown()


def test_a_broken_routine_turn_counts_as_failed(chronos):  # noqa: F811
    """run_turn's answer decides whether a routine that runs with you is
    tried again; an error used to count as done."""
    app = chronos
    _script(app, [[("error", "API Error: 529 Overloaded")], [("say", "All good.")]])

    async def go():
        app.loop = asyncio.get_running_loop()
        assert await app.run_turn("x", source="routine") is False
        assert await app.run_turn("x", source="routine") is True
    asyncio.run(go())
    app.mouth.shutdown()


def test_a_checkpoint_whose_session_dies_waits_its_turn(chronos):  # noqa: F811
    app = chronos
    _script(app, [[RuntimeError("Cannot write to terminated process")]])

    async def go():
        app.loop = asyncio.get_running_loop()
        assert await app.run_background("x", 1.0, 1) is False
    asyncio.run(go())
    assert app._ckpt_retry_at > time.monotonic() + 1000 and not app.background and app.brain.resets == 1
    app.mouth.shutdown()


def test_compacting_can_be_stopped_and_can_fail(chronos):  # noqa: F811
    app = chronos
    _script(app, [[RuntimeError("no")], [("error", "usage limit reached")]])

    async def go():
        app._from_thread("typed", "compact the session")
        await until(lambda: any("Something went wrong on my end" in t for t in captions(app)))
        app._from_thread("typed", "compact the session")
        await until(lambda: any("the plan's usage limit" in t for t in captions(app)))         # it says why
        app._from_thread("typed", "compact the session")
        await until(lambda: "Compacted." in captions(app))
    _line(app, go)


# ---- hearing --------------------------------------------------------------------------------------------
def test_the_talk_key_survives_a_recording_it_cant_transcribe(chronos):  # noqa: F811
    app, presses, sent = chronos, [1.0, 2.0], []

    class Key:
        def wait_press(self, timeout=None):
            if presses:
                return presses.pop(0)
            app.stopping.set()

        def is_held(self):
            return False

    class Ears:
        tries = 0

        def record_held(self, held):
            return np.ones(16000, np.float32)

        def transcribe(self, audio):
            Ears.tries += 1
            if Ears.tries == 1:
                raise RuntimeError("CUDA failed with error out of memory")
            return "hello"
    app.key, app.ears = Key(), Ears()
    app._from_thread = lambda *item: sent.append(item[:2])
    app._key_thread()
    assert sent == [("press",), ("heard_start",), ("ears_error", "CUDA failed with error out of memory"),
                    ("press",), ("heard_start",), ("utterance", "hello")]
    app.mouth.shutdown()


def _ears(monkeypatch, **models):
    """Ears whose Whisper on each device does what `models` says."""
    made = []

    class Whisper:
        def __init__(self, name, device, compute_type):
            made.append(device)
            self.device = device

        def transcribe(self, audio, **kw):
            now = models[self.device]
            if isinstance(now, Exception):
                raise now
            return [types.SimpleNamespace(text=now)], None
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Whisper))
    from chronos.ears import Ears
    return Ears({}), made


def test_a_full_graphics_card_doesnt_make_it_deaf(monkeypatch):
    from chronos import ears as ears_mod
    models = {"cuda": "on the card", "cpu": "on the processor"}
    e, made = _ears(monkeypatch, **models)
    loud = np.full(16000 * 3, .1, np.float32)
    e.warm()
    assert e.transcribe(loud) == "on the card" and made == ["cuda"]
    real = e.model.transcribe

    def full(audio, **kw):
        raise RuntimeError("CUDA failed with error out of memory")
    e.model.transcribe = full
    assert e.transcribe(loud) == "on the processor"
    e.model.transcribe = real
    assert e.transcribe(loud) == "on the processor" and made == ["cuda", "cpu"]      # not asked again for a while
    e._gpu_at = time.monotonic() - ears_mod.GPU_AGAIN_S
    assert e.transcribe(loud) == "on the card"


def test_a_failure_on_the_processor_is_still_a_failure(monkeypatch):
    e, _ = _ears(monkeypatch, cuda=RuntimeError("no CUDA"), cpu="fine")
    assert e.warm() and e.device_desc.endswith("on cpu")

    def broken(audio, **kw):
        raise RuntimeError("broken")
    e.model.transcribe = broken
    with pytest.raises(RuntimeError):
        e.transcribe(np.full(16000 * 3, .1, np.float32))


# ---- the voice --------------------------------------------------------------------------------------------
class Pipe:
    """Kokoro's pipeline, on a graphics card that may be full."""

    def __init__(self, lang_code, repo_id, device):
        self.model = self
        self.device = device or "cuda"
        self.said = []

    def to(self, device):
        self.device = device

    def __call__(self, piece, voice, speed):
        if self.device == "cuda" and Pipe.full:
            raise RuntimeError("CUDA out of memory")
        self.said.append((self.device, piece))
        yield None, None, np.full(2400, .2, np.float32)


@pytest.fixture
def kokoro(monkeypatch):
    Pipe.full = False
    monkeypatch.setitem(sys.modules, "kokoro", types.SimpleNamespace(KPipeline=Pipe))
    return Pipe


def test_a_full_graphics_card_doesnt_make_it_mute(kokoro):
    from chronos.mouth import KokoroEngine
    e = KokoroEngine("bm_george", 1.0)
    assert e.device == "cuda" and sum(a.size for a in e.synth("One.")) > 2400
    Pipe.full = True
    assert sum(a.size for a in e.synth("Two.")) > 2400 and e.device == "cpu"
    list(e.synth("Three."))
    assert e.pipe.said == [("cuda", "One."), ("cpu", "Two."), ("cpu", "Three.")]
    e._back_at = 0.0                                          # still full five minutes later...
    list(e.synth("Four."))
    assert e.device == "cpu" and e._back_at > time.monotonic() + 100
    Pipe.full, e._back_at = False, 0.0                        # ...and then it isn't
    list(e.synth("Five."))
    assert e.pipe.said[-1] == ("cuda", "Five.")


def test_the_voice_loads_on_the_processor_if_the_card_is_full(kokoro):
    from chronos import mouth
    Pipe.full = True
    m = mouth.Mouth({}, Bus(), mute=True)
    assert m.warm().device == "cpu"
    m.shutdown()


def test_the_windows_voice_never_runs_what_it_says(monkeypatch):
    """PowerShell takes a curly apostrophe for a quote mark, so text pasted
    into the command could end the string and run the rest of itself."""
    from chronos import mouth
    ran = {}

    def run(cmd, env=None, **kw):
        ran.update(cmd=cmd, env=env)
        raise OSError("not here")
    monkeypatch.setattr(mouth.subprocess, "run", run)
    evil = "it\u2019s fine\u2019); Remove-Item C:\\ -Recurse; (\u2018"
    with pytest.raises(OSError):
        list(mouth.SapiEngine().synth(evil))
    assert "Remove-Item" not in " ".join(ran["cmd"]) and ran["env"]["CHRONOS_SAY"] == evil


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own voice")
def test_the_windows_voice_speaks():
    from chronos import mouth
    pytest.importorskip("soundfile")
    try:
        audio = np.concatenate(list(mouth.SapiEngine().synth("It\u2019s \u201cfine\u201d, isn't it? $5 `ok`")))
    except mouth.subprocess.CalledProcessError as e:
        pytest.skip(f"no Windows voice on this computer: {e.stderr[-200:]!r}")
    assert audio.size > mouth.RATE // 2 and np.abs(audio).max() > .01


def test_finishing_as_something_new_is_said_doesnt_count_as_silence():
    """The last sentence ends at the very moment the next one arrives."""
    from chronos.mouth import Mouth
    bus = Bus()
    m = Mouth({}, bus, mute=True)
    m.engine = FakeEngine()
    real, late = bus.set_voice, []

    def set_voice(on):
        real(on)
        if not on and not late:
            t = threading.Thread(target=m.say, args=("And another thing entirely.",))
            t.start()
            late.append(t)
            time.sleep(.1)
    bus.set_voice = set_voice
    m.say("One thing.")
    end = time.monotonic() + 5
    while not late and time.monotonic() < end:
        time.sleep(.01)
    late[0].join(2)
    time.sleep(.02)
    assert m.speaking                                    # it used to say it had finished
    assert m.wait_done(5) and m._pending == 0
    m.shutdown()


# ---- the speakers and the microphone come and go -------------------------------------------------------------
class Devices:
    """A pretend sounddevice: `out` is whether there are speakers, `known`
    whether PortAudio has noticed (it only looks when it's started)."""

    def __init__(self):
        self.out = self.known = True
        self.fresh, self.streams, self.written = 0, [], 0
        dev = self

        class Stream:
            latency = .01
            read_available = 512

            def __init__(self, **kw):
                if not (dev.known and dev.out):
                    raise RuntimeError("Error querying device -1")
                dev.streams.append(self)

            def start(self):
                pass

            def abort(self):
                pass

            def close(self):
                if self in dev.streams:
                    dev.streams.remove(self)

            def write(self, block):
                if not dev.out:
                    raise RuntimeError("Unanticipated host error")
                dev.written += len(block)
                time.sleep(.002)

            def read(self, n):
                time.sleep(.005)
                return np.zeros((n, 1), np.float32), False
        self.OutputStream = self.InputStream = Stream

    def query_hostapis(self):
        return []

    def query_devices(self, *a, **k):
        return []

    def _terminate(self):
        assert not self.streams, "it was started again under somebody's feet"

    def _initialize(self):
        self.fresh += 1
        self.known = self.out


@pytest.fixture
def devices(monkeypatch):
    d = Devices()
    monkeypatch.setitem(sys.modules, "sounddevice", d)
    monkeypatch.setattr(sound, "_open", 0)
    monkeypatch.setattr(sound, "_stale", False)
    monkeypatch.setattr(sound, "_looked", -1e9)
    monkeypatch.setattr(sound, "FRESH_S", 0)
    monkeypatch.setattr(sound, "watch", lambda: None)
    return d


def _wait(pred, s=5):
    end = time.monotonic() + s
    while not pred():
        assert time.monotonic() < end, "it never happened"
        time.sleep(.01)


def test_unplugged_speakers_are_used_again_when_theyre_back(devices, monkeypatch):
    """It used to go mute until it was started again."""
    from chronos import mouth
    monkeypatch.setattr(mouth, "LOOK_S", .05)
    m = mouth.Mouth({}, Bus())
    m.engine = FakeEngine()
    m.say("Can you hear me?")
    assert m.wait_done(5) and devices.written > 0
    devices.out = False                                   # unplugged
    m.say("And now?")
    assert m.wait_done(10)                                # nothing hangs
    assert not m.mute and not devices.streams
    devices.out, before = True, devices.written           # plugged in, but PortAudio doesn't know yet
    m.say("What about now?")
    assert m.wait_done(5) and devices.written > before and devices.known
    m.shutdown()
    assert not devices.streams and sound._open == 0


def test_a_new_default_moves_the_voice_and_the_microphone(devices, monkeypatch):
    from chronos import mouth, turns
    from chronos.ears import Ears
    monkeypatch.setattr(sound, "FRESH_S", 3.0)            # one look is enough for both, whoever is first

    class Quiet:
        def __call__(self, x):
            return [0.0] * (x.size // turns.WINDOW)
    m = mouth.Mouth({}, Bus())
    m.engine = FakeEngine()
    m.say("Hello.")
    assert m.wait_done(5)
    e, over, runs = Ears({}), threading.Event(), []

    def mic():
        while not over.is_set():
            runs.append(1)
            turns.HandsFree(e, m, judge=lambda *a: "", on_said=lambda *a: None, abort=over.is_set, voice=Quiet()).run()
    t = threading.Thread(target=mic, daemon=True)
    t.start()
    _wait(lambda: len(devices.streams) == 2)
    before = devices.fresh
    with sound._cv:
        sound._stale = True                               # what the watcher does when Windows' default changes
    _wait(lambda: devices.fresh == before + 1 and len(devices.streams) == 2 and len(runs) == 2)
    over.set()
    t.join(5)
    assert not t.is_alive() and not sound._stale
    m.shutdown()
    assert sound._open == 0


def test_one_look_serves_everyone_who_was_waiting_for_it(devices):
    """The voice and the microphone both notice a new default. The second used
    to start the sound system again as well, or wait for the first to let go."""
    held, got = sound.opened(devices.OutputStream), []
    sound._stale = True
    both = [threading.Thread(target=lambda: got.append(sound.look_again()), daemon=True) for _ in range(2)]
    for t in both:
        t.start()
    _wait(lambda: sound._asking == 2)
    sound.closed(held)
    for t in both:
        t.join(5)
    assert got == [True, True] and devices.fresh == 1
    assert not sound.let_go()


def test_giving_up_waiting_does_not_let_go_for_somebody_else(devices):
    held, got = sound.opened(devices.OutputStream), []
    slow = threading.Thread(target=lambda: got.append(sound.look_again(5)), daemon=True)
    slow.start()
    _wait(lambda: sound._asking == 1)
    assert sound.look_again(.05) is False and sound.let_go()
    sound.closed(held)
    slow.join(5)
    assert got == [True] and devices.fresh == 1 and not sound.let_go()


def test_the_microphone_is_looked_for_again(devices):
    from chronos.ears import Ears
    devices.known = False                                 # it was plugged in after Chronos started
    with Ears({}).stream() as s:
        assert s.read(10)[0].shape == (10, 1) and devices.fresh == 1
    devices.out = devices.known = False
    with pytest.raises(RuntimeError), Ears({}).stream():
        pass
    assert sound._open == 0


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows")
def test_windows_says_what_its_default_devices_are():
    import ctypes
    got = []

    def go():
        ctypes.windll.ole32.CoInitializeEx(None, 0)
        for _ in range(200):                              # often enough that a leak or a bad pointer would show
            got.append(sound.defaults())
    t = threading.Thread(target=go)
    t.start()
    t.join(30)
    assert len(got) == 200
    assert got[-1] is None or len(got[-1]) == 2 and all(isinstance(x, str) for x in got[-1])
