"""Talking over Chronos, and knowing when somebody's finished.

The sound is real speech (tests/voices) at a virtual desk (virtual_desk.py):
speakers, a room and a microphone, with the timing of a Windows sound card.
"""
import asyncio
import threading
import time
import types
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

import virtual_desk
from chronos import app as app_mod
from chronos import config, console, history, turns
from chronos.echo import N, RATE, Echo, Played, delay
from chronos.mouth import BLOCK, Mouth, _step_back
from test_flow import FakeBrain, captions, log_text, until  # noqa: F401
from test_flow import chronos as _chronos  # noqa: F401,F811  (a fixture)

VOICES = Path(__file__).parent / "voices"
WORDS = {"stop": "Stop.", "wait": "Wait, what about Friday?", "right": "Right.", "cyes": "Chronos, yes.", "yes": "Yes.",
         "no": "No.", "half2": "I was thinking about the, um...", "who": "Who else is working that night?",
         "cstop": "Chrono Stop.",
         "long": "That's fine, but I need to leave by six, so could you move the reminder to half past four?"}
CHRONOS = {"chronos0": "You've got two shifts this week. The first is on Thursday from five until eleven, "
                       "and the second is on Saturday from four until midnight.",
           "chronos4": "It's going to be cold tomorrow, around minus eight in the morning, warming up to minus two by the "
                       "afternoon. Take the heavy coat."}


def sound(name: str) -> np.ndarray:
    return sf.read(VOICES / f"{name}.ogg", dtype="float32")[0]


# ---- lining up the speakers and the microphone -----------------------------------------------------
def tone(k: int, n: int = BLOCK) -> np.ndarray:
    return np.sin(np.arange(k * n, (k + 1) * n) * .05).astype(np.float32) * .3


def test_the_microphone_can_be_open_long_before_the_speakers():
    p = Played(100.0)
    for i in range(200):                                     # 6.4 s of listening, nothing playing
        assert not p.take(512, 100 + (i + 1) * .032).any()
    got = []
    for k in range(50):
        p.put(tone(k), 106.4 + k * .04)
        if k % 4 != 3:
            got.append(p.take(512, 0))
    assert np.abs(np.concatenate(got)).max() > .2            # ...and it still hears what's played


def test_a_gap_in_what_is_played_is_a_gap_in_what_it_expects():
    p = Played(0.0)
    p.take(16, .001)
    for k in range(10):
        p.put(tone(k), k * .04)
    for k in range(10):
        p.put(tone(k), 2 + k * .04)                          # nothing for 1.6 s, then more
    x = p.take(int(2.9 * RATE), 0)
    heard = np.flatnonzero(np.abs(x) > .1) / RATE
    assert not ((heard > .6) & (heard < 1.9)).any() and (heard > 2.05).any()


def test_two_clocks_that_disagree_a_little_never_tear():
    p = Played(0.0)
    p.take(1, 0.0)
    for k in range(3000):                                    # two minutes, 100 parts in a million slow
        p.put(tone(k), max(0, k * .04 * 1.0001 - .04))
    assert p._w == 3000 * 640                                # no silence was put in between


def test_the_speakers_running_dry_is_counted_exactly():
    p = Played(0.0)
    p.take(1, 0.0)
    at = 0.0
    for k in range(200):
        late = .012 if k == 120 else 0                       # this one came 12 ms after they'd run out
        p.put(tone(k), max(0, at - .03) if not late else (at := at + late))
        at += .04
    assert abs(p._w - (200 * 640 + .012 * RATE)) <= 1


def test_an_hour_of_silence_does_not_pull_them_apart():
    p = Played(0.0)
    mic, speakers = 1.00004, .99996                          # 80 parts in a million: a third of a second an hour
    block = np.zeros(BLOCK, np.float32)
    k = r = 0
    worst = []
    for i in range(int(3600 / .032)):
        now = (i + 1) * .032 * mic
        while max(0, k * .04 * speakers - .04) <= now:
            p.put(block, max(0, k * .04 * speakers - .04))
            k += 1
        p.take(512, now)
        r += 512
        if i == 400:
            p.good()
            right = p._r / RATE - now / speakers
        elif i > 400:
            p.drift()
            worst.append(abs(p._r / RATE - now / speakers - right))
    assert max(worst) < .01 and p._r != r


@pytest.mark.parametrize("ms", [1, -5, 14])
def test_a_sound_card_that_hiccups_does_not_make_it_hear_itself(voice, ms):
    mic, ref = at_the_desk(echo=1.5)
    n = mic.size // 512 * 512
    mic, ref = np.concatenate([mic[:n]] * 2), np.concatenate([ref[:n]] * 2)
    by = int(ms * 16)
    mic[n:] = np.roll(mic[n:], by)                           # from here on the echo is this much later
    L, events = listen(voice, mic, ref)
    assert L.sure and events == [] and abs(L.echo.off - by) <= 1
    moved = L.echo.middle()                                  # in the next silence that's handed to Played
    assert abs(moved - (by if ms == 14 else 0)) <= 1 and abs(L.echo.off - (0 if ms == 14 else by)) <= 1


