"""Reading and using a real window, on a real Windows desktop.

It opens windows and presses buttons in them, so an ordinary `pytest` run
skips it. GitHub runs it on a spare machine (.github/workflows/tests.yml). To
run it here: set CHRONOS_REAL_DESKTOP=1 and keep your hands off for a minute.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

if sys.platform != "win32" or not os.environ.get("CHRONOS_REAL_DESKTOP"):
    pytest.skip("opens real windows (set CHRONOS_REAL_DESKTOP=1)", allow_module_level=True)

from chronos import computer, controls
from chronos.computer import ComputerError

TITLE = "Chronos test window"


def wait(found, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = found()
        if got:
            return got
        time.sleep(0.2)
    raise AssertionError("waited too long")


def busy(go):
    """A program that has only just opened may not answer yet."""
    try:
        return go()
    except ComputerError as e:
        if "isn't responding" not in str(e):
            raise
        print(e)


def titled(words):
    return next((w for w in computer.list_windows() if words in w.title), None)


@pytest.fixture
def form(tmp_path):
    """The throwaway window, and what's happened in it."""
    log = tmp_path / "form.log"
    p = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                          str(Path(__file__).with_name("window.ps1")), "-Log", str(log)])
    try:
        wait(lambda: log.exists() and titled(TITLE), 60)
        yield lambda: log.read_text(encoding="utf-8-sig")
    finally:
        p.kill()
        p.wait()


def number(said, name, kind=""):
    line = next(l for l in said.splitlines() if l.startswith("[") and f"{kind} \u201c{name}\u201d" in l)
    return int(line[1:].split("]")[0])


def step(said, name, do="press", kind="", **k):
    return {"item": number(said, name, kind), "name": name, "do": do, **k}


def test_the_whole_form_by_name(form):
    said = controls.read(TITLE)
    print(said)
    for part in ("field \u201cFull name\u201d", "tick box \u201cSend me updates\u201d (not ticked)", "button \u201cSave\u201d",
                 "drop-down \u201cCountry\u201d", "list item \u201cGreen\u201d", "\u201cLocked\u201d (greyed out)"):
        assert part in said, part
    assert "hunter2" not in said and "a password: never read" in said
    t = time.monotonic()
    out = controls.act(TITLE, [step(said, "Full name", "fill", text="Ada \u201cL\u201d Lovelace \u00e9"),
                               step(said, "Send me updates", "tick"), step(said, "Country", "choose", text="Nepal"),
                               step(said, "Green", "choose"), step(said, "Save")])
    print(f"{time.monotonic() - t:.1f}s", out)
    saved = wait(lambda: next((l for l in form().splitlines() if l.startswith("Saved")), ""), 5)
    assert "Ada \u201cL\u201d Lovelace \u00e9" in saved and "True" in saved and "Nepal" in saved and "Green" in saved
    assert "What's different now" in out and "Saved Ada" in out
    assert "DELETED" not in form()


def test_what_must_not_happen_doesnt(form):
    said = controls.read(TITLE)
    for steps, why in (([step(said, "Password", "fill", text="x")], "password field"),
                       ([{"item": number(said, "Delete everything"), "name": "Save", "do": "press"}], "not \u201cSave\u201d"),
                       ([step(said, "Locked")], "greyed out"),
                       ([step(said, "Country", "choose", text="Atlantis")], "no \u201cAtlantis\u201d")):
        with pytest.raises(ComputerError, match=why) as e:
            controls.act(TITLE, steps)
        print(e.value)
    assert "DELETED" not in form() and "Saved" not in form()


def test_words_only_painted_on_are_read_and_clicked(form):
    said = controls.read(TITLE, from_picture=True)
    print(said)
    assert "words \u201cInvoice total 4729 dollars\u201d" in said and "words \u201cFull name\u201d" not in said
    out = controls.act(TITLE, [step(said, "Start the engine", kind="words")])
    print(out)
    assert "gone: words" not in out
    assert "painted click" in wait(lambda: "painted click" in form() and form(), 5)
    assert "DELETED" not in form()


