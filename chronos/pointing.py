"""Showing you where something is: a ring round it on your screen.

"Where do I turn on dark mode?" is answered with a ring round the switch and
a few words beside it. The marks are little see-through windows: clicks go
straight through them, they never take the keyboard, and other programs'
pictures of the screen don't have them in.

A mark belongs to a part of a window, so it moves when that part moves,
hides when it scrolls out of view, and goes when it's gone, when you go to
another window, press Esc, click what it points at, or simply after a while.

show() can also wait for you to click what it points at, which is how
"walk me through it" works: one step, your click, the next step.

Nothing here presses or changes anything.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from chronos import computer, controls
from chronos.computer import ComputerError
from chronos.log import log

MAX_MARKS = 6
SHOWN_S = 40.0                  # how long marks stay if nothing happens
WAIT_S = 45.0                   # how long one call waits for your click
FOLLOW_S = 0.3                  # how often a part's place is looked up again
ELSEWHERE_S = 0.7               # another window has been in front this long: they aren't wanted any more
CHANGED = 22                    # how different a spot looks (0-255) before it isn't the same thing any more
LABEL_MAX = 60

ACCENT, INK, PAPER, NIGHT = (169, 139, 240), (20, 11, 38), (246, 240, 230), (19, 18, 16)

# app.py sets this: called with True while waiting for a click, so the
# thinking tick stops, and with False after
ON_WAIT = None


@dataclass
class Mark:
    rect: tuple                                     # left, top, right, bottom on the screen
    label: str = ""
    n: int = 0                                      # its number, when there are several
    el: controls.Element | None = None              # the part it belongs to; None: just a spot
    hidden: bool = False                            # scrolled out of view
    look: object = None                             # what a spot looked like when it was marked


# ---- what a mark looks like ---------------------------------------------------------------

def _font(px: int, bold: bool = False):
    from PIL import ImageFont
    for name in (("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(name, px)
        except OSError:
            continue
    return ImageFont.load_default(px)


def _wrap(text: str, font, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        if line and font.getlength(f"{line} {word}") > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return [*lines, line][:3] if line else lines[:3]


def _overlap(a: tuple, b: tuple) -> int:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def place(ring: tuple, size: tuple, screen: tuple, taken: list[tuple], gap: int) -> tuple:
    """Where the words go: beside the ring, on the screen, covering as little
    as possible of what else is marked. (left, top, right, bottom)"""
    (l, t, r, b), (w, h), (sl, st, sr, sb) = ring, size, screen
    mid_x, mid_y = (l + r - w) // 2, (t + b - h) // 2
    best = None
    for i, (x, y) in enumerate(((mid_x, b + gap), (r + gap, mid_y), (mid_x, t - gap - h), (l - gap - w, mid_y),
                                (l, b + gap), (r - w, t - gap - h))):
        x, y = max(sl + 4, min(x, sr - w - 4)), max(st + 4, min(y, sb - h - 4))
        box = (x, y, x + w, y + h)
        cost = 4 * _overlap(box, ring) + sum(_overlap(box, o) for o in taken) + i
        if best is None or cost < best[0]:
            best = cost, box
    return best[1]


def draw(marks: list[Mark], screen: tuple, scale: float = 1.0) -> list[tuple]:
    """[(picture, left, top)] for each mark: a ring, and its words beside it."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter
    s = lambda v: max(1, round(v * scale))
    out, taken = [], [m.rect for m in marks]
    font, bold = _font(s(15)), _font(s(14), bold=True)
    for m in marks:
        pad = s(5)
        ring = (m.rect[0] - pad, m.rect[1] - pad, m.rect[2] + pad, m.rect[3] + pad)
        lines = _wrap(m.label, font, s(250))
        badge = s(22) if m.n else 0
        box = None
        if lines or badge:
            text_w = max((round(font.getlength(x)) for x in lines), default=0)
            line_h = s(20)
            w = s(11) * 2 + text_w + (badge + (s(8) if lines else 0) if badge else 0)
            h = s(7) * 2 + max(line_h * len(lines), badge)
            box = place(ring, (w, h), screen, [x for x in taken if x is not m.rect], s(9))
            taken.append(box)
        glow = s(14)
        all_ = (min(ring[0], box[0] if box else ring[0]) - glow, min(ring[1], box[1] if box else ring[1]) - glow,
                max(ring[2], box[2] if box else ring[2]) + glow, max(ring[3], box[3] if box else ring[3]) + glow)
        size = (all_[2] - all_[0], all_[3] - all_[1])
        at = lambda r: tuple(v - all_[i % 2] for i, v in enumerate(r))
        big = 2 if size[0] * size[1] < 3_000_000 else 1        # drawn twice the size and shrunk: smooth edges

        def shape(rect, radius, width=0):
            """A rounded box as a mask, filled or as an outline."""
            mask = Image.new("L", (size[0] * big, size[1] * big), 0)
            r = tuple(v * big for v in rect)
            d = ImageDraw.Draw(mask)
            if width:
                d.rounded_rectangle(r, radius * big, outline=255, width=width * big)
            else:
                d.rounded_rectangle(r, radius * big, fill=255)
            return mask.resize(size, Image.LANCZOS) if big > 1 else mask

        def add(img, colour, mask, strength=1.0):
            if strength < 1:
                mask = mask.point(lambda v: round(v * strength))
            layer = Image.new("RGBA", size, (*colour, 0))
            layer.putalpha(mask)
            return Image.alpha_composite(img, layer)

        img, r = Image.new("RGBA", size, (0, 0, 0, 0)), at(ring)
        round_ = min(s(10), (r[3] - r[1]) // 2, (r[2] - r[0]) // 2)
        line = shape(r, round_, s(4))
        halo = line.filter(ImageFilter.GaussianBlur(s(5))).point(lambda v: min(255, v * 2))
        img = add(img, ACCENT, ImageChops.subtract(halo, shape(r, round_)), .75)      # outside only: what's inside stays clear
        edge = (r[0] - s(1), r[1] - s(1), r[2] + s(1), r[3] + s(1))
        img = add(img, NIGHT, shape(edge, round_ + s(1), s(6)), .7)                 # so it shows on pink and on white
        img = add(img, ACCENT, line)
        if box:
            b = at(box)
            img = add(img, NIGHT, shape((b[0] - s(1), b[1] - s(1), b[2] + s(1), b[3] + s(1)), s(12)), .5)
            img = add(img, NIGHT, shape(b, s(11)), .97)
            img = add(img, ACCENT, shape(b, s(11), s(1)), .8)
            d, x = ImageDraw.Draw(img), b[0] + s(11)
            if badge:
                y = (b[1] + b[3] - badge) // 2
                img = add(img, ACCENT, shape((x, y, x + badge, y + badge), badge // 2))
                d = ImageDraw.Draw(img)
                d.text((x + badge / 2, y + badge / 2), str(m.n), font=bold, fill=(*INK, 255), anchor="mm")
                x += badge + s(8)
            y = (b[1] + b[3] - s(20) * len(lines)) / 2 + s(10)
            for words in lines:
                d.text((x, y), words, font=font, fill=(*PAPER, 255), anchor="lm")
                y += s(20)
        out.append((img, all_[0], all_[1]))
    return out


# ---- the marks that are up ---------------------------------------------------------------------

def _in(x: int, y: int, r: tuple, pad: int = 8) -> bool:
    return r[0] - pad <= x <= r[2] + pad and r[1] - pad <= y <= r[3] + pad


class Board:
    """One set of marks, on a thread of its own for as long as they're up.
    `why` says how it ended: clicked, gone, left, closed, changed, esc, time
    or cleared."""

    def __init__(self, marks: list[Mark], win: computer.Win | None, screen=None):
        self.marks, self.win = marks, win
        self.why, self.hit = "", None
        self.over, self.released = threading.Event(), threading.Event()
        self._stop = threading.Event()
        self._screen = screen or Screen
        self._until = time.monotonic() + SHOWN_S + 5 * len(marks)
        self._places: dict[int, tuple | None | str] = {}       # by mark, as the follower last saw it
        self._away = None
        self._spots_at = 0.0
        self._odd = 0
        self._first = {id(m): (m.el.ticked, m.el.selected) for m in marks if m.el is not None}
        threading.Thread(target=self._run, name="marks", daemon=True).start()

    def close(self, why: str = "cleared") -> None:
        self.why = self.why or why
        self._stop.set()

    def wait(self, seconds: float) -> str:
        """How it ended, or "" if they haven't clicked yet (or stopped waiting)."""
        self._until = max(self._until, time.monotonic() + seconds + 10)
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self.released.is_set():
            if self.over.wait(0.05):
                return self.why
        return ""

    def _run(self) -> None:
        s = None
        try:
            s = self._screen(self.win)
            if any(m.el is not None for m in self.marks):
                threading.Thread(target=self._follow, name="marks-follow", daemon=True).start()
            for m in self.marks:
                if m.el is None:
                    m.look = s.look(m.rect)
            s.show(self.marks)
            while not self._stop.wait(0.03):
                why = self._tick(s, time.monotonic())
                if why:
                    self.why = self.why or why
                    break
        except Exception as e:
            log(f"[pointing] stopped: {e!r}")
            self.why = self.why or "cleared"
        finally:
            self._stop.set()
            if s is not None:
                try:
                    s.close()
                except Exception as e:
                    log(f"[pointing] clearing up: {e!r}")
            self.over.set()

    def _tick(self, s, now: float) -> str:
        s.tick()
        if s.escape():
            return "esc"
        for x, y in s.clicks():
            on = next((m for m in self.marks if not m.hidden and _in(x, y, m.rect)), None)
            if on:
                self.hit = on
                return "clicked"
        if now > self._until:
            return "time"
        if self.win:
            shows = s.shows()
            if shows == "closed":
                return "closed"
            if shows == "elsewhere":
                self._away = self._away or now
                if now - self._away > ELSEWHERE_S:
                    return "left"
            else:
                self._away = None
        return self._parts(s) or self._spots(s, now)

    def _parts(self, s) -> str:
        """Move the rings with what they're round."""
        if not self._places:
            return ""
        places, self._places = self._places, {}
        moved = False
        for m in [m for m in self.marks if id(m) in places]:
            at = places[id(m)]
            if at == "done":
                self.hit = m
                return "clicked"
            if at == "gone":
                self.marks.remove(m)
                moved = True
            elif at is None:
                moved, m.hidden = moved or not m.hidden, True
            elif m.hidden or max(abs(a - b) for a, b in zip(at, m.rect)) > 2:
                m.rect, m.hidden, moved = at, False, True
        if not self.marks:
            return "gone"
        if moved:
            s.show([m for m in self.marks if not m.hidden])
        return ""

    def _spots(self, s, now: float) -> str:
        """A spot off a picture has nothing to follow, so it goes when what's
        there isn't what was marked any more (the page scrolled, or changed)."""
        spots = [m for m in self.marks if m.el is None and m.look is not None]
        if not spots or now - self._spots_at < 0.5:
            return ""
        self._spots_at = now
        self._odd = self._odd + 1 if any(_differs(m.look, s.look(m.rect)) for m in spots) else 0
        return "changed" if self._odd >= 2 else ""

    def _follow(self) -> None:
        """Where the marked parts are now. On a thread of its own, since an
        app can take its time to answer."""
        while not self._stop.wait(FOLLOW_S):
            seen = {}
            for m in list(self.marks):
                if m.el is None:
                    continue
                try:
                    e = m.el.now()
                    done = m.el.type != "Edit" and (e.ticked, e.selected) != self._first[id(m)]     # with the keyboard, say
                    seen[id(m)] = "done" if done else None if e.offscreen or not _sized(e.rect) else tuple(e.rect)
                except controls.Gone:
                    seen[id(m)] = "gone"
                except ComputerError:
                    pass
            self._places = seen


def _sized(r: tuple) -> bool:
    return r[2] - r[0] > 1 and r[3] - r[1] > 1


def _differs(a, b) -> bool:
    if a is None or b is None or len(a) != len(b):
        return b is not None
    return sum(abs(x - y) for x, y in zip(a, b)) / max(1, len(a)) > CHANGED


# ---- Windows itself ---------------------------------------------------------------------------------

class Screen:
    """The see-through windows, and what the person does. Made and used on one
    thread only."""

    def __init__(self, win: computer.Win | None):
        self.win, self.panes, self.alpha, self._down = win, [], 0, False
        self.owner = computer.user32.GetAncestor(win.hwnd, 3) if win else None
        _w32()
        computer.user32.GetAsyncKeyState(0x1B)      # forget presses from before
        computer.user32.GetAsyncKeyState(self._button())

    @staticmethod
    def _button() -> int:
        return 2 if computer.user32.GetSystemMetrics(23) else 1      # left-handed mice

    def show(self, marks: list[Mark]) -> None:
        new = []
        try:
            if marks:
                where, scale = screen_at(marks[0].rect)
                for img, x, y in draw(marks, where, scale):
                    new.append(_pane(img, x, y, self.alpha))
        finally:
            old, self.panes = self.panes, new
            for h in old:
                computer.user32.DestroyWindow(h)

    def tick(self) -> None:
        msg = ctypes.create_string_buffer(64)
        while computer.user32.PeekMessageW(msg, None, 0, 0, 1):
            computer.user32.DispatchMessageW(msg)
        if self.alpha < 255 and self.panes:
            self.alpha = min(255, self.alpha + 51)
            for h in self.panes:
                _fade(h, self.alpha)

    def clicks(self) -> list[tuple]:
        s = computer.user32.GetAsyncKeyState(self._button())
        was, self._down = self._down, bool(s & 0x8000)
        if was or not (self._down or s & 1):
            return []
        p = wintypes.POINT()
        computer.user32.GetCursorPos(ctypes.byref(p))
        return [(p.x, p.y)]

    def escape(self) -> bool:
        return bool(computer.user32.GetAsyncKeyState(0x1B) & 0x8001)

    def shows(self) -> str:
        """Is the window still what's in front? "", "elsewhere" or "closed"."""
        u = computer.user32
        if not u.IsWindow(self.win.hwnd) or u.IsIconic(self.win.hwnd) or not u.IsWindowVisible(self.win.hwnd):
            return "closed"
        fg = u.GetForegroundWindow()
        if not fg or fg == self.win.hwnd or u.GetAncestor(fg, 3) == self.owner:
            return ""
        return "" if computer._pid(fg) in (os.getpid(), os.getppid(), self.win.pid) else "elsewhere"

    def look(self, rect: tuple):
        try:
            return computer.glimpse(rect)
        except Exception:
            return None

    def close(self) -> None:
        for h in self.panes:
            computer.user32.DestroyWindow(h)
        self.panes = []


if computer.WINDOWS:
    import ctypes
    import os
    from ctypes import wintypes

    class _WNDCLASS(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", ctypes.c_void_p), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HANDLE),
                    ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HANDLE), ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR)]

    class _BLEND(ctypes.Structure):
        _fields_ = [("op", ctypes.c_byte), ("flags", ctypes.c_byte), ("alpha", ctypes.c_ubyte), ("format", ctypes.c_byte)]

_ready = threading.Lock()
_CLASS, _BOX = "ChronosMark", "ChronosBox"
_EX = 0x80000 | 0x20 | 0x8 | 0x80 | 0x08000000       # layered, see-through to clicks, on top, tool window, never active
_made = False


def _w32() -> None:
    """Say once what each Windows call takes, and register the sort of window."""
    global _made
    with _ready:
        if _made:
            return
        u, g, k = computer.user32, computer.gdi32, computer.kernel32
        H, I = wintypes.HWND, ctypes.c_int
        for fn, args, res in (
                (u.RegisterClassW, [ctypes.POINTER(_WNDCLASS)], wintypes.ATOM),
                (u.CreateWindowExW, [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, I, I, I, I, H,
                                     wintypes.HANDLE, wintypes.HINSTANCE, ctypes.c_void_p], H),
                (u.DestroyWindow, [H], wintypes.BOOL),
                (u.DispatchMessageW, [ctypes.c_void_p], ctypes.c_ssize_t),
                (u.GetAsyncKeyState, [I], ctypes.c_short),
                (u.GetCursorPos, [ctypes.POINTER(wintypes.POINT)], wintypes.BOOL),
                (u.UpdateLayeredWindow, [H, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE),
                                         wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.DWORD,
                                         ctypes.POINTER(_BLEND), wintypes.DWORD], wintypes.BOOL),
                (u.MonitorFromPoint, [wintypes.POINT, wintypes.DWORD], ctypes.c_void_p),
                (u.SetLayeredWindowAttributes, [H, wintypes.DWORD, wintypes.BYTE, wintypes.DWORD], wintypes.BOOL),
                (g.CreateSolidBrush, [wintypes.DWORD], wintypes.HANDLE),
                (g.CreateDIBSection, [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                      wintypes.HANDLE, wintypes.DWORD], wintypes.HBITMAP),
                (k.GetModuleHandleW, [wintypes.LPCWSTR], wintypes.HMODULE)):
            fn.argtypes, fn.restype = args, res
        for name, brush in ((_CLASS, None), (_BOX, g.CreateSolidBrush(ACCENT[0] | ACCENT[1] << 8 | ACCENT[2] << 16))):
            c = _WNDCLASS(lpfnWndProc=ctypes.cast(u.DefWindowProcW, ctypes.c_void_p).value, hbrBackground=brush,
                          hInstance=k.GetModuleHandleW(None), lpszClassName=name)
            if not u.RegisterClassW(ctypes.byref(c)) and ctypes.get_last_error() != 1410:      # there already
                raise ComputerError("Windows wouldn't let me draw on the screen.")
        _made = True