def test_it_measures_how_late_the_echo_is():
    x = np.random.default_rng(0).standard_normal(24000) * .1
    for late in (-300, 0, 800, 7000):
        mic = np.roll(x, late) * .3 + np.random.default_rng(1).standard_normal(24000) * .01
        assert abs(delay(mic, x) - late) <= 1
    assert delay(np.random.default_rng(2).standard_normal(24000) * .01, x) is None       # headphones


# ---- taking its voice out --------------------------------------------------------------------------
def at_the_desk(said: dict[float, str] | None = None, echo: float = 1.2, voice: str = "chronos0"):
    """What the microphone picks up while Chronos says its lines twice, and what was playing."""
    v = np.concatenate([sound(voice), np.zeros(6000, np.float32), sound("chronos4"), np.zeros(6000, np.float32)])
    desk = virtual_desk.Desk(echo=echo, length_s=v.size / 24000 + 2)
    desk.air[:v.size] = v
    for at, name in (said or {}).items():
        s = sound(name)
        desk.near[int(at * RATE):int(at * RATE) + s.size] += s
    n = v.size // 1536 * 1024
    ref = np.concatenate([Played(0.0)._down(v), np.zeros(RATE)])[:n]            # everything's known in advance here
    late = 480                                               # 30 ms through the air and the buffers
    mic = desk.hear(0, n)
    mic = np.concatenate([np.zeros(late, np.float32), mic])[:n]
    return mic, ref


def test_its_own_voice_goes_and_yours_stays():
    e = Echo()
    mic, ref = at_the_desk()
    out = np.concatenate([e.clean(mic[i:i + N], ref[i:i + N]) for i in range(0, mic.size, N)])
    half = mic.size // 2
    assert np.mean(out[half:] ** 2) < np.mean(mic[half:] ** 2) / 100              # 20 dB
    e = Echo()
    mic2, _ = at_the_desk({9.0: "wait"})
    both = np.concatenate([e.clean(mic2[i:i + N], ref[i:i + N]) for i in range(0, mic2.size, N)])
    s = sound("wait")
    a = int(9.0 * RATE) + 480 + N                                                 # the filter adds one step
    heard, spoken = both[a:a + s.size], s[:both[a:a + s.size].size]
    assert np.corrcoef(heard, spoken)[0, 1] > .7


