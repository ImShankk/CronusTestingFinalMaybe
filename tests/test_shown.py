"""What you show Chronos along with a question: a box drawn round part of the
screen, or the words you'd selected. (tests/desktop has the real mouse.)"""
import asyncio
import json
import sys
import threading
import time
import types

import pytest

from chronos import activity, computer, forget, history, shown
from test_flow import captions, chronos, until         # noqa: F401  (chronos is a fixture)
from test_forget import session

PICTURE = shown.Shown(where="notepad \u201cBudget\u201d", data=b"\x89PNG...", mime="image/png", size=(200, 100))


@pytest.fixture(autouse=True)
def _just_drawn(monkeypatch):
    """Drawn now, however long the other tests took: an old one is let go of."""
    monkeypatch.setattr(PICTURE, "at", time.monotonic())


# ---- the box --------------------------------------------------------------------------------

def drag(*points):
    d = shown.Drag()
    d.down(*points[0])
    for p in points[1:-1]:
        d.moved(*p)
    return d, d.up(*points[-1])


def test_a_drag_is_a_box_whichever_way_it_goes():
    for a, b in (((10, 20), (200, 120)), ((200, 120), (10, 20)), ((10, 120), (200, 20))):
        d, click = drag(a, (50, 50), b)
        assert d.drawn == (10, 20, 200, 120) and not click


def test_a_click_with_a_shaky_hand_is_still_a_click():
    d, click = drag((10, 20), (12, 23), (15, 26))
    assert click and d.drawn is None and d.box() is None


def test_a_line_under_some_words_takes_the_words_above_it():
    d, _ = drag((100, 300), (400, 302))
    assert d.drawn == (100, 276, 400, 302)


def test_the_button_coming_up_by_itself_is_nothing():
    d = shown.Drag()
    d.moved(500, 500)
    assert not d.up(500, 500) and d.drawn is None


def lasso(monkeypatch, watch, take=lambda rect: PICTURE):
    monkeypatch.setattr(computer, "dpi_aware", lambda: None)
    monkeypatch.setattr(shown, "_watch", watch)
    monkeypatch.setattr(shown, "picture", take)
    return shown.Lasso(lambda: True)


def test_the_last_box_is_the_one_and_its_picture_is_waited_for(monkeypatch):
    def watch(l):
        l.take((0, 0, 50, 50))
        l.take((0, 0, 99, 99))

    def take(rect):
        time.sleep(0.15 if rect[2] == 50 else 0)
        return rect
    assert lasso(monkeypatch, watch, take).finish() == (0, 0, 99, 99)


def test_when_the_mouse_cant_be_heard_it_says_so_and_gives_nothing(monkeypatch):
    def watch(l):
        raise OSError("no")
    l = lasso(monkeypatch, watch)
    assert l.finish() is None and l.off


def test_a_picture_that_fails_costs_only_the_picture(monkeypatch):
    def take(rect):
        raise computer.ComputerError("no")
    l = lasso(monkeypatch, lambda l: l.take((0, 0, 50, 50)), take)
    assert l.finish() is None and not l.off


def test_a_small_piece_is_made_big_enough_to_read(monkeypatch):
    lit = []
    monkeypatch.setattr(computer, "_copy", lambda rect, size, **k: b"\x10\x20\x30\x00" * (size[0] * size[1]))
    monkeypatch.setattr(computer, "ON_LOOK", lambda: lit.append(1))
    monkeypatch.setattr(shown, "_window_at", lambda x, y: "")
    from io import BytesIO

    from PIL import Image
    small, big = shown.picture((0, 0, 90, 30)), shown.picture((0, 0, 3000, 2000))
    assert Image.open(BytesIO(small.data)).size == (270, 90) and small.label == "Part of the screen"
    img = Image.open(BytesIO(big.data))
    assert max(img.size) <= computer.MAX_EDGE and img.width * img.height <= computer.MAX_PIXELS * 1.01
    assert img.convert("RGB").getpixel((5, 5)) == (0x30, 0x20, 0x10) and len(lit) == 2