def test_a_window_that_moved_is_still_right_and_a_closed_one_is_noticed(form):
    said = controls.read(TITLE)
    w = titled(TITLE)
    computer.user32.SetWindowPos(w.hwnd, 0, 300, 150, 0, 0, 0x1 | 0x4)
    controls.act(TITLE, [step(said, "Save")])
    assert wait(lambda: "Saved" in form(), 5)
    save = {"window": TITLE, "steps": [step(said, "Save")]}
    computer.window_action(TITLE, "close")
    wait(lambda: not titled(TITLE), 10)
    assert "No open window" in controls.check(save)


def test_a_window_that_hangs_doesnt_hold_anything_up(form, monkeypatch):
    """The window's program is frozen: everything asked of it must come back
    with an error, and other windows must still work."""
    import ctypes
    w = titled(TITLE)
    k = ctypes.WinDLL("kernel32")
    h = k.OpenProcess(0x0800, False, w.pid)             # suspend and resume only
    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtSuspendProcess(ctypes.c_void_p(h))
    try:
        t = time.monotonic()
        with pytest.raises(ComputerError) as e:
            controls.read(TITLE)
        print(e.value)
        took = time.monotonic() - t
        print(f"{took:.1f}s")
        assert took < 10 and "frozen" in str(e.value)
        for action in ("focus", "maximize", "left"):
            with pytest.raises(ComputerError, match="frozen"):
                computer.window_action(TITLE, action)
        text, data, _ = computer.look(TITLE)              # a picture still works: it's taken from the screen
        assert len(data) > 1000 and "taken from the screen" in text
        print(f"{time.monotonic() - t:.1f}s with the rest")
    finally:
        ntdll.NtResumeProcess(ctypes.c_void_p(h))
        k.CloseHandle(ctypes.c_void_p(h))
    assert "Save" in wait(lambda: _try(lambda: controls.read(TITLE)), 30)
    with pytest.raises(ComputerError, match="isn't answering"):       # and if one does hold the helper up,
        controls._on_helper(time.sleep, 3, limit=0.1)
    assert "Save" in controls.read(TITLE, from_picture=True)          # a fresh one carries on


def _parts(e):
    yield e
    for k in e.kids:
        yield from _parts(k)


def _try(fn):
    try:
        return fn()
    except ComputerError:
        return None


def test_notepad_reads_fills_and_types(tmp_path):
    note = tmp_path / "chronos note.txt"
    note.write_text("first line\nsecond line", encoding="utf-8")
    p = subprocess.Popen(["notepad.exe", str(note)])
    try:
        w = wait(lambda: titled("chronos note"), 30)
        said = controls.read("chronos note")
        print(said)
        assert "first line" in said and "second line" in said
        computer.type_text("chronos note", "typed ")
        assert "typed first line" in controls.read("chronos note")
        print(controls.act("chronos note", [step(said, "File")]))        # a menu opens
        computer.press_keys("chronos note", "escape escape")
        assert computer.is_own(w) is False
    finally:
        p.kill()


def test_a_box_in_front_comes_first(form):
    said, t = controls.read(TITLE), time.monotonic()
    out = controls.act(TITLE, [step(said, "Rename...")])
    print(f"{time.monotonic() - t:.1f} s:", out)
    assert time.monotonic() - t < 4                      # it doesn't wait for the box to be answered
    assert "a box opened in front of the rest: \u201cRename it\u201d" in out
    said = controls.read(TITLE)
    print(said)
    assert "A box is open in front, \u201cRename it\u201d" in said and "has to be dealt with" in said
    lines = [x for x in said.splitlines() if "button \u201cSave\u201d" in x]
    assert len(lines) == 2 and said.index(lines[0]) < said.index("behind it") < said.index(lines[1])
    with pytest.raises(computer.ComputerError, match="behind the box"):
        controls.act(TITLE, [{"item": int(lines[1][1:].split("]")[0]), "name": "Save", "do": "press"}])
    out = controls.act(TITLE, [step(said, "New name", "fill", text="Ada"), step(said, "Save")])
    print(out)
    assert wait(lambda: "renamed to Ada" in form(), 5) and "Saved" not in form() and "box \u201cRename it\u201d closed" in out


