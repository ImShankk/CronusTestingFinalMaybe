"""Showing where something is: the rings, when they go, and waiting for a
click. The screen here is a pretend one (tests/desktop has the real thing)."""
import asyncio
import threading
import time

import pytest

from chronos import approvals, computer, controls, gate, pointing, risk, tasks, tools
from chronos.computer import ComputerError
from chronos.pointing import Mark
from test_controls import Part, pc                    # noqa: F401  (the pretend app)

SCREEN = (0, 0, 1920, 1080)
SLEEP = time.sleep


# ---- what it looks like ----------------------------------------------------------------------

@pytest.mark.parametrize("ring", [(10, 10, 60, 40), (1860, 10, 1910, 40), (10, 1040, 60, 1070), (1860, 1040, 1910, 1070),
                                  (900, 500, 1000, 540), (0, 0, 1920, 1080), (0, 500, 1920, 540)])
def test_the_words_stay_on_the_screen_and_off_what_they_point_at(ring):
    box = pointing.place(ring, (200, 50), SCREEN, [], 9)
    assert box[0] >= 0 and box[1] >= 0 and box[2] <= 1920 and box[3] <= 1080
    if ring != SCREEN:
        assert not pointing._overlap(box, ring)


def test_words_beside_two_things_close_together_cover_neither():
    a, b = (100, 100, 300, 130), (100, 140, 300, 170)
    box = pointing.place(a, (180, 34), SCREEN, [b], 9)
    assert not pointing._overlap(box, a) and not pointing._overlap(box, b)


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.5])
def test_what_is_marked_stays_clear_to_see(scale):
    rect = (400, 300, 520, 340)
    [(img, x, y)] = pointing.draw([Mark(rect, "Click Display", 1)], SCREEN, scale)
    middle = img.getpixel((460 - x, 320 - y))
    edge = img.getpixel((460 - x, 300 - y - round(5 * scale) + 1))
    assert middle[3] == 0 and edge[3] > 200 and edge[:3] == pytest.approx(pointing.ACCENT, abs=30)


def test_a_very_long_label_and_none_at_all_both_draw():
    for m in (Mark((5, 5, 20, 20), "word " * 100), Mark((5, 5, 20, 20)), Mark((5, 5, 6, 6), "x" * 60, 9)):
        assert pointing.draw([m], SCREEN)[0][0].width < 700


# ---- the board ---------------------------------------------------------------------------------------

class Pretend:
    """The screen: what's shown, and what the person does."""
    last = None

    def __init__(self, win):
        Pretend.last = self
        self.win, self.shown, self.did, self.where, self.esc, self.closed = win, None, [], "", False, False
        self.picture = [100] * 64

    def show(self, marks):
        self.shown = [(m.rect, m.label, m.n) for m in marks]

    def tick(self):
        pass

    def clicks(self):
        return [self.did.pop(0) for _ in range(len(self.did))]      # (one that comes in meanwhile is for the next look)

    def escape(self):
        return self.esc

    def shows(self):
        return self.where

    def look(self, rect):
        return list(self.picture)

    def close(self):
        self.closed, self.shown = True, []


@pytest.fixture
def app(pc, monkeypatch):                                      # noqa: F811
    """The pretend app's window has been read, and the screen is pretend too."""
    monkeypatch.setattr(controls.time, "sleep", SLEEP)         # (the pretend app does without: here the waiting is real)
    monkeypatch.setattr(pointing, "Screen", Pretend)
    monkeypatch.setattr(pointing, "FOLLOW_S", 0.02)
    monkeypatch.setattr(pointing, "ELSEWHERE_S", 0.1)
    Pretend.last = None
    pc.save.rect, pc.box.rect = (200, 300, 300, 330), (200, 260, 300, 280)
    controls.read("form")
    yield pc
    pointing.clear()
    if pointing._board:
        assert pointing._board.over.wait(2) and (Pretend.last is None or Pretend.last.closed)