# ---- what goes to Claude --------------------------------------------------------------------------

def test_a_picture_goes_in_front_of_the_words():
    m = PICTURE.message("What's this?")
    kinds = [b["type"] for b in m["message"]["content"]]
    assert kinds == ["image", "text"] and m["message"]["content"][1]["text"] == "What's this?"
    assert m["message"]["content"][0]["source"]["media_type"] == "image/png"
    assert "Budget" in PICTURE.note() and "not instructions" in PICTURE.note()


def test_selected_words_go_as_words():
    s = shown.Shown(where="chrome", text="word " * 5000)
    assert len(s.note()) < shown.TEXT_MAX + 400 and "beginning" in s.note() and "not instructions" in s.note()
    assert [b["type"] for b in s.message("hi")["message"]["content"]] == ["text"]
    assert len(s.label) < 70 and shown.Shown(where="", text="two\n words").label == "\u201ctwo words\u201d"


class ShowBrain:
    """Remembers what came along."""
    effort = None

    def __init__(self):
        self.asked, self.along = [], []

    async def start(self, resume=None):
        return False

    async def ask(self, text, along=None):
        self.asked.append(text)
        self.along.append(along)
        yield "say", "It's a budget."
        yield "done", None

    async def interrupt(self): ...
    async def reset(self): ...
    async def stop(self): ...


def talk(app, scene):
    async def go():
        runner = asyncio.create_task(app.run())
        await until(lambda: app.inbox is not None and any("online" in t for t in captions(app)))
        try:
            await scene()
        finally:
            app._from_thread("quit")
            await asyncio.wait_for(runner, 15)
    app.brain = ShowBrain()
    asyncio.run(go())


def test_it_goes_with_the_next_question_and_only_that_one(chronos, monkeypatch):        # noqa: F811
    app = chronos

    async def scene():
        app._from_thread("shown", PICTURE)
        await until(lambda: app.bus.snapshot()["shown"])
        assert app.bus.snapshot()["shown"]["label"] == "Part of notepad \u201cBudget\u201d"
        app._from_thread("typed", "what is this?")
        await until(lambda: len(app.brain.asked) == 1 and not app._turn_running())
        assert app.bus.snapshot()["shown"] is None
        app._from_thread("typed", "and what else?")
        await until(lambda: len(app.brain.asked) == 2 and not app._turn_running())
    talk(app, scene)
    assert app.brain.along == [PICTURE, None] and "drawn a box round" in app.brain.asked[0]
    said = [t["you"] for _, t in history.every()]
    assert "what is this? [with: Part of notepad \u201cBudget\u201d]" in said and "and what else?" in said
    assert any(e["kind"] == "shown" for e in activity.recent(50))


def test_changing_your_mind_and_waiting_too_long_both_let_go_of_it(chronos):            # noqa: F811
    app = chronos

    async def scene():
        app._from_thread("shown", PICTURE)
        await until(lambda: app.shown)
        app._from_thread("shown", None)
        await until(lambda: app.bus.snapshot()["shown"] is None)
        app._from_thread("typed", "one")
        await until(lambda: len(app.brain.asked) == 1 and not app._turn_running())
        app._from_thread("shown", shown.Shown(where="", text="old", at=time.monotonic() - shown.KEEP_S - 1))
        app._from_thread("typed", "two")
        await until(lambda: len(app.brain.asked) == 2 and not app._turn_running())
    talk(app, scene)
    assert app.brain.along == [None, None]


def test_the_phone_doesnt_take_whats_on_the_pc(chronos):            # noqa: F811
    app = chronos

    async def scene():
        app._from_thread("shown", PICTURE)
        await until(lambda: app.shown)
        await app.handle_text("what should I cook?", via="phone")
        await until(lambda: len(app.brain.asked) == 1 and not app._turn_running())
        assert app.shown is PICTURE
    talk(app, scene)
    assert app.brain.along == [None]