def test_a_box_that_doesnt_describe_itself_is_read_off_its_picture(form, monkeypatch):
    out = controls.act(TITLE, [step(controls.read(TITLE), "Rename...")])
    assert "a box opened in front" in out

    def tree(hwnd):
        raise computer.ComputerError("Windows couldn't describe that app just now (0x8001010d).")
    monkeypatch.setattr(controls, "_tree", tree)
    said = controls.read(TITLE)
    print(said)
    assert "A box is open in front, \u201cRename it\u201d" in said and "words \u201cSave\u201d" in said
    assert "Delete everything" not in said               # only the box: nothing behind it can be used
    out = controls.act(TITLE, [{"item": int(next(x for x in said.splitlines() if "words \u201cSave\u201d" in x)[1:].split("]")[0]),
                                "name": "Save", "do": "press"}])
    print(out)
    assert wait(lambda: "renamed to" in form(), 5) and "Saved" not in form()


def test_a_box_on_a_web_page_comes_first(tmp_path):
    page = tmp_path / "box.html"
    page.write_text("<title>Box page</title><button onclick=\"document.title='Wrong one'\">Save</button><p>Under it.</p>"
                    "<div role=dialog aria-modal=true aria-label='Leave without saving?' style='position:fixed;top:120px;left:80px;"
                    "width:300px;height:160px;background:#eee'><button onclick=\"document.title='Right one'\">Save</button></div>",
                    encoding="utf-8")
    p = edge(page, tmp_path)
    try:
        wait(lambda: titled("Box page"), 60)
        said = wait(lambda: (s := controls.read("Box page")) and "Under it." in s and s, 20)
        print(said)
        assert "A box is open in front, \u201cLeave without saving?\u201d" in said
        controls.act("Box page", [step(said, "Save")])
        assert wait(lambda: titled("Right one"), 10)
    finally:
        shut(p)


def edge(page, tmp_path):
    exe = next(Path(os.environ[v]) / "Microsoft/Edge/Application/msedge.exe" for v in ("ProgramFiles(x86)", "ProgramFiles")
               if (Path(os.environ[v]) / "Microsoft/Edge/Application/msedge.exe").exists())
    return subprocess.Popen([str(exe), f"--user-data-dir={tmp_path / 'profile'}", "--no-first-run", "--new-window",
                             page.as_uri()])


def shut(p):
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)


def test_a_web_page_in_a_browser(tmp_path):
    page = tmp_path / "form.html"
    page.write_text("<title>Form page</title><h1>Sign up</h1><label>City <input id=c></label> "
                    "<label>Secret <input type=password value=hunter2></label><p>Some words to read.</p>"
                    "<button onclick=\"document.title='Sent '+c.value;this.textContent='Sent'\">Send form</button>",
                    encoding="utf-8")
    p = edge(page, tmp_path)
    try:
        wait(lambda: titled("Form page"), 60)
        said = wait(lambda: (s := controls.read("Form page")) and "field \u201cCity\u201d" in s and s, 20)
        print(said)
        assert "Some words to read." in said and "hunter2" not in said
        out = controls.act("Form page", [step(said, "City", "fill", text="Oslo"), step(said, "Send form")])
        print(out)
        assert wait(lambda: titled("Sent Oslo"), 10)
    finally:
        shut(p)