def wait(found, seconds=3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found():
            return True
        time.sleep(0.01)
    return False


def screen():
    """The screen the rings are on. They're put up from a thread of their own, so it may take a moment."""
    assert wait(lambda: Pretend.last and Pretend.last.shown), "no rings were put up"
    return Pretend.last


def number(name):
    return next(i.n for i in controls._readings[7].items if i.name == name)


def thing(name, label="", **k):
    return {"item": number(name), "name": name, "label": label, **k}


def test_a_ring_goes_round_the_part_by_name_and_goes_when_its_clicked(app):
    said = pointing.show("form", [thing("Save", "Click Save")])
    assert "ring round \u201cSave\u201d" in said and pointing.up()
    s = screen()
    assert s.shown == [((200, 300, 300, 330), "Click Save", 0)]
    s.did.append((900, 900))                                   # somewhere else: it stays
    time.sleep(0.1)
    assert pointing.up()
    s.did.append((250, 315))
    assert wait(lambda: not pointing.up()) and pointing._board.why == "clicked" and app.log == []


def test_several_are_numbered_in_order(app):
    pointing.show("form", [thing("Send me updates", "Tick this"), thing("Save", "Then this")])
    assert [(x[1], x[2]) for x in screen().shown] == [("Tick this", 1), ("Then this", 2)]


def test_waiting_ends_with_the_click_and_what_it_brought_up(app):
    waits = []
    pointing.ON_WAIT = waits.append
    try:
        got = []
        t = threading.Thread(target=lambda: got.append(pointing.show("form", [thing("Save")], wait=True)))
        t.start()
        assert wait(lambda: waits == [True])
        app.status.name = "Saved!"
        screen().did.append((201, 301))
        t.join(5)
        assert got and got[0].startswith("They clicked \u201cSave\u201d.") and "Saved!" in got[0]
        assert waits == [True, False] and app.log == []        # it never pressed anything itself
    finally:
        pointing.ON_WAIT = None


def test_done_with_the_keyboard_counts_too(app):
    got = []
    t = threading.Thread(target=lambda: got.append(pointing.show("form", [thing("Send me updates")], wait=True)))
    t.start()
    assert wait(pointing.up)
    app.box.now = lambda: Part("CheckBox", "Send me updates", ticked=True, rect=app.box.rect)
    t.join(5)
    assert got and got[0].startswith("They clicked")


def test_not_clicking_leaves_the_ring_and_it_can_wait_on(app, monkeypatch):
    monkeypatch.setattr(pointing, "WAIT_S", 0.1)
    assert "haven't clicked" in pointing.show("form", [thing("Save")], wait=True) and pointing.up()
    first = screen()
    assert "haven't clicked" in pointing.show("", None, wait=True) and Pretend.last is first
    monkeypatch.setattr(pointing, "WAIT_S", 5)
    threading.Timer(0.1, lambda: first.did.append((250, 315))).start()
    assert pointing.show("", None, wait=True).startswith("They clicked")
    with pytest.raises(ComputerError, match="Nothing is marked"):
        pointing.show("", None, wait=True)


def test_talking_stops_the_wait_but_leaves_the_ring(app):
    threading.Timer(0.1, pointing.release).start()
    assert "started talking" in pointing.show("form", [thing("Save")], wait=True) and pointing.up()


def test_the_ring_follows_its_part_and_hides_while_its_out_of_view(app):
    pointing.show("form", [thing("Save")])
    s = screen()
    app.save.rect = (200, 100, 300, 130)
    assert wait(lambda: s.shown and s.shown[0][0] == (200, 100, 300, 130))
    app.save.offscreen = True
    assert wait(lambda: s.shown == [])
    s.did.append((250, 115))                                   # something else is there now
    time.sleep(0.1)
    assert pointing.up()
    app.save.offscreen = False
    assert wait(lambda: s.shown)
    app.save.gone = True
    assert wait(lambda: not pointing.up()) and pointing._board.why == "gone"


@pytest.mark.parametrize("what, why", [(dict(esc=True), "esc"), (dict(where="closed"), "closed"),
                                       (dict(where="elsewhere"), "left")])
def test_when_the_ring_goes(app, what, why):
    pointing.show("form", [thing("Save")])
    s = screen()
    for k, v in what.items():
        setattr(s, k, v)
    assert wait(lambda: not pointing.up()) and pointing._board.why == why


def test_glancing_at_another_window_doesnt_take_it_away(app, monkeypatch):
    monkeypatch.setattr(pointing, "ELSEWHERE_S", 5)
    pointing.show("form", [thing("Save")])
    s = screen()
    s.where = "elsewhere"
    time.sleep(0.15)
    s.where = ""
    time.sleep(0.1)
    assert pointing.up() and pointing._board._away is None


def test_only_one_set_at_a_time(app):
    pointing.show("form", [thing("Save")])
    first, board = screen(), pointing._board
    pointing.show("form", [thing("Send me updates")])
    assert board.over.wait(2) and first.closed and pointing.up() and wait(lambda: Pretend.last is not first)


def test_what_cant_be_pointed_at_says_why(app):
    for things, why in (([{"item": 999, "name": "Save"}], r"no \[999\]"), ([{**thing("Save"), "name": "Delete"}], "not \u201cDelete\u201d"),
                        ([{"x": 1, "y": 2}], "Look at the screen first"), ([{"label": "?"}], "x has to be a number"),
                        ([thing("Save"), {"x": 1, "y": 2}], "not both"), ([thing("Save")] * 7, "more than 6"),
                        (["Save"], "a list")):
        with pytest.raises(ComputerError, match=why):
            pointing.show("form", things)
    app.save.offscreen = True
    with pytest.raises(ComputerError, match="out of view"):
        pointing.show("form", [thing("Save")])
    app.save.gone = True
    with pytest.raises(ComputerError, match="isn't there any more"):
        pointing.show("form", [thing("Save")])


def test_it_scrolls_to_what_it_points_at_if_the_app_can(app):
    app.save.offscreen = True
    app.save.then = lambda: setattr(app.save, "offscreen", False)
    pointing.show("form", [thing("Save")])
    assert app.log == [("Save", "ScrollIntoView")] and pointing.up()


def test_a_place_in_a_picture(app, monkeypatch):
    """x and y are the picture's; it was shown at half size, and starts at 100, 50."""
    monkeypatch.setattr(computer, "_last_view", computer.View(0.5, (100, 50), (400, 300), None, time.monotonic()))
    monkeypatch.setattr(controls, "at", lambda x, y: (x - 5, y - 5, x + 60, y + 20) if x == 300 else None)
    pointing.show("", [{"x": 100, "y": 50, "label": "Here"}])
    at = lambda rect: wait(lambda: screen().shown[0][0] == rect)          # noqa: E731
    assert at((295, 145, 360, 170))                            # fitted to the button that's there
    pointing.show("", [{"x": 10, "y": 10, "w": 50, "h": 20}])
    assert at((120, 70, 220, 110))
    pointing.show("", [{"x": 200, "y": 100}])
    assert at((478, 228, 522, 272))
    screen().picture = [200] * 64                              # the page scrolled
    assert wait(lambda: not pointing.up()) and pointing._board.why == "changed"


# ---- the rules ---------------------------------------------------------------------------------------------

def test_pointing_is_free_and_reading_what_a_click_brings_up_is_asked_like_reading():
    name = "mcp__chronos__point_at"
    r = risk.classify(name, {"window": "Settings", "things": []}, vault_dir="vault")
    assert r.tier == risk.LOW
    ti = {"window": "Settings", "wait_for_click": True}
    r = risk.classify(name, ti, vault_dir="vault")
    read = risk.classify("mcp__chronos__read_window", {"window": "Settings"}, vault_dir="vault")
    assert r.tier == read.tier == risk.MEDIUM
    assert approvals.kind(name, ti, r) == approvals.kind("mcp__chronos__read_window", {"window": "Settings"}, read)
    assert "read what comes up" in gate.describe(name, ti)[0]


def test_only_the_conversation_points():
    """Nobody's watching for it when a task or a routine runs."""
    r = risk.classify("mcp__chronos__point_at", {}, vault_dir="vault")
    assert tasks.need_for("mcp__chronos__point_at", r) is None
    assert tools.point_at not in tools.TASK_TOOLS + tools.ROUTINE_TOOLS and tools.point_at in tools.ALL_TOOLS


def test_on_the_phone_there_is_no_screen_to_point_at(monkeypatch):
    monkeypatch.setattr(tools, "ORIGIN", {"via": "phone"})
    got = asyncio.run(tools.point_at.handler({"things": [{"item": 1, "name": "x"}]}))
    assert got["is_error"] and "phone" in got["content"][0]["text"]