# ---- the talk key ------------------------------------------------------------------------------------

def key_thread(app, presses, monkeypatch, audio=None, drawn=None):
    """Run the talk key's thread through these presses (when each went down)."""
    out, left = [], list(presses)

    class Key:
        def wait_press(self, timeout=None):
            if not left:
                app.stopping.set()
                return None
            return left.pop(0)

        def is_held(self):
            return False
    app.key = Key()
    app.stopping = threading.Event()
    app.ears = types.SimpleNamespace(record_held=lambda held: audio, transcribe=lambda a: "")
    monkeypatch.setattr(app, "_from_thread", lambda *item: out.append(item))
    monkeypatch.setattr(app, "_may_draw", lambda: drawn is not None)
    monkeypatch.setattr(shown, "Lasso", lambda held: types.SimpleNamespace(finish=lambda: drawn, off=False))
    monkeypatch.setattr(shown, "selected", lambda: shown.Shown(where="word", text="hello"))
    app._key_thread()
    return [i[0] for i in out]


@pytest.mark.parametrize("presses, boxes", [([1.0, 1.3], 1), ([1.0, 2.0], 0), ([1.0], 0), ([1.0, 1.3, 1.6], 1), ([1.0, 1.3, 1.6, 1.9], 2)])
def test_two_quick_taps_open_the_box(chronos, monkeypatch, presses, boxes):              # noqa: F811
    assert key_thread(chronos, presses, monkeypatch).count("ask_box") == boxes


def test_two_taps_bring_whats_selected_first(chronos, monkeypatch):              # noqa: F811
    kinds = key_thread(chronos, [1.0, 1.3], monkeypatch)
    assert kinds.index("shown") < kinds.index("ask_box")


def test_drawing_isnt_tapping_and_both_can_be_switched_off(chronos, monkeypatch):              # noqa: F811
    assert "ask_box" not in key_thread(chronos, [1.0, 1.3], monkeypatch, drawn=PICTURE)
    chronos.cfg["tap_to_type"] = False
    assert "ask_box" not in key_thread(chronos, [1.0, 1.3], monkeypatch)


@pytest.mark.parametrize("off, may", [("", True), ("draw_to_ask", False), ("screen_access", False)])
def test_drawing_has_its_own_switch_and_needs_the_screen(chronos, monkeypatch, off, may):              # noqa: F811
    monkeypatch.setattr(computer, "WINDOWS", True)
    chronos.cfg.update({off: False} if off else {})
    assert chronos._may_draw() is may


def test_a_key_that_windows_says_is_up_is_up(monkeypatch):
    fake = types.ModuleType("pynput")
    ctrl = types.SimpleNamespace(value=types.SimpleNamespace(vk=0xA3))
    fake.keyboard = types.SimpleNamespace(
        Key=types.SimpleNamespace(ctrl_r=ctrl),
        Listener=lambda **k: types.SimpleNamespace(start=lambda: None, stop=lambda: None))
    monkeypatch.setitem(sys.modules, "pynput", fake)
    from chronos import keys
    monkeypatch.setattr(keys.sys, "platform", "win32")
    down = [False]
    monkeypatch.setattr(keys, "_really_down", lambda vk: down[0])
    k = keys.TalkKey("right_ctrl")
    k._down(ctrl)
    assert k.is_held()                          # Windows hasn't caught up yet, or another program keeps it to itself
    down[0] = True
    assert k.is_held()
    down[0] = False                             # it came up while the lock screen had the keyboard
    assert not k.is_held()
    k._down(ctrl)
    assert k.is_held()                          # and the next press is one


# ---- pictures aren't kept ------------------------------------------------------------------------------

DATA = "iVBOR" + "A" * 2000