@pytest.mark.parametrize("busy", [0, 0.8])
def test_a_very_long_page_is_read_in_good_time(tmp_path, monkeypatch, busy):
    """On a busy PC the first look is slow, though the browser has only got as far as its own buttons."""
    helper, looks = controls._on_helper, []

    def slow(fn, *a, **k):
        looks.append(time.sleep(0 if looks else busy))
        return helper(fn, *a, **k)
    monkeypatch.setattr(controls, "_on_helper", slow)
    page = tmp_path / "long.html"
    page.write_text("<title>Long page</title>" + "".join(
        f"<p>Row {i} <a href='#{i}'>open {i}</a> <button>Delete {i}</button></p>" for i in range(2500)), encoding="utf-8")
    p = edge(page, tmp_path)
    try:
        wait(lambda: titled("Long page"), 60)
        time.sleep(3)
        t = time.monotonic()
        said = controls.read("Long page")
        print(f"{time.monotonic() - t:.1f}s, {len(said)} letters, {len(looks)} looks")
        assert "\u201cDelete 3\u201d" in said and len(said) < 16_000 and time.monotonic() - t < 15
    finally:
        shut(p)


def test_file_explorer(tmp_path):
    folder = tmp_path / "Chronos explorer test"
    folder.mkdir()
    for n in ("alpha.txt", "beta.pdf"):
        (folder / n).write_text(n)
    subprocess.Popen(["explorer.exe", str(folder)])
    try:
        wait(lambda: titled("Chronos explorer test"), 60)
        said = wait(lambda: (s := busy(lambda: controls.read("Chronos explorer test"))) and "alpha" in s and s, 40)
        print(said)
        line = next(l for l in said.splitlines() if "list item" in l and "beta" in l)
        beta = next(e for e in _parts(controls._tree(titled("Chronos explorer test").hwnd)) if e.type == "ListItem" and "beta" in e.name)
        print([(k.type, k.cls, k.readonly, k.name, k.value, len(k.kids)) for k in beta.kids])
        assert "PDF" in line and "1 KB" in line
        out = controls.act("Chronos explorer test", [step(said, line.split("\u201c")[1].split("\u201d")[0], "choose")])
        print(out)
        assert "selected" in out
    finally:
        computer.window_action("Chronos explorer test", "close")


def test_chronos_leaves_its_own_window_alone(form, monkeypatch):
    said = controls.read(TITLE)
    monkeypatch.setattr(computer, "is_own", lambda w: TITLE in w.title)
    for go in (lambda: controls.act(TITLE, [step(said, "Save")]), lambda: controls.read(TITLE),
               lambda: computer.type_text(TITLE, "yes"), lambda: computer.press_keys(TITLE, "enter")):
        with pytest.raises(ComputerError, match="my own window"):
            go()
    w = titled(TITLE)
    computer.focus(w.hwnd)
    computer.look()
    v = computer._last_view
    l, t, r, b = computer._frame(w.hwnd)
    with pytest.raises(ComputerError, match="my own window"):
        computer.click((l + 60 - v.origin[0]) * v.scale, (t + 200 - v.origin[1]) * v.scale)
    assert "Saved" not in form()


# ---- pointing (pointing.py) ------------------------------------------------------------------------

SEEN = Path(__file__).with_name("seen")


def rings():
    """The see-through windows that are up: [(left, top, right, bottom)]."""
    import ctypes
    from ctypes import wintypes
    out = []

    def each(h, _):
        if computer._class(h) == "ChronosMark" and computer.user32.IsWindowVisible(h):
            r = wintypes.RECT()
            computer.user32.GetWindowRect(h, ctypes.byref(r))
            out.append((r.left, r.top, r.right, r.bottom))
        return True
    computer.user32.EnumWindows(computer.WNDENUMPROC(each), 0)
    return out


def place(name):
    r = next(iter(reversed(controls._readings.values())))
    return next(i for i in r.items if i.name == name).el.now().rect


def snap(name):
    """What a person would see, kept for looking at."""
    from PIL import ImageGrab
    SEEN.mkdir(exist_ok=True)
    img = ImageGrab.grab(all_screens=True, include_layered_windows=True)
    img.save(SEEN / f"{name}.png")
    return img


def pinkish(img, rect):
    """How much of the ring's colour is in this part of the picture."""
    from chronos.pointing import ACCENT
    cut = img.crop(rect).convert("RGB")
    return sum(all(abs(a - b) < 30 for a, b in zip(p, ACCENT)) for p in cut.getdata())


