"""Your words, typed where the cursor is; what's selected, read out; and the last answer, copied."""
import asyncio
import sys
import threading
import time
import types

import numpy as np
import pytest
from test_flow import captions, chronos, until  # noqa: F401

from chronos import computer, console, dictate, history, shown
from chronos.speech import aloud, to_paste

NOTEPAD = computer.Win(hwnd=7, title="letter.txt", app="notepad", pid=70, focused=True)
ADMIN = computer.Win(hwnd=6, title="Registry Editor", app="regedit", pid=60, focused=True)


def talk(app, scene):
    async def go():
        runner = asyncio.create_task(app.run())
        await until(lambda: app.inbox is not None and any("online" in t for t in captions(app)))
        try:
            await scene()
        finally:
            app._from_thread("quit")
            await asyncio.wait_for(runner, 15)
    asyncio.run(go())


@pytest.fixture
def typed(monkeypatch):
    """What reaches the window in front."""
    out = []
    monkeypatch.setattr(computer, "WINDOWS", True)
    monkeypatch.setattr(computer, "dpi_aware", lambda: None)
    monkeypatch.setattr(computer, "list_windows", lambda: [NOTEPAD])
    monkeypatch.setattr(computer, "_type", lambda w, text, stop=None: out.append(text))
    monkeypatch.setattr(computer, "above_us", lambda hwnd: hwnd == ADMIN.hwnd)
    monkeypatch.setattr(dictate, "_let_go", lambda seconds=2.0: True)
    return out


# ---- the keys ----------------------------------------------------------------------------------------

def key(monkeypatch, name="right_ctrl"):
    fake, K = types.ModuleType("pynput"), types.SimpleNamespace
    keys_ = {n: K(name=n) for n in ("ctrl_r", "shift", "shift_r")}
    fake.keyboard = K(Key=K(**keys_), KeyCode=K(from_char=lambda c: K(name=c)),
                      Listener=lambda **k: K(start=lambda: None, stop=lambda: None))
    monkeypatch.setitem(sys.modules, "pynput", fake)
    from chronos import keys
    return keys.TalkKey(name), keys_


def test_shift_before_or_during(monkeypatch):
    k, n = key(monkeypatch)
    k._down(n["ctrl_r"])
    assert not k.shifted
    k._down(n["shift"])
    k._up(n["shift"])
    assert k.shifted                                        # once is enough, it needn't be held
    k._up(n["ctrl_r"])
    k._down(n["ctrl_r"])
    assert not k.shifted                                    # and it's only for that time
    k._up(n["ctrl_r"])
    k._down(n["shift_r"])
    k._down(n["ctrl_r"])
    k._down(n["ctrl_r"])                                    # (the key repeating)
    assert k.shifted


def test_a_shortcut_isnt_dictation(monkeypatch):
    k, n = key(monkeypatch)
    k._down(n["ctrl_r"])
    k._down(n["shift"])
    before = k.other_at
    k._down(types.SimpleNamespace(name="t"))
    k._down(n["shift"])
    assert not k.shifted and k.other_at > before


def test_shift_as_the_talk_key_is_only_that(monkeypatch):
    k, n = key(monkeypatch, "right_shift")
    k._down(n["shift_r"])
    assert k.is_held() and not k.shifted


# ---- typing ------------------------------------------------------------------------------------------

def test_the_next_sentence_gets_its_space(typed, monkeypatch):
    d = dictate.Dictation()
    d.write(NOTEPAD, " Dear Sam,\nthank you. ")
    d.write(NOTEPAD, "It arrived.")
    d.write(NOTEPAD, "Again.", key_at=time.monotonic() + 1)      # you typed something in between
    d.write(computer.Win(8, "x", "word", 80), "Elsewhere.")
    d.at -= dictate.AGAIN_S
    d.write(computer.Win(8, "x", "word", 80), "Much later.")
    assert typed == ["Dear Sam, thank you.", " It arrived.", "Again.", "Elsewhere.", "Much later."]


def test_not_with_ctrl_still_down(typed, monkeypatch):
    monkeypatch.setattr(dictate, "_let_go", lambda seconds=2.0: False)
    with pytest.raises(computer.ComputerError, match="held down"):
        dictate.Dictation().write(NOTEPAD, "x")
    assert not typed


def test_not_where_windows_would_throw_it_away(chronos, typed, monkeypatch):              # noqa: F811
    monkeypatch.setattr(computer, "list_windows", lambda: [ADMIN])
    out = keys_and_ears(chronos, monkeypatch)
    assert not typed and out[-1][0] == "dictated" and "regedit is running as administrator" in out[-1][2]