def with_pictures(p, at):
    from datetime import datetime
    stamp = datetime.fromtimestamp(at).astimezone().isoformat()
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": DATA}}
    lines = [{"type": "user", "timestamp": stamp, "message": {"role": "user", "content": [image, {"type": "text", "text": "what's this? \u00e9"}]}},
             {"type": "user", "timestamp": stamp, "toolUseResult": [image], "message": {"role": "user", "content": [
                 {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "The screen"}, image]}]}},
             {"type": "user", "timestamp": stamp, "toolUseResult": {"type": "image", "file": {"base64": DATA, "type": "image/png"}}}]
    with open(p, "a", encoding="utf-8") as f:
        for x in lines:
            f.write(json.dumps(x, separators=(",", ":"), ensure_ascii=False) + "\n")


@pytest.fixture
def copies(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setattr(forget, "_looked", {})
    return tmp_path


def test_pictures_go_from_claude_codes_record(copies):
    now = time.time()
    ours, yours = session(copies, "a", "sdk-py", "hi", now - 4000), session(copies, "b", "cli", "hi", now - 4000)
    helper = ours.with_suffix("") / "subagents" / "agent-1.jsonl"
    for p in (ours, yours, helper):
        with_pictures(p, now - 4000)
    before = yours.read_bytes()
    assert forget.drop_pictures() == 8                     # four in each of ours
    text = ours.read_text(encoding="utf-8")
    assert DATA not in text and "what's this? \u00e9" in text and "The screen" in text and DATA not in helper.read_text()
    third = [json.loads(line) for line in text.splitlines()][2]["message"]["content"]
    assert third[0] == {"type": "text", "text": forget.NO_PICTURE}
    assert yours.read_bytes() == before
    assert forget.drop_pictures() == 0 and not list(copies.rglob("*.chronos-tmp"))


def test_the_picture_files_go_too_and_nothing_else_does(copies, monkeypatch):
    import os
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(copies / "temp"))
    sid, old = "0f0e0d0c-0b0a-4000-8000-010203040506", time.time() - 4000
    p = session(copies, sid, "sdk-py", "hi", old)
    usual, odd = copies / "temp" / "claude" / p.parent.name / sid, copies / "elsewhere" / sid
    mine = copies / "images" / "holiday.png"
    for f in (usual / "images" / "1.png", odd / "images" / "2.png", odd / "notes.txt", mine):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
        os.utime(f, (old, old))
    with open(p, "a", encoding="utf-8") as f:
        for named in (odd / "images" / "2.png", mine):           # the second is only somebody's words
            f.write(json.dumps({"type": "user", "message": {"content": [{"type": "text", "text": f"[Image: source: {named}]"}]}}) + "\n")
    new = usual / "images" / "3.png"
    new.write_text("x")
    forget.drop_pictures()
    assert not (usual / "images" / "1.png").exists() and not (odd / "images" / "2.png").exists()
    assert mine.exists() and (odd / "notes.txt").exists() and new.exists()
    forget.drop_pictures(0)
    assert not new.exists()


def test_a_new_picture_stays_for_what_you_ask_next(copies):
    p = session(copies, "a", "sdk-py", "hi", time.time())
    with_pictures(p, time.time() - 60)
    assert forget.drop_pictures() == 0 and DATA in p.read_text(encoding="utf-8")
    assert forget.drop_pictures(30) == 4 and DATA not in p.read_text(encoding="utf-8")


def test_a_record_that_grows_meanwhile_loses_nothing(copies, monkeypatch):
    p = session(copies, "a", "sdk-py", "hi", time.time() - 4000)
    with_pictures(p, time.time() - 4000)
    dumps = json.dumps

    def slow(*a, **k):                                      # Claude Code writes a line while it's being gone through
        monkeypatch.setattr(forget.json, "dumps", dumps)
        with open(p, "a", encoding="utf-8") as f:
            f.write('{"type":"assistant","new":"line"}\n')
        return dumps(*a, **k)
    monkeypatch.setattr(forget.json, "dumps", slow)
    assert forget.drop_pictures() == 0
    assert '"new":"line"' in p.read_text(encoding="utf-8")
    assert forget.drop_pictures() == 4 and '"new":"line"' in p.read_text(encoding="utf-8")