def test_the_native_sums_are_the_readable_ones():
    """chronos/echo.onnx does what Echo._step says, and echo_compare.onnx what
    Echo._compare says. After changing one, change scripts/make_echo_model.py
    and run it."""
    mic, ref = at_the_desk({2.0: "stop"})
    mic, ref = mic[:RATE * 5 // N * N].astype(np.float32), ref[:RATE * 5 // N * N].astype(np.float32)
    mic = np.concatenate([mic[:3 * RATE], np.zeros(200, np.float32), mic[3 * RATE:-200]])        # the sound card hiccups
    fast, slow = Echo(), Echo(native=False)
    assert fast._run is not None and fast._run_compare is not None and slow._run is None
    a, b = (np.concatenate([e.clean(mic[i:i + 2 * N], ref[i:i + 2 * N]) for i in range(0, mic.size, 2 * N)]) for e in (fast, slow))
    assert np.abs(a - b).max() < 1e-3 and np.abs(a).max() > .05
    assert fast.off == slow.off and abs(fast.off - 200) <= 1 and fast.slips == slow.slips == 1
    for n in (1536, 2048, 3072):
        best, alike, now = slow._compare(n)
        assert fast._moved(n) == slow._moved(n)
        native = fast._run_compare(None, {"came": slow._came, "should": slow._should, "at": np.array([slow._at]), "n": np.array([n])})
        assert int(native[0]) == best and abs(native[1] - alike) < 1e-3 and abs(native[2] - now) < 1e-3


@pytest.fixture(scope="module")
def voice():
    v = turns.Voice()
    assert v.kind == "silero"
    return v


def listen(voice, mic, ref, words=lambda s: "Something.", talking=lambda: False, L=None):
    """Everything the listener makes of a recording: [(seconds, event, ...)]."""
    voice.reset()
    L = L or turns.Listener(voice, talking)
    out = []
    for i in range(0, mic.size - 511, 512):
        for kind, s, *rest in L.feed(mic[i:i + 512], ref[i:i + 512]):
            out.append((i / RATE, kind, s, *rest))
            if kind == "words":
                L.words(s, rest[1], words(rest[0]))
    return L, out


@pytest.mark.parametrize("hiccup", [-12, 7, 20])
def test_a_short_word_just_as_the_sound_card_hiccups_is_heard(voice, hiccup):
    """The silence between two sentences is where people say "stop". If the
    sound card stumbles as its voice comes back, its echo is misplaced for a
    moment, and that moment is listened to again once it's known by how much."""
    for at, stumble in [(None, 8.5), (8.15, 8.5), (8.25, 8.5), (8.35, 8.5), (8.45, 8.5),        # (its second line begins at 8.55)
                        (9.3, 9.4), (9.7, 9.8)]:                                                # ...and in mid-sentence
        mic, ref = at_the_desk({at: "stop"} if at else {})
        k, h = int(stumble * RATE), hiccup * 16
        mic = np.concatenate([mic[:k], np.zeros(max(h, 0), np.float32), mic[k + max(-h, 0):], np.zeros(max(-h, 0), np.float32)])
        n = 11 * RATE                                       # (not to the end: this is about that moment)
        _, events = listen(voice, mic[:n], ref[:n])
        starts = [t for t, kind, *_ in events if kind == "start"]
        assert len(starts) == 1 and at < starts[0] < at + .55 if at else not events


@pytest.mark.parametrize("echo", [.5, 1.2, 2.5])
def test_you_are_noticed_over_it_and_it_never_hears_itself(voice, echo):
    mic, ref = at_the_desk(echo=echo)
    L, events = listen(voice, mic, ref)
    assert L.sure and events == []                                                # nobody spoke
    mic, ref = at_the_desk({6.0: "stop", 10.0: "wait"}, echo=echo)
    L, events = listen(voice, mic, ref)
    starts = [t for t, kind, s, *_ in events if kind == "start"]
    assert len(starts) == 2 and all(s.over for _, _, s, *_ in events)
    assert 6.0 < starts[0] < 6.5 and 10.0 < starts[1] < 10.5


def test_catching_up_in_one_go_hears_the_same(voice):
    """On a PC that can't keep up, it takes what has piled up all at once."""
    mic, ref = at_the_desk({6.0: "stop", 10.0: "wait"})
    voice.reset()
    L, starts = turns.Listener(voice), []
    step = 512 * turns.AT_ONCE
    for i in range(0, mic.size - step + 1, step):
        for kind, s, *rest in L.feed(mic[i:i + step], ref[i:i + step]):
            if kind == "start":
                starts.append(L.i * 512 / RATE)
            elif kind == "words":
                L.words(s, rest[1], "Something.")
    assert L.sure and len(starts) == 2 and 6.0 < starts[0] < 7.0 and 10.0 < starts[1] < 11.0


def test_it_reads_everything_that_has_piled_up():
    there = [100, 700, 512 * 3 + 5, RATE * 60]
    asked = []

    class Stream:
        @property
        def read_available(self):
            return there[0]

        def read(self, n):
            asked.append(n)
            there.pop(0)
            return np.zeros((n, 1), np.float32), False
    h = turns.HandsFree(types.SimpleNamespace(bus=None), types.SimpleNamespace(speaking=False), judge=None, on_said=None,
                        voice=lambda x: [])
    h.STUCK_S = .05
    with pytest.raises(RuntimeError):                        # 100 samples, and no more came
        h._read(Stream())
    there.pop(0)
    assert [h._read(Stream())[0].size for _ in range(3)] == asked == [512, 512 * 3, 512 * turns.AT_ONCE]


def test_a_word_that_straddles_the_start_of_its_next_sentence():
    """You say "stop" in the gap, and it starts its next sentence on top of
    you: while the echo's being checked, it doesn't forget it was hearing you."""
    heard = iter([0, 0, .9, .9, .9] + [.9, .9, .9] + [.9, .1, .1])
    L = turns.Listener(lambda x: [next(heard)])
    L.sure = True
    L.echo = types.SimpleNamespace(steady=True, slips=0, levels=np.full(2, .1), again=None, rest=lambda: None,
                                   moved=lambda: False, clean=lambda mic, played, note: mic)
    loud, quiet = np.full(512, .1, np.float32), np.zeros(512, np.float32)
    got = []
    for k in range(11):
        L.echo.steady = k not in (5, 6, 7)                     # its voice has just started again
        got += [(k, kind) for kind, *_ in L.feed(loud, quiet if k < 5 else loud)]
    assert got == [(8, "start")]
    L.said = None                                            # ...but the check itself is never taken for you
    L.voice, L.echo.steady = lambda x: [.9], False
    assert not any(L.feed(loud, loud) for _ in range(20))


def test_until_it_can_tell_itself_from_you_it_does_not_listen_while_talking(voice):
    mic, ref = at_the_desk({.8: "stop"})
    L, events = listen(voice, mic, ref)
    assert not [e for e in events if e[0] < 1.6]
    # and if what's playing never reaches the canceller, it never trusts itself
    L, events = listen(voice, mic, ref * 0, talking=lambda: True)
    assert not L.sure and events == []


@pytest.mark.parametrize("late", [0, 1052, 5000])
def test_it_does_not_trust_itself_before_the_delay_is_known(voice, late):
    """Speakers this many samples later still: measuring that starts the filter
    again, and it must earn its trust again too."""
    mic, ref = at_the_desk()
    mic = np.concatenate([np.zeros(late, np.float32), mic])[:mic.size]
    voice.reset()
    L = turns.Listener(voice)
    played = np.concatenate([np.zeros(RATE), ref])           # Played, with room to read further back
    at, sure = RATE, []
    for i in range(0, mic.size - 511, 512):
        events = L.feed(mic[i:i + 512], played[at + i:at + i + 512])
        if L.shift:
            assert late and not L.sure
            at, L.shift = at - L.shift, 0
        sure.append(L.sure)
        assert not events, (i / RATE, events)
    assert L.sure and sure.index(True) * .032 < 5


def test_headphones_need_no_learning(voice):
    mic, ref = at_the_desk({7.0: "yes"}, echo=0.0)
    L, events = listen(voice, mic, ref)
    assert L.sure and [e[1] for e in events][:1] == ["start"]


# ---- finished? -------------------------------------------------------------------------------------
def alone(*parts) -> np.ndarray:
    out = [np.random.default_rng(3).standard_normal(RATE) * .001]
    for p in parts:
        out.append(sound(p) if isinstance(p, str) else np.random.default_rng(4).standard_normal(int(p * RATE)) * .001)
    x = np.concatenate(out + [np.zeros(3 * RATE)]).astype(np.float32)
    return x[:x.size // 512 * 512]


def test_a_finished_sentence_ends_sooner_than_an_unfinished_one(voice):
    x = alone("who")
    done = 1 + sound("who").size / RATE
    _, events = listen(voice, x, x * 0, words=lambda s: WORDS["who"])
    assert [e[1] for e in events] == ["start", "words", "end"] and events[-1][0] - done < .75
    assert events[-1][3] == WORDS["who"] and not events[-1][2].over
    x = alone("half2")
    _, events = listen(voice, x, x * 0, words=lambda s: WORDS["half2"])
    assert events[-1][1] == "end" and 1.2 < events[-1][0] - (1 + sound("half2").size / RATE) < 2.2


def test_pausing_to_think_does_not_end_your_turn(voice):
    x = alone("half2", 1.0, "who")
    texts = iter([WORDS["half2"], "I was thinking about the, um, who else is working that night?"])
    _, events = listen(voice, x, x * 0, words=lambda s: next(texts))
    assert [e[1] for e in events] == ["start", "words", "words", "end"]
    assert events[-1][3].endswith("that night?")
    assert events[-1][2].sound and sum(b.size for b in events[-1][2].sound) > 3 * RATE      # the whole of it


def test_nothing_said_is_nothing(voice):
    x = alone("right")
    _, events = listen(voice, x, x * 0, words=lambda s: "")
    assert [e[1] for e in events] == ["start", "words", "gone"]


@pytest.mark.parametrize("text, more", [
    ("Can you remind me to?", True), ("I was thinking about the...", True), ("Send a message to Tom and tell him.", True),
    ("So on Friday I'm working and.", True), ("Skiing is a major activity with many", True), ("I was, um,", True),
    ("What time is it?", False), ("Who else is working that night?", False), ("Yes.", False), ("Stop", False),
    ("Turn it on.", False), ("", False), ("Open Spotify!", False)])
def test_unfinished(text, more):
    assert turns.unfinished(text) is more


@pytest.mark.parametrize("text, is_nod", [
    ("Right.", True), ("Yeah, yeah.", True), ("Mm-hmm.", True), ("Oh, wow!", True), ("Okay, cool.", True),
    ("No.", False), ("Stop.", False), ("Okay, stop.", False), ("Yes, but what about Friday?", False), ("", False)])
def test_nod(text, is_nod):
    assert turns.nod(text) is is_nod


@pytest.mark.parametrize("text, is_hush", [
    ("Phrono stop.", True), ("Stop!", True), ("Hold on.", True), ("Please, stop.", True), ("Don't stop.", False),
    ("Which bus stop?", False), ("I'd like you to stop.", False), ("Wait, what about Friday?", False)])
def test_hush(text, is_hush):
    assert turns.hush(text) is is_hush


def test_its_own_words():
    said = " ".join(CHRONOS.values())
    for leak in ("You've got two sports this week.", "The first is on Thursday.", "around minus eight in the morning"):
        assert turns.own_words(leak, said)
    for you in ("Thursday?", "The first one?", "What about the first week of March?", "Is the coat in the car or the house?",
                "Stop.", WORDS["long"], WORDS["who"]):
        assert not turns.own_words(you, said)
    assert not turns.own_words("what about the first week", "")


@pytest.mark.parametrize("text, called, rest", [
    ("Chrono Stop.", True, "Stop."), ("Chrono, stop", False, ""), ("Chrono's, what time is it?", True, "what time is it?"),
    ("Chromos yes", True, "yes"), ("Hey Chronos!", True, ""), ("Chrono Trigger is a game", False, ""),
    ("Chronology matters", False, "")])
def test_ways_whisper_spells_the_name(text, called, rest):
    assert console.wake_split(text) == (called, rest)


def test_stop_words_said_alone():
    for t in ("Stop.", "Wait!", "Hold on a second.", "Okay, stop.", "That's enough."):
        assert console.match(t) == "stop"
    assert console.match("Wait, what about Friday?") is None


# ---- holding its breath ------------------------------------------------------------------------------
class Bus:
    def __init__(self):
        self.blocks = 0

    def set_voice(self, on):
        pass

    def feed_audio(self, block):
        self.blocks += 1


@pytest.fixture
def mouth():
    m = Mouth({"thinking_tick": False}, Bus(), mute=True)
    m.engine = types.SimpleNamespace(synth=lambda text: iter([np.ones(24000 * 2, np.float32) * .1]))
    yield m
    m.shutdown()


def test_held_and_released(mouth):
    started = []
    mouth.hold(5)
    mouth.say("One.", on_start=lambda: started.append(1))
    time.sleep(.3)
    assert mouth.speaking and not started and not mouth.bus.blocks      # doesn't start on top of you
    mouth.release()
    time.sleep(.5)
    assert started and mouth.saying == "One." and list(mouth.said) == ["One."]
    mouth.hold(.4)
    time.sleep(.1)
    n = mouth.bus.blocks
    time.sleep(.15)
    assert mouth.bus.blocks == n and mouth.speaking                      # holding
    time.sleep(.5)
    assert mouth.bus.blocks > n                                          # nobody renewed it: carries on by itself
    mouth.hold(60)
    mouth.stop()
    assert not mouth.held and not mouth.speaking


def test_nothing_slips_out_after_the_pc_stood_still(mouth, monkeypatch):
    mouth.say("One.")
    time.sleep(.2)
    write, wrote = mouth._write, []

    def frozen(block):                       # the PC stops for a second, just after you began to speak
        wrote.append((time.monotonic(), bool(np.abs(block).max() > .01)))
        if len(wrote) == 4:
            time.sleep(1)
        write(block)
    mouth.hold(.5)
    monkeypatch.setattr(mouth, "_write", frozen)
    time.sleep(2)
    back = next(t for (was, _), (t, _) in zip(wrote, wrote[1:]) if t - was > .9)
    after = [t - back for t, loud in wrote if loud and t >= back]
    assert .2 < after[0] < .6                # it still had that long to be renewed, and then carries on by itself


def test_it_carries_on_from_a_gap_between_words():
    a = np.ones(48000, np.float32)
    a[24000:25500] = 0
    assert 23500 <= _step_back(a, 36000) <= 25500
    assert _step_back(a, 1000) == 0


# ---- the app ------------------------------------------------------------------------------------------
def quiet_app(app, mode):
    """The running app, with the always-on microphone's words put in by hand."""
    app.mic_mode = mode
    return lambda text, ago=0.0, over=False: app._from_thread("heard", text, time.monotonic() - ago, time.monotonic(), over)


async def running(app):
    runner = asyncio.create_task(app.run())
    await until(lambda: app.inbox is not None and any("online" in t for t in captions(app)))
    await until(lambda: not app.mouth.speaking)
    return runner


def slow_voice(app, seconds=1.0):
    app.mouth.engine = types.SimpleNamespace(synth=lambda t: iter([np.full(int(24000 * seconds), .05, np.float32)]))


def test_a_yes_over_its_own_voice_never_approves(_chronos):
    app = _chronos

    async def scenario():
        runner = await running(app)
        heard = quiet_app(app, "open")
        slow_voice(app, 1.5)
        app._from_thread("typed", "please write the file")
        await until(lambda: app.pending)
        for t in ("Wait.", "Yes.", "Chronos, yes.", "Go ahead."):
            heard(t, over=True)
        await asyncio.sleep(.3)
        assert app.pending and not app.brain.decisions
        assert "heard a yes before I'd finished asking" in log_text()
        await until(lambda: app.mouth.pc.saying.startswith("I was still talking"), 15)
        await until(lambda: not app.mouth.speaking, 15)
        heard("Chronos, yes.")
        await until(lambda: app.brain.decisions)
        assert app.brain.decisions[-1].behavior == "allow"
        app.approvals.clear()
        await until(lambda: app._quiet(), 15)
        app._from_thread("typed", "write the file again")
        await until(lambda: app.pending)
        t0 = time.monotonic()
        heard("No.", over=True)                               # a no counts at once, and ends the question
        await until(lambda: len(app.brain.decisions) == 2)
        assert app.brain.decisions[-1].behavior == "deny" and time.monotonic() - t0 < 1
        await until(lambda: app._quiet(), 15)
        heard("Turn off permission checks.")
        await until(lambda: app.confirm)
        heard("Say confirm.", over=True)                      # its own voice, asking for the word
        heard("Confirm.", over=True)
        await asyncio.sleep(.3)
        assert app.confirm and not app.auto
        app._from_thread("quit", True)
        await asyncio.wait_for(runner, 20)
    asyncio.run(scenario())


def test_cut_off_mid_answer(_chronos, monkeypatch):
    app = _chronos
    kept = []
    monkeypatch.setattr(history, "record", lambda you, said, tools=(), **kw: kept.append((you, said, kw.get("interrupted"))))

    async def scenario():
        runner = await running(app)
        heard = quiet_app(app, "open")
        slow_voice(app)
        app._from_thread("typed", "hello")
        await until(lambda: app.mouth.pc.saying == "All systems steady.")
        heard("Wait, what about Friday?", over=True)
        await until(lambda: len(app.brain.asked) == 2)
        assert "They cut your last reply off" in app.brain.asked[1] and "All systems steady." in app.brain.asked[1]
        assert "Third thought" not in app.brain.asked[1] and app.brain.asked[1].endswith("Wait, what about Friday?")
        await until(lambda: not app.mouth.speaking and not app._turn_running())
        app._from_thread("typed", "hello again")              # said once, not every time
        await until(lambda: len(app.brain.asked) == 3)
        assert "cut your last reply off" not in app.brain.asked[2]
        # a turn that was still going is stopped
        app._from_thread("typed", "tell me a long story")
        await until(lambda: app.mouth.pc.saying == "Starting a long answer.")
        heard("Stop.", over=True)
        await until(lambda: not app._turn_running() and not app.mouth.speaking)
        assert kept[-1] == ("tell me a long story", "Starting a long answer.", True) and len(app.brain.asked) == 4
        app._from_thread("quit", True)
        await asyncio.wait_for(runner, 20)
    asyncio.run(scenario())


def test_carrying_on_before_it_answers_is_one_sentence(_chronos, monkeypatch):
    app = _chronos
    kept = []
    monkeypatch.setattr(history, "record", lambda you, said, tools=(), **kw: kept.append(you))

    async def scenario():
        runner = await running(app)

        class Slow(FakeBrain):
            async def ask(self, text):
                self.asked.append(text)
                if "tool" in text:
                    yield "tool", "Read"
                await asyncio.sleep(1.2)
                yield "say", "Right."
                yield "done", None
        app.brain = Slow(app._gate)
        heard = quiet_app(app, "wake")
        heard("Chronos, remind me tomorrow.")
        await until(lambda: len(app.brain.asked) == 1)
        heard("About the boiler.")                            # no name needed: it's the same sentence
        await until(lambda: len(app.brain.asked) == 2)
        assert app.brain.asked[1].endswith("] remind me tomorrow About the boiler.")
        await until(lambda: app._quiet() and kept)
        assert kept == ["remind me tomorrow About the boiler."]
        # once something's been done about the first half, it's a new sentence
        heard("Use the tool.")
        await until(lambda: app.turn_tools)
        heard("And the other one.")
        await until(lambda: len(app.brain.asked) == 4)
        assert app.brain.asked[3].endswith("] And the other one.")
        app._from_thread("quit", True)
        await asyncio.wait_for(runner, 20)
    asyncio.run(scenario())


def test_who_may_interrupt(_chronos):
    app = _chronos
    pc = app.mouth.pc
    pc.said.append(CHRONOS["chronos0"])
    pc.saying = "The first is on Thursday."
    for app.mic_mode in ("open", "wake"):
        for app.answering in (True, False):
            talking = app.mic_mode == "open" or app.answering
            assert app._for_whom("Wait, what about Friday?", True) == ("" if talking else "room")
            assert app._for_whom("Okay.", True) == app._for_whom("On Thursday.", True) == "nod"
            assert app._for_whom("On Thursday?", True) == ("" if talking else "room")
            assert app._for_whom("You've got two sports this week.", True) == "echo"
            for always in ("Stop.", "Phrono stop.", "Chrono Stop.", "Chronos, what about Friday?", "Goodbye Chronos."):
                assert app._for_whom(always, True) == ""
            assert app._for_whom("I've got two shifts this week?", False) == ""        # said back to it, once it's finished
            assert app._for_whom("So anyway I told him", False) == ""      # not over it: _heard decides, as before
    app.answering, pc.saying = True, "Want me to move it?"
    assert app._for_whom("Yeah.", True) == app._for_whom("Move it.", True) == ""       # an answer, not a nod


# ---- all of it, in real time --------------------------------------------------------------------------
class Whisper:
    """Knows which recordings it's hearing, by comparing them."""

    def transcribe(self, audio, **kw):
        found = []
        n = 1 << int(np.ceil(np.log2(audio.size + 6 * RATE)))
        A = np.fft.rfft(audio, n)
        for name, text in WORDS.items():
            s = sound(name)
            c = np.fft.irfft(A * np.fft.rfft(s, n).conj(), n)
            at = int(np.abs(c[:audio.size]).argmax())
            there = audio[at:at + s.size]
            if there.size > .8 * s.size and np.abs(c[at]) > .5 * np.sqrt((there ** 2).sum() * (s ** 2).sum()):
                found.append((at, text))
        return [types.SimpleNamespace(text=" ".join(t for _, t in sorted(found)))], None


class Speech:
    name, voice, device = "recorded", "", ""

    def synth(self, text):
        yield next((sound(n) for n, t in CHRONOS.items() if t == text), np.full(12000, .02, np.float32))


@pytest.fixture
def desk(_chronos, monkeypatch, tmp_path):
    desk = virtual_desk.Desk(echo=1.2).install(monkeypatch)
    cfg = dict(_chronos.cfg, greeting=CHRONOS["chronos4"], mic_mode="open", talk_over=True)
    app = app_mod.Chronos(cfg, open_browser=False)
    app.mouth.engine = Speech()
    app.ears.model = Whisper()
    app.brain = types.SimpleNamespace()
    app.brain = FakeBrain(app._gate)

    async def ask(text):
        app.brain.asked.append(text)
        yield "say", CHRONOS["chronos0"]
        yield "done", None
    app.brain.ask = ask
    return desk, app


@pytest.fixture
def busy():
    """Something else in the engine that never lets go of Python by itself."""
    done = threading.Event()

    def work():
        while not done.is_set():
            sum(range(2000))
    threading.Thread(target=work, daemon=True).start()
    yield
    done.set()


def test_a_conversation_at_the_desk(desk, busy):
    desk, app = desk

    async def scenario():
        runner, beside = asyncio.create_task(app.run()), asyncio.create_task(desk.watch())
        await until(lambda: app.hands_free is not None, 20)
        for _ in range(3):                                                  # the greeting is enough to learn the room,
            await until(lambda: app.hands_free.listener.sure or not app.mouth.speaking, 25)
            if app.hands_free.listener.sure:
                break
            app.mouth.say(CHRONOS["chronos4"])                              # ...or on a very busy machine, that and more
            await until(lambda: app.mouth.speaking)
        assert app.hands_free.listener.sure
        await until(lambda: not app.mouth.speaking, 20)
        app._from_thread("typed", "what are my shifts?")
        await until(lambda: app.mouth.speaking)
        await asyncio.sleep(1)
        before, t0 = log_text().count("carried on ("), desk.now()
        desk.talk(sound("right"))                                           # "right": it carries on
        # (or it can't make out the word, on a machine this busy: then it carries on as well)
        await until(lambda: log_text().count("carried on (") > before, 8, lambda: desk.story(t0, 8))
        assert app.mouth.speaking and len(app.brain.asked) == 1
        await asyncio.sleep(1)
        t0 = desk.now()
        desk.talk(sound("wait"))                                            # a real interruption
        await until(lambda: len(app.brain.asked) == 2, 8, lambda: desk.story(t0, 8))
        assert "They cut your last reply off" in app.brain.asked[1] and app.brain.asked[1].endswith(WORDS["wait"])
        assert not desk.loud(t0 + 1.0, t0 + sound("wait").size / RATE), desk.story(t0)      # it had gone quiet to listen
        await asyncio.sleep(1.5)
        t1 = desk.now()
        desk.talk(sound("stop"))
        await until(lambda: not app.mouth.speaking, 6, lambda: desk.story(t1, 6))
        await asyncio.sleep(.6)
        assert desk.silent_for() > .4 and len(app.brain.asked) == 2
        app._from_thread("typed", "again")                                  # and with nobody talking, it finishes
        desk.hiccup_s = .009                                                # (even if the sound card stutters)
        await until(lambda: app.mouth.speaking)
        await until(lambda: not app.mouth.speaking, 20)
        assert len(app.brain.asked) == 3 and "heard my own voice" not in log_text()
        beside.cancel()
        print(desk.story(t0))
        app._from_thread("quit", True)
        await asyncio.wait_for(runner, 20)
    asyncio.run(scenario())


def test_switched_off_it_is_deaf_while_it_talks(desk):
    desk, app = desk
    app.cfg["talk_over"] = False

    async def scenario():
        runner = asyncio.create_task(app.run())
        await until(lambda: app.hands_free is not None, 20)
        await until(lambda: not app.mouth.speaking, 20)
        app._from_thread("typed", "what are my shifts?")
        await until(lambda: app.mouth.speaking)
        await asyncio.sleep(1)
        desk.talk(sound("stop"))
        await asyncio.sleep(2)
        assert app.mouth.speaking and app.server.api._talk_over() == "off"
        app._from_thread("quit", True)
        await asyncio.wait_for(runner, 20)
    asyncio.run(scenario())


def test_a_microphone_that_fails_is_tried_again_and_never_leaves_it_holding(desk, monkeypatch):
    desk, app = desk
    waits = []
    monkeypatch.setattr(app.stopping, "wait", lambda s: waits.append(s))
    monkeypatch.setattr(turns.HandsFree, "STUCK_S", .2)
    said = []
    monkeypatch.setattr(app, "_from_thread", lambda *a: said.append(a))
    app.mic_mode, app.mouth.pc.hold = "open", lambda s: setattr(app.mouth.pc, "_held_until", time.monotonic() + 99)
    app.mouth.pc.hold(1)
    desk.broken = True
    app._open_mic_thread(app._mic_gen)
    assert waits == [1, 2, 4, 8] and said[-1][0] == "mic_error" and desk.opened == app_mod.MIC_TRIES + 1
    assert not app.mouth.pc.held and app.mouth.pc.played is None and app.hands_free is None


def test_stumbling_over_itself_ends(voice):
    """Whatever goes wrong with the echo, it can't stop at the same place for ever."""
    held = []
    mouth = types.SimpleNamespace(speaking=True, hold=lambda s: held.append(1), release=lambda: None, played=None)
    ears = types.SimpleNamespace(bus=None, transcribe=lambda s: "")
    h = turns.HandsFree(ears, mouth, judge=lambda t, o: "nod", on_said=None, voice=voice)
    h.listener.sure = True
    gone = []
    h._not_for_me = lambda s, why: (gone.append(why), turns.HandsFree._not_for_me(h, s, why))
    for _ in range(3):
        s = turns.Said(1, True, h.listener.i)
        h.listener.feed = lambda *a, s=s: [("start", s), ("gone", s)] if not s.dropped else []
        h.hear(np.zeros(512, np.float32))
    assert "echo" in gone and not h.listener.sure


def test_a_false_start_and_a_right_are_not_taken_for_its_own_voice(voice):
    """It stopped for nothing, you said "right" and "yeah", and then you did
    interrupt. That's still you."""
    held, words = [], iter(["", "Right.", "Yeah.", "Wait, what about Friday?"])
    mouth = types.SimpleNamespace(speaking=True, hold=lambda s: held.append(1), release=lambda: None, played=None)
    said = []
    h = turns.HandsFree(types.SimpleNamespace(bus=None), mouth, on_said=lambda text, *a: said.append(text), voice=voice,
                        judge=lambda t, over: "nod" if turns.nod(t) else "")
    h.listener.sure = True
    for text in words:
        s = turns.Said(1, True, h.listener.i)
        h.listener.feed = lambda *a, s=s, text=text: [("start", s), ("end", s, text) if text else ("gone", s)]
        h.hear(np.zeros(512, np.float32))
    assert said == ["Wait, what about Friday?"] and h.listener.sure
    # but if it goes on and on, it's no conversation
    for _ in range(6):
        h.listener.feed = lambda *a, s=turns.Said(1, True, h.listener.i): [("start", s)] + ([] if s.dropped else [("end", s, "Yeah.")])
        h.hear(np.zeros(512, np.float32))
    assert h._echoes


@pytest.mark.parametrize("ms, at", [(3, 6.37), (26, 6.37), (35, 6.37)])
def test_a_hiccup_in_the_middle_of_a_word_is_not_you(voice, ms, at):
    """The echo comes late from then on. It's found within a tenth of a second,
    and neither what was heard until then nor what still rings counts."""
    mic, ref = at_the_desk()
    a = int(at * RATE)
    mic = np.concatenate([mic[:a], np.zeros(ms * 16, np.float32), mic[a:]])[:mic.size]
    L, events = listen(voice, mic, ref)
    assert L.sure and events == [] and L.echo.slips


def test_it_hears_nothing_while_the_phone_talks_or_the_key_is_down(voice):
    mouth = types.SimpleNamespace(speaking=False, hold=lambda s: None, release=lambda: None, played=None)
    x = alone("who")
    for deaf in (True, False):
        started = []
        voice.reset()
        h = turns.HandsFree(types.SimpleNamespace(bus=None, transcribe=lambda s: ""), mouth, judge=lambda t, o: "",
                            on_said=None, on_start=started.append, deaf=lambda: deaf, voice=voice)
        for i in range(0, x.size, 512):
            h.hear(x[i:i + 512])
        assert started == ([] if deaf else [False])


def test_it_says_in_the_log_when_it_cannot_be_interrupted(voice, monkeypatch):
    said = []
    monkeypatch.setattr(turns, "log", said.append)
    mouth = types.SimpleNamespace(speaking=True, hold=lambda s: None, release=lambda: None, played=None)
    h = turns.HandsFree(types.SimpleNamespace(bus=None, transcribe=lambda s: ""), mouth, judge=lambda t, o: "",
                        on_said=None, voice=voice)
    mic, ref = at_the_desk()
    unrelated = np.tile(np.random.default_rng(5).permutation(ref), 2)
    h.played.take = lambda n, now: unrelated[h.listener.i * 512:][:512]     # what's played isn't what it's told
    for i in range(0, 14 * RATE, 512):
        h.hear(mic[i:i + 512])
    assert h.state == "learning" and any("still gets through" in s for s in said)
    said.clear()
    h.listener.forget_room()
    ref_at = iter(range(0, mic.size - 512, 512))
    h.played.take = lambda n, now: ref[(i := next(ref_at)):i + 512]
    for i in range(0, 10 * RATE, 512):
        h.hear(mic[i:i + 512])
    assert h.state == "sure" and sum("tell my own voice" in s for s in said) == 1


def test_settings_and_health_show_it(_chronos):
    api = _chronos.server.api
    _chronos.ears = types.SimpleNamespace(device_desc="cuda/float16")
    assert api._health()["ears"]["device"] == "cuda/float16"
    assert config.DEFAULTS["talk_over"] is True and config.DEFAULTS["mic_mode"] == "ptt"
    assert api._health()["ears"]["talk_over"] == ""              # push to talk: the microphone is closed
    _chronos.hands_free = types.SimpleNamespace(state="sure")
    assert api._health()["ears"]["talk_over"] == "sure"