def screen_at(rect: tuple) -> tuple[tuple, float]:
    """(the monitor's edges, how much bigger than normal it shows things)."""
    u = computer.user32
    _w32()
    mon = u.MonitorFromPoint(wintypes.POINT((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2), 2)
    info = computer.MONITORINFO(cbSize=ctypes.sizeof(computer.MONITORINFO))
    u.GetMonitorInfoW(mon, ctypes.byref(info))
    x, y = wintypes.UINT(96), wintypes.UINT(96)
    try:
        ctypes.windll.shcore.GetDpiForMonitor(ctypes.c_void_p(mon), 0, ctypes.byref(x), ctypes.byref(y))
    except (AttributeError, OSError):
        pass
    m = info.rcMonitor
    return (m.left, m.top, m.right, m.bottom), max(1.0, x.value / 96)


def _pane(img, x: int, y: int, alpha: int) -> int:
    """A window that is only this picture: clicks go through it, and it never
    comes to the front, into the taskbar or into Alt+Tab."""
    import numpy as np
    u, g = computer.user32, computer.gdi32
    h = u.CreateWindowExW(_EX, _CLASS, "", 0x80000000, x, y, img.width, img.height, None, None,
                          computer.kernel32.GetModuleHandleW(None), None)
    if not h:
        raise ComputerError("Windows wouldn't let me draw on the screen.")
    a = np.asarray(img.convert("RGBA"), dtype=np.uint16)
    solid = a[..., 3:4]
    bgra = np.concatenate([(a[..., 2::-1] * solid + 127) // 255, solid], axis=2).astype(np.uint8)
    info = computer.BITMAPINFOHEADER(ctypes.sizeof(computer.BITMAPINFOHEADER), img.width, -img.height, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    dc = g.CreateCompatibleDC(None)
    bmp = g.CreateDIBSection(dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
    try:
        if not bmp:
            raise ComputerError("There isn't enough memory to draw on the screen.")
        ctypes.memmove(bits, bgra.tobytes(), bgra.size)
        old = g.SelectObject(dc, bmp)
        ok = u.UpdateLayeredWindow(h, None, ctypes.byref(wintypes.POINT(x, y)), ctypes.byref(wintypes.SIZE(img.width, img.height)),
                                   dc, ctypes.byref(wintypes.POINT(0, 0)), 0, ctypes.byref(_BLEND(0, 0, alpha, 1)), 2)
        g.SelectObject(dc, old)
        if not ok:
            raise ComputerError(f"Windows wouldn't draw on the screen (error {ctypes.get_last_error()}).")
        u.ShowWindow(h, 4)                               # shown, without taking the keyboard
        return h
    except BaseException:
        u.DestroyWindow(h)
        raise
    finally:
        if bmp:
            g.DeleteObject(bmp)
        g.DeleteDC(dc)


def _fade(h: int, alpha: int) -> None:
    computer.user32.UpdateLayeredWindow(h, None, None, None, None, None, 0, ctypes.byref(_BLEND(0, 0, alpha, 1)), 2)


class Box:
    """The box you draw with the talk key held (shown.py): a faint tint with
    a pink edge. One thread's."""

    def __init__(self):
        self.panes: list = []
        self.rect: tuple | None = None

    def show(self, rect: tuple | None) -> None:
        u = computer.user32
        if rect == self.rect:
            return
        self.rect = rect
        if rect is None:
            for h in self.panes:
                u.ShowWindow(h, 0)
            return
        if not self.panes:
            _w32()
            for alpha in (38, 255, 255, 255, 255):
                h = u.CreateWindowExW(_EX, _BOX, "", 0x80000000, 0, 0, 1, 1, None, None,
                                      computer.kernel32.GetModuleHandleW(None), None)
                u.SetLayeredWindowAttributes(h, 0, alpha, 2)
                self.panes.append(h)
        l, t, r, b = rect
        e = 3
        for h, (x, y, w, hh) in zip(self.panes, ((l, t, r - l, b - t), (l - e, t - e, r - l + 2 * e, e), (l - e, b, r - l + 2 * e, e),
                                                 (l - e, t, e, b - t), (r, t, e, b - t))):
            u.SetWindowPos(h, wintypes.HWND(-1), x, y, max(1, w), max(1, hh), 0x10 | 0x40)      # on top, shown, not active

    def close(self) -> None:
        for h in self.panes:
            computer.user32.DestroyWindow(h)
        self.panes = []


# ---- what the tool does ----------------------------------------------------------------------------------

_lock = threading.Lock()
_board: Board | None = None


def up() -> bool:
    return _board is not None and not _board.over.is_set()


def clear() -> None:
    """Take the marks away."""
    if _board is not None:
        _board.close()


def release() -> None:
    """Stop waiting for a click; the marks stay. (You've started talking.)"""
    if _board is not None:
        _board.released.set()


def _number(v, what: str) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        raise ComputerError(f"{what} has to be a number.")


def _spot(t: dict) -> tuple[tuple, int | None]:
    """A place in the last picture: (the box on the screen, its window)."""
    x, y = _number(t.get("x"), "x"), _number(t.get("y"), "y")
    w, h = _number(t.get("w") or 0, "w"), _number(t.get("h") or 0, "h")
    l, t_, hwnd, scale = computer.spot(x, y)
    if w > 0 and h > 0:                             # x, y is its top left
        return (l, t_, l + round(w / scale), t_ + round(h / scale)), hwnd
    near = controls.at(l, t_)
    return near or (l - 22, t_ - 22, l + 22, t_ + 22), hwnd


def _marks(window: str, things: list) -> tuple[list[Mark], computer.Win | None, controls.Reading | None]:
    if not isinstance(things, list) or not all(isinstance(t, dict) for t in things):
        raise ComputerError("Say what to point at: a list, each with item and name, or x and y.")
    if len(things) > MAX_MARKS:
        raise ComputerError(f"That's more than {MAX_MARKS} things at once. Show them a few at a time.")
    said = lambda t: controls._clean(t.get("label") or "", LABEL_MAX)
    named = [t for t in things if t.get("item") is not None]
    if named and len(named) < len(things):
        raise ComputerError("Use either items from read_window or places in a picture, not both at once.")
    out: list[Mark] = []
    if named:
        r, items = controls.parts(window, [(t.get("item"), str(t.get("name") or "")) for t in named])
        if not computer.focus(r.win.hwnd):
            raise ComputerError(f"Windows wouldn't bring {r.win.app} to the front, so there was nothing to point at.")
        for t, i in zip(named, items):
            rect = i.rect if i.el is None else controls.in_view(i)
            out.append(Mark(tuple(rect), said(t), el=i.el))
        win = r.win
    else:
        r, win = None, None
        for t in things:
            rect, hwnd = _spot(t)
            out.append(Mark(rect, said(t)))
        if hwnd:
            win = next((w for w in computer.list_windows() if w.hwnd == hwnd), None)
    if len(out) > 1:
        for n, m in enumerate(out, 1):
            m.n = n
    return out, win, r


def _names(things: list) -> str:
    said = [f"\u201c{controls._clean(t.get('name') or t.get('label') or 'that spot', 40)}\u201d" for t in things]
    return said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]


_last: tuple = ([], None, set())                    # what the marks that are up were for


def show(window: str, things: list | None, wait: bool = False) -> str:
    """Ring these, and perhaps wait for a click. Returns what to tell Claude."""
    global _board, _last
    computer._need_windows()
    computer.dpi_aware()
    if things:
        marks, win, reading = _marks(window, things)
        if reading is None:
            computer.lit()                          # it looks at the spots it marks, to see when they change
        with _lock:
            clear()
            _board, _last = Board(marks, win), (things, reading, {w.hwnd for w in computer.list_windows()})
    elif not up():
        raise ComputerError("Nothing is marked just now. Say what to point at.")
    board, (things, reading, wins) = _board, _last
    what = _names(things)
    if not wait:
        if board.over.wait(0.25) and board.why == "cleared":
            raise ComputerError("Windows wouldn't draw on the screen just now. Say where it is instead.")
        return (f"There's a ring round {what} on their screen now. It goes when they click it, press Esc, go to another "
                f"window, or after a while.")
    board.released.clear()
    if ON_WAIT:
        ON_WAIT(True)
    try:
        why = board.wait(WAIT_S)
    finally:
        if ON_WAIT:
            ON_WAIT(False)
    if why == "clicked":
        hit = board.hit
        name = what if len(things) == 1 or hit is None or not hit.n else _names([things[hit.n - 1]])
        return f"They clicked {name}." + (controls._after(reading, wins) if reading else
                                          " Look again to see what's there now.")
    if not why:
        return ("They started talking, so I stopped waiting." if board.released.is_set() else
                f"They haven't clicked {what} yet. The ring is still there. If they need longer, say nothing more and "
                f"call this again with only wait_for_click; or ask if they've found it.")
    return {"gone": f"{what} isn't there any more. They may have done it another way; read the window again.",
            "left": "They've gone to another window, so I took the ring away.",
            "closed": "That window was closed or minimized, so I took the ring away.",
            "changed": "What was there has changed (it scrolled, or the page moved on), so I took the ring away. Look again.",
            "esc": "They pressed Esc, so I took the ring away. Ask if they'd like to stop."}.get(
                why, "The ring has gone. Read the window again before going on.")