def keys_and_ears(app, monkeypatch, text="Dear Sam, thank you.", shifted=True, seconds=2.0):
    """Hold the talk key once and say this. Returns what the app was told."""
    out, left = [], [1.0]

    class Key:
        other_at = 0.0

        def wait_press(self, timeout=None):
            if not left:
                app.stopping.set()
                return None
            return left.pop()

        def is_held(self):
            return False
    Key.shifted = shifted
    app.key, app.stopping = Key(), threading.Event()
    app.ears = types.SimpleNamespace(transcribe=lambda a: text, record_held=lambda held, **k: (held(), np.ones(int(16000 * seconds)))[1] if seconds else None)
    monkeypatch.setattr(app, "_from_thread", lambda *item: out.append(item))
    monkeypatch.setattr(app, "_may_draw", lambda: False)
    monkeypatch.setattr(app, "_ask_box", lambda: out.append(("ask_box",)))
    app._key_thread()
    return out


def test_what_you_say_is_typed_and_goes_nowhere_else(chronos, typed, monkeypatch):              # noqa: F811
    out = keys_and_ears(chronos, monkeypatch)
    assert typed == ["Dear Sam, thank you."]
    assert [i[0] for i in out] == ["dictating", "heard_start", "dictated"] and out[-1][2] == ""
    assert chronos.mouth.pc.held                                                                  # quiet while you talked


@pytest.mark.parametrize("why", ["no shift", "switched off", "chronos in front"])
def test_otherwise_its_for_chronos(chronos, typed, monkeypatch, why):              # noqa: F811
    if why == "switched off":
        chronos.cfg["dictate"] = False
    if why == "chronos in front":
        monkeypatch.setattr(computer, "list_windows", lambda: [computer.Win(9, "Chronos", "python", 90, focused=True)])
    out = keys_and_ears(chronos, monkeypatch, shifted=why != "no shift")
    assert out[-1][:2] == ("utterance", "Dear Sam, thank you.") and not typed
    assert out[0][0] == ("dictating" if why == "chronos in front" else "press")


def test_nothing_said_and_only_tapped(chronos, typed, monkeypatch):              # noqa: F811
    assert keys_and_ears(chronos, monkeypatch, text="")[-1][:2] == ("utterance", "") and not typed      # "Sorry, I didn't catch that"
    assert "ask_box" not in [i[0] for i in keys_and_ears(chronos, monkeypatch, seconds=0)]


def test_it_keeps_nothing_and_stops_nothing(chronos, typed, monkeypatch):              # noqa: F811
    from test_flow import log_text
    app = chronos

    async def scene():
        app._from_thread("typed", "tell me a long story")
        await until(lambda: app._turn_running())
        turn = app.turn
        app._from_thread("dictating")
        app._from_thread("dictated", "A private letter", "")
        await until(lambda: app.inbox.empty() and app.bus.snapshot()["state"] in ("thinking", "speaking"))
        assert "private" not in app.last_said[1]                            # "copy that" is still about the last answer
        assert app.turn is turn and not turn.cancelled()
        app._from_thread("typed", "stop")
        await until(lambda: not app._turn_running())
        app._from_thread("dictated", "A private letter", "Another window came to the front.")
        await until(lambda: any(c["title"] == "Not typed" for c in app.bus.snapshot()["cards"]))
        assert "A private letter" in app.bus.snapshot()["cards"][-1]["text"] and app.last_said[1] == "A private letter" and app.bus.snapshot()["state"] == "idle"
    talk(app, scene)
    assert "private" not in log_text() and not any("private" in str(t) for t in history.recent(50))
    assert not any("private" in a for a in app.brain.asked)


# ---- "read this to me" --------------------------------------------------------------------------------

@pytest.mark.parametrize("said, yes", [("Read this to me.", 1), ("read this out loud", 1), ("Can you read the selected text aloud, please?", 1),
                                       ("read what I've selected", 1), ("read this email to me", 1), ("read it to me", 0), ("read that", 0), ("read this book for school", 0),
                                       ("read my email", 0), ("I read this", 0), ("read this and summarise it", 0)])
def test_asking_to_read_out(said, yes):
    assert console.read_out(said) is bool(yes)


def test_whats_selected_is_read_out_and_claude_isnt_sent_it(chronos, monkeypatch):              # noqa: F811
    app, said = chronos, []
    monkeypatch.setattr(shown, "selected", lambda: shown.Shown(where="word \u201cLease\u201d", text="The rent is 640 pounds. It's due on the first."))

    async def scene():
        say = app.mouth.say
        monkeypatch.setattr(app.mouth, "say", lambda t, **k: (said.append(t), say(t, **k)))
        app._from_thread("typed", "read this to me")
        await until(lambda: len(said) >= 2)
        assert said[-2:] == ["The rent is 640 pounds.", "It's due on the first."]
        await until(lambda: not app.mouth.speaking)
        assert app.brain.asked == []
        app._from_thread("typed", "thanks")
        await until(lambda: app.brain.asked)
        assert "read out the 10 words" in app.brain.asked[0] and "640" not in app.brain.asked[0]
    talk(app, scene)
    assert not any("640" in str(t) for t in history.recent(50))