def test_a_ring_on_the_real_screen(form):
    from chronos import pointing
    before = snap("before")
    said = controls.read(TITLE)
    front = computer.user32.GetForegroundWindow
    out = pointing.show(TITLE, [{"item": number(said, "Save"), "name": "Save", "label": "Click Save"}])
    print(out)
    time.sleep(0.5)
    l, t, r, b = place("Save")
    around = (l - 8, t - 8, r + 8, b + 8)
    assert len(rings()) == 1 and rings()[0][0] < l and rings()[0][3] > b
    seen = snap("ring")
    print("pink with it", pinkish(seen, around), "without", pinkish(before, around))
    assert pinkish(seen, around) > 200 and pinkish(before, around) < 20
    inside = (l + 6, t + 6, r - 6, b - 6)
    assert seen.crop(inside).tobytes() == before.crop(inside).tobytes()     # what it's round isn't covered
    assert front() == titled(TITLE).hwnd                       # and it didn't take the keyboard
    # it goes with its window
    computer.user32.SetWindowPos(titled(TITLE).hwnd, 0, 300, 150, 0, 0, 0x1 | 0x4)
    wait(lambda: place("Save")[0] == l + 240 and rings() and rings()[0][0] > l, 5)
    # clicks go straight through, to the button
    l, t, r, b = place("Save")
    computer.click_point(titled(TITLE), (l + r) // 2, (t + b) // 2)
    assert wait(lambda: "Saved" in form(), 5)
    wait(lambda: not rings(), 5)
    assert pointing._board.why == "clicked" and not pointing.up()


def test_one_step_at_a_time_on_the_real_screen(form):
    """The person clicks; it answers with what that brought up."""
    import threading

    from chronos import pointing
    said = controls.read(TITLE)
    got = []
    go = lambda *a, **k: got.append(pointing.show(*a, **k))
    t = threading.Thread(target=go, args=(TITLE, [{"item": number(said, "Save"), "name": "Save", "label": "Now click Save"},
                                                  {"item": number(said, "Send me updates"), "name": "Send me updates",
                                                   "label": "You can tick this first"}], True))
    t.start()
    wait(lambda: len(rings()) == 2, 10)
    time.sleep(0.5)
    snap("two steps")
    computer.user32.SetCursorPos(5, 5)
    l, t_, r, b = place("Save")
    computer.click_point(titled(TITLE), (l + r) // 2, (t_ + b) // 2)
    t.join(20)
    print(got)
    assert got and got[0].startswith("They clicked \u201cSave\u201d.") and "Saved" in got[0]
    assert not rings()


def test_the_ring_goes_when_you_do(form):
    from chronos import pointing
    said = controls.read(TITLE)
    save = [{"item": number(said, "Save"), "name": "Save"}]
    pointing.show(TITLE, save)
    computer._key(0x1B)
    computer._key(0x1B, up=True)
    wait(lambda: not pointing.up(), 5)
    assert pointing._board.why == "esc"
    pointing.show(TITLE, save)
    computer.window_action(TITLE, "minimize")
    wait(lambda: not pointing.up(), 5)
    assert pointing._board.why == "closed" and not rings()
    with pytest.raises(ComputerError, match="Look at the screen first|hasn't|window"):
        computer._last_view = None
        pointing.show("", [{"x": 10, "y": 10}])


def test_a_place_in_a_picture_is_marked_and_fits_the_button(form):
    from chronos import pointing
    computer.look(TITLE)
    v = computer._last_view
    l, t, r, b = (controls.read(TITLE), place("Save"))[1]
    x, y = ((l + r) / 2 - v.origin[0]) * v.scale, ((t + b) / 2 - v.origin[1]) * v.scale
    pointing.show("", [{"x": x, "y": y, "label": "This one"}])
    at = pointing._board.marks[0].rect
    print(at, (l, t, r, b))
    assert max(abs(p - q) for p, q in zip(at, (l, t, r, b))) <= 4
    time.sleep(1.5)
    assert pointing.up()                                       # nothing changed there, so it stays
    pointing.clear()
    wait(lambda: not rings(), 5)


# ---- a box drawn with the talk key held, and what's selected (shown.py) ------------------------------------

def mouse(x, y, what=0):
    """The person's mouse: goes there, and presses (2) or lets go of (4) the button."""
    from chronos import shown
    u = computer.user32
    l, t, w, h = (u.GetSystemMetrics(n) for n in (76, 77, 78, 79))
    computer._send([computer.INPUT(type=0, u=computer._INPUTUNION(mi=computer.MOUSEINPUT(
        round((x - l) * 65535 / max(1, w - 1)), round((y - t) * 65535 / max(1, h - 1)), 0, 0x1 | 0x8000 | 0x4000 | what, 0,
        shown.TEST_MARK)))])
    time.sleep(0.03)


def held_down():
    from chronos import shown
    held = [True]
    lasso = shown.Lasso(lambda: held[0])
    time.sleep(0.5)
    return held, lasso


def test_a_box_is_drawn_and_only_that_part_is_taken(form):
    from io import BytesIO

    from PIL import Image
    controls.read(TITLE)
    l, t, r, b = place("Save")
    box = (l - 30, t - 20, r + 40, b + 20)
    mouse(5, 5)
    before = snap("before the box")
    held, lasso = held_down()
    mouse(box[0], box[1])
    mouse(box[0], box[1], 2)
    for i in range(1, 11):
        mouse(box[0] + (box[2] - box[0]) * i // 10, box[1] + (box[3] - box[1]) * i // 10)
    time.sleep(0.2)
    during = snap("drawing a box")
    edge = (box[0] - 6, box[1] - 6, box[2] + 6, box[3] + 6)
    print("pink", pinkish(during, edge))
    assert pinkish(during, edge) > 300
    mouse(box[2], box[3], 4)
    mouse(5, 5)
    time.sleep(0.4)
    assert pinkish(snap("after the box"), edge) < 20                   # it's gone as soon as it's drawn
    held[0] = False
    got = lasso.finish()
    assert got and not lasso.off and TITLE in got.where, got
    w, h = got.size
    assert abs(w - (box[2] - box[0])) <= 2 and abs(h - (box[3] - box[1])) <= 2
    img = Image.open(BytesIO(got.data)).convert("RGB").resize((w, h))
    want = before.crop((box[0], box[1], box[0] + w, box[1] + h)).convert("RGB")
    off = sum(max(abs(a - c) for a, c in zip(p, q)) > 60 for p, q in zip(img.getdata(), want.getdata())) / (w * h)
    print("different", round(off, 3))
    assert off < 0.05
    assert "Saved" not in form() and "DELETED" not in form()             # the window underneath noticed nothing


def test_a_plain_click_with_the_key_held_still_clicks(form):
    controls.read(TITLE)
    l, t, r, b = place("Save")
    held, lasso = held_down()
    mouse((l + r) // 2, (t + b) // 2)
    mouse((l + r) // 2, (t + b) // 2, 2)
    mouse((l + r) // 2 + 2, (t + b) // 2, 4)
    assert wait(lambda: "Saved" in form(), 5)
    held[0] = False
    assert lasso.finish() is None and form().count("Saved") == 1
    mouse((l + r) // 2, (t + b) // 2, 2)                                # and the mouse is the program's again
    mouse((l + r) // 2, (t + b) // 2, 4)
    assert wait(lambda: form().count("Saved") == 2, 5)


def test_letting_go_of_the_key_first_is_fine_too(form):
    controls.read(TITLE)
    l, t, r, b = place("Delete everything")
    held, lasso = held_down()
    mouse(l - 20, t - 10)
    mouse(l - 20, t - 10, 2)
    mouse((l + r) // 2, (t + b) // 2)
    held[0] = False
    time.sleep(0.4)
    mouse((l + r) // 2, (t + b) // 2, 4)
    got = lasso.finish()
    time.sleep(0.3)
    assert got and got.data and "DELETED" not in form()


def _what_the_field_says():
    auto, U = controls._automation()
    e = auto.GetFocusedElement()
    text = e.GetCurrentPattern(U.UIA_TextPatternId)
    return {"name": e.CurrentName, "class": e.CurrentClassName, "hwnd": e.CurrentNativeWindowHandle, "text pattern": bool(text),
            "asked itself": controls._picked_in_field(e.CurrentNativeWindowHandle)}


def test_the_selected_words_and_never_a_password(form):
    said = controls.read(TITLE)
    controls.act(TITLE, [step(said, "Full name", "fill", text="Ada Lovelace")])
    l, t, r, b = place("Full name")
    computer.click_point(titled(TITLE), l + 20, (t + b) // 2)
    assert controls.selection() == ("", "")                               # the cursor is there, and nothing's selected
    computer.press_keys(TITLE, "ctrl+a")
    time.sleep(0.3)
    words, where = controls.selection()
    if not words:                                                         # say why in the log
        print("NOTHING SELECTED:", controls._on_helper(_what_the_field_says))
    assert words == "Ada Lovelace" and TITLE in where
    assert "have this selected in it: \u201cAda Lovelace\u201d" in controls.read(TITLE)
    l, t, r, b = place("Password")
    computer.click_point(titled(TITLE), l + 20, (t + b) // 2)
    computer.press_keys(TITLE, "ctrl+a")
    time.sleep(0.3)
    assert controls.selection() == ("", "") and "hunter2" not in controls.read(TITLE)


# ---- typed where the cursor is, with the real keys (keys.py, dictate.py), and the clipboard ------------------

R_CTRL, L_SHIFT = 0xA3, 0xA0


def key(vk, up=False):
    computer._key(vk, up=up, extended=vk == R_CTRL)
    time.sleep(0.05)


def test_what_you_say_is_typed_where_the_cursor_is(form):
    from chronos import dictate, keys
    said = controls.read(TITLE)
    l, t, r, b = place("Full name")
    computer.click_point(titled(TITLE), l + 20, (t + b) // 2)
    talk, d = keys.TalkKey("right_ctrl"), dictate.Dictation()
    time.sleep(0.5)
    try:
        for words in ("Dear Sam, thank you \u2014 it\u2019s caf\u00e9 time \U0001f600.", "See you at 5!"):
            key(L_SHIFT)
            key(R_CTRL)
            assert talk.wait_press(2) and talk.is_held() and talk.shifted
            key(L_SHIFT, up=True)
            assert talk.shifted and talk.is_held()
            with pytest.raises(ComputerError, match="held down"):               # letters would be shortcuts
                d.write(dictate.front(), words, talk.other_at)
            key(R_CTRL, up=True)
            assert not talk.is_held()
            w = dictate.front()
            assert w and TITLE in w.title
            d.write(w, words, talk.other_at)
            time.sleep(0.3)
        key(R_CTRL)
        key(0x54)                                                              # ctrl+shift+t is somebody's shortcut
        key(0x54, up=True)
        key(R_CTRL, up=True)
        assert talk.wait_press(2) and not talk.shifted
    finally:
        for vk in (R_CTRL, L_SHIFT):
            key(vk, up=True)
        talk.stop()
    controls.act(TITLE, [step(said, "Save")])
    saved = wait(lambda: next((x for x in form().splitlines() if x.startswith("Saved")), ""), 5)
    print(saved)
    assert "Saved Dear Sam, thank you \u2014 it\u2019s caf\u00e9 time \U0001f600. See you at 5! / " in saved


def test_a_reminder_for_when_a_window_opens_or_youre_back(form, tmp_path):
    from datetime import datetime, timezone

    from chronos import dictate, presence, reminders, waiting
    store = reminders.ReminderStore(tmp_path / "reminders.json")
    wait_, now = waiting.Waiting(store, tmp_path / "last_seen.txt"), datetime.now(timezone.utc)
    for what in (f"app:{TITLE}", "back"):
        store.add(what, now + waiting.GIVE_UP, now=now, wait_for=what)
    left = lambda: [r.wait_for for r in store.all() if r.wait_for]
    computer.window_action(TITLE, "minimize")
    assert wait(lambda: not waiting.is_it(TITLE, dictate.front()), 5)
    wait_.look(now, 0, dictate.front)
    assert len(left()) == 2
    wait_.look(now, 500, lambda: None)                                          # you've gone...
    computer.window_action(TITLE, "focus")
    assert wait(lambda: waiting.is_it(TITLE, dictate.front()), 5)
    key(0x7E)                                                                   # ...and touch a key (F15: nothing uses it)
    key(0x7E, up=True)
    idle = presence.idle_seconds()
    assert idle is not None and idle < 5
    t = time.perf_counter()
    wait_.look(now, idle, dictate.front)
    print(f"a look takes {(time.perf_counter() - t) * 1000:.0f} ms")
    assert not left()


def test_the_clipboard(form):
    text = "First line\nSecond \u2014 caf\u00e9 \U0001f600"
    for words in ("something from before", text):
        computer.copy(words)
        got = subprocess.run(["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-Clipboard -Raw"],
                             capture_output=True, timeout=60).stdout.decode("utf-8")
        assert got.replace("\r\n", "\n").strip("\n") == words
    said = controls.read(TITLE)
    computer.copy("Pasted words")
    l, t, r, b = place("Full name")
    computer.click_point(titled(TITLE), l + 20, (t + b) // 2)
    computer.press_keys(TITLE, "ctrl+v")
    controls.act(TITLE, [step(said, "Save")])
    assert "Saved Pasted words" in wait(lambda: "Saved" in form() and form(), 5)


ORDINARY = """import ctypes, sys, traceback
from ctypes import wintypes
a, k = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)


class Label(ctypes.Structure):
    _fields_ = [("sid", ctypes.c_void_p), ("attrs", wintypes.DWORD)]


k.GetCurrentProcess.restype = wintypes.HANDLE
a.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
a.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
a.SetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
token, sid = wintypes.HANDLE(), ctypes.c_void_p()
assert a.OpenProcessToken(k.GetCurrentProcess(), 0x88, ctypes.byref(token)), ctypes.get_last_error()
assert a.ConvertStringSidToSidW("S-1-16-8192", ctypes.byref(sid)), ctypes.get_last_error()          # an ordinary program's level
label = Label(sid, 0x20)
assert a.SetTokenInformation(token, 25, ctypes.byref(label), ctypes.sizeof(label) + 12), ctypes.get_last_error()

sys.path.insert(0, sys.argv[1])
from chronos import computer
w = next(w for w in computer.list_windows() if sys.argv[2] in w.title)
print(hex(computer._rank(wintypes.HANDLE(-1))), computer.above_us(w.hwnd))
for go in (lambda: computer.type_text(sys.argv[2], "x"), lambda: computer.press_keys(sys.argv[2], "enter"),
           lambda: computer.click_point(w, int(sys.argv[3]), int(sys.argv[4]))):
    try:
        print("did it", go())
    except computer.ComputerError as e:
        print("no:", e)
"""


def test_an_administrators_window_is_out_of_reach(form, tmp_path):
    """This test runs as administrator here, and so does the window. Ordinary
    programs, as Chronos is, can't type or click in it."""
    controls.read(TITLE)
    l, t, r, b = place("Save")
    assert computer._rank(computer.wintypes.HANDLE(-1)) == 0x3000 and not computer.above_us(titled(TITLE).hwnd)
    script = tmp_path / "ordinary.py"
    script.write_text(ORDINARY, encoding="utf-8")
    p = subprocess.run([sys.executable, str(script), str(Path(__file__).parents[2]), TITLE, str((l + r) // 2), str((t + b) // 2)],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    print(p.stdout, p.stderr)
    said = p.stdout.splitlines()
    assert said[0] == "0x2000 True" and len(said) == 4
    assert all(x.startswith("no: ") and "running as administrator, so Windows doesn't let me type or click in it" in x for x in said[1:])
    assert "Saved" not in form()