def test_nothing_selected_is_for_claude(chronos, monkeypatch):              # noqa: F811
    monkeypatch.setattr(shown, "selected", lambda: None)

    async def scene():
        chronos._from_thread("typed", "read this to me")
        await until(lambda: chronos.brain.asked)
    talk(chronos, scene)


def test_long_writing_in_pieces():
    text = "Dr. Smith wrote 3.5 pages.\nA heading\n\n" + "one two three, " * 60 + "end. " + "x" * 900
    out = aloud(text)
    assert out[:2] == ["Dr. Smith wrote 3.5 pages.", "A heading"] and max(map(len, out)) <= 400
    assert "".join("".join(out).split()) == "".join(text.split())
    assert aloud("...") == [] and aloud("") == []


# ---- "copy that" --------------------------------------------------------------------------------------

@pytest.mark.parametrize("said, yes", [("Copy that.", 1), ("copy that to my clipboard", 1), ("put it on the clipboard please", 1), ("copy your answer", 1),
                                       ("copy this", 0), ("copy that file to the desktop", 0), ("copy it to my documents", 0)])
def test_asking_to_copy(said, yes):
    assert console.copy_that(said) is bool(yes)


def test_the_newest_of_the_answer_and_the_card(chronos, monkeypatch):              # noqa: F811
    app, got = chronos, []
    monkeypatch.setattr(computer, "copy", got.append)

    async def scene():
        app._from_thread("typed", "hello")
        await until(lambda: app.last_said[1])
        app._from_thread("typed", "copy that")
        await until(lambda: len(got) == 1)
        app.bus.card("List", "**milk**", rich=True)
        app._from_thread("typed", "copy that")
        await until(lambda: len(got) == 2)
        app.bus.card("Prices", "**Now**\n\n| Item | Cost |\n|---|--:|\n| Milk | $1 |", rich=True)
        app._from_thread("typed", "copy that")
        await until(lambda: len(got) == 3)
        app.last_said = (time.time() + 1, "Dictated words")
        app._from_thread("typed", "copy it")
        await until(lambda: len(got) == 4)
        assert len(app.brain.asked) == 1
    talk(app, scene)
    assert got == ["Hello there. All systems steady. Third thought.", "milk", "Now\n\nItem\tCost\nMilk\t$1", "Dictated words"]


def test_a_table_is_copied_as_cells():
    assert to_paste("a | b\n\n| Item | Cost |\n|:---|--:|\n| x \\| y | 2 |\n| z |  |\n\nc | d") == "a | b\n\nItem\tCost\nx | y\t2\nz\t\n\nc | d"
    for same in ("", "a\n---\nb | c", "one\ntwo", "|---|"):
        assert to_paste(same) == same


@pytest.mark.parametrize("said, yes", [("Write a polite reply to Sam and copy it to my clipboard.", 1), ("put the dentist's address on my clipboard, please", 1),
                                       ("translate this and put it on the clipboard for me", 1), ("what's on my clipboard?", 0),
                                       ("don't copy it to my clipboard", 0), ("did you copy it to my clipboard", 0), ("copy the file to my desktop", 0)])
def test_asking_for_something_copied(said, yes):
    assert console.copy_after(said) is bool(yes)


def test_what_you_asked_for_is_copied_when_its_done(chronos, monkeypatch):              # noqa: F811
    app, got = chronos, []
    monkeypatch.setattr(computer, "copy", got.append)
    monkeypatch.setattr(computer, "WINDOWS", True)

    async def ask(text):
        app.brain.asked.append(text)
        if "address" in text:
            app.bus.card("Address", "12 Mill Lane")
            yield "say", "It's on screen."
        elif "story" in text:
            yield "say", "Once"
            await asyncio.sleep(60)
        yield "done", None
    app.brain.ask = ask

    async def scene():
        app._from_thread("typed", "put the address on my clipboard")
        await until(lambda: got)
        assert "Use no command for it" in app.brain.asked[0]
        app._from_thread("typed", "tell me a story and put it on my clipboard")
        await until(lambda: app._turn_running() and len(app.brain.asked) == 2)
        app._from_thread("typed", "stop")                                   # half a story isn't what you asked for
        await until(lambda: not app._turn_running())
        app._from_thread("typed", "what's the address?")
        await until(lambda: len(app.brain.asked) == 3 and not app._turn_running())
    talk(app, scene)
    assert got == ["12 Mill Lane"]


def test_with_nothing_to_copy_claude_gets_it(chronos, monkeypatch):              # noqa: F811
    async def scene():
        chronos._from_thread("typed", "copy that")
        await until(lambda: chronos.brain.asked)
    talk(chronos, scene)
