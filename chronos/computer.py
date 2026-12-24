"""Hands on Windows: windows, apps, media keys, typing, clicking, and a look
at the screen when asked. (Buttons and fields by name are in controls.py.)

Plain Win32 through ctypes, plus Pillow for pictures, so nothing new to
install. This module only does things; whether it may is decided before it is
called, by the permission gate (tiers in risk.py), and every call lands in the
action log.

The screen is never watched. A picture is taken only when a tool call asks for
one, it is kept in memory just long enough to hand to Claude (never written to
disk), and the face lights a "looking at your screen" sign each time.
"""
from __future__ import annotations

import difflib
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

WINDOWS = sys.platform == "win32"

# Set by the voice line: called right before every screen capture, so the face
# can show it. Typed sessions have no face; Claude Code shows the call there.
ON_LOOK = None


class ComputerError(Exception):
    """Something the person should hear about in plain words."""


# ---- Win32 plumbing ------------------------------------------------------------

if WINDOWS:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi")

    ULONG_PTR = ctypes.c_size_t
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                    ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                    ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                    ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    def _sig(fn, args, res=wintypes.BOOL):
        fn.argtypes, fn.restype = args, res

    H, U, I = wintypes.HWND, wintypes.UINT, ctypes.c_int
    _sig(user32.EnumWindows, [WNDENUMPROC, wintypes.LPARAM])
    _sig(user32.EnumChildWindows, [H, WNDENUMPROC, wintypes.LPARAM])
    _sig(user32.GetWindowTextLengthW, [H], I)
    _sig(user32.GetWindowTextW, [H, wintypes.LPWSTR, I], I)
    _sig(user32.GetClassNameW, [H, wintypes.LPWSTR, I], I)
    _sig(user32.IsWindowVisible, [H])
    _sig(user32.IsWindowEnabled, [H])
    _sig(user32.IsWindow, [H])
    _sig(user32.IsIconic, [H])
    _sig(user32.IsZoomed, [H])
    _sig(user32.GetWindow, [H, U], H)
    _sig(user32.GetAncestor, [H, U], H)
    _sig(user32.GetWindowLongW, [H, I], wintypes.LONG)
    _sig(user32.GetWindowThreadProcessId, [H, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD)
    _sig(user32.GetForegroundWindow, [], H)
    _sig(user32.SetForegroundWindow, [H])
    _sig(user32.BringWindowToTop, [H])
    _sig(user32.ShowWindow, [H, I])
    _sig(user32.PostMessageW, [H, U, wintypes.WPARAM, wintypes.LPARAM])
    _sig(user32.GetWindowRect, [H, ctypes.POINTER(wintypes.RECT)])
    _sig(user32.AttachThreadInput, [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL])
    _sig(user32.PeekMessageW, [ctypes.c_void_p, H, U, U, U])
    _sig(user32.MonitorFromWindow, [H, wintypes.DWORD], ctypes.c_void_p)
    _sig(user32.GetMonitorInfoW, [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)])
    _sig(user32.SetWindowPos, [H, H, I, I, I, I, U])
    _sig(user32.SetCursorPos, [I, I])
    _sig(user32.SendInput, [U, ctypes.POINTER(INPUT), I], U)
    _sig(user32.keybd_event, [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ULONG_PTR], None)
    _sig(user32.GetSystemMetrics, [I], I)
    _sig(user32.WindowFromPoint, [wintypes.POINT], H)
    _sig(user32.SendMessageTimeoutW, [H, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
                                      ctypes.POINTER(ctypes.c_size_t)], ctypes.c_ssize_t)
    _sig(user32.IsHungAppWindow, [H], wintypes.BOOL)
    _sig(user32.VkKeyScanW, [wintypes.WCHAR], ctypes.c_short)
    _sig(user32.GetWindowDC, [H], wintypes.HDC)
    _sig(user32.ReleaseDC, [H, wintypes.HDC], I)
    _sig(user32.PrintWindow, [H, wintypes.HDC, U])
    _sig(user32.GetDC, [H], wintypes.HDC)
    _sig(gdi32.StretchBlt, [wintypes.HDC, I, I, I, I, wintypes.HDC, I, I, I, I, wintypes.DWORD])
    _sig(gdi32.SetStretchBltMode, [wintypes.HDC, I], I)
    _sig(gdi32.CreateCompatibleDC, [wintypes.HDC], wintypes.HDC)
    _sig(gdi32.CreateCompatibleBitmap, [wintypes.HDC, I, I], wintypes.HBITMAP)
    _sig(gdi32.SelectObject, [wintypes.HDC, wintypes.HGDIOBJ], wintypes.HGDIOBJ)
    _sig(gdi32.GetDIBits, [wintypes.HDC, wintypes.HBITMAP, U, U, ctypes.c_void_p,
                           ctypes.POINTER(BITMAPINFOHEADER), U], I)
    _sig(gdi32.DeleteObject, [wintypes.HGDIOBJ])
    _sig(gdi32.DeleteDC, [wintypes.HDC])
    _sig(kernel32.OpenProcess, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE)
    _sig(kernel32.QueryFullProcessImageNameW,
         [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)])
    _sig(kernel32.CloseHandle, [wintypes.HANDLE])
    _sig(kernel32.GetCurrentThreadId, [], wintypes.DWORD)
    _sig(kernel32.GlobalAlloc, [U, ctypes.c_size_t], ctypes.c_void_p)
    _sig(kernel32.GlobalLock, [ctypes.c_void_p], ctypes.c_void_p)
    _sig(kernel32.GlobalUnlock, [ctypes.c_void_p])
    _sig(kernel32.GlobalFree, [ctypes.c_void_p], ctypes.c_void_p)
    _sig(user32.CreateWindowExW, [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, I, I, I, I, H, ctypes.c_void_p,
                                  ctypes.c_void_p, ctypes.c_void_p], H)
    _sig(user32.DestroyWindow, [H])
    _sig(user32.OpenClipboard, [H])
    _sig(user32.EmptyClipboard, [])
    _sig(user32.CloseClipboard, [])
    _sig(user32.SetClipboardData, [U, ctypes.c_void_p], ctypes.c_void_p)
    _sig(user32.GetAsyncKeyState, [I], ctypes.c_short)
    _sig(advapi32.OpenProcessToken, [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)])
    _sig(advapi32.GetTokenInformation, [wintypes.HANDLE, I, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)])
    _sig(advapi32.GetSidSubAuthorityCount, [ctypes.c_void_p], ctypes.POINTER(ctypes.c_ubyte))
    _sig(advapi32.GetSidSubAuthority, [ctypes.c_void_p, wintypes.DWORD], ctypes.POINTER(wintypes.DWORD))
    _sig(dwmapi.DwmGetWindowAttribute, [H, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD], ctypes.c_long)


def _need_windows() -> None:
    if not WINDOWS:
        raise ComputerError("Computer control only works on Windows.")


_dpi_lock = threading.Lock()
_dpi_done = False


def dpi_aware() -> None:
    """Work in real screen pixels, so pictures, window sizes and clicks all
    agree on a scaled (125%, 150%) display."""
    global _dpi_done
    if not WINDOWS or _dpi_done:
        return
    with _dpi_lock:
        if _dpi_done:
            return
        _dpi_done = True
        try:
            if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):    # per-monitor v2
                return
        except (AttributeError, OSError):
            pass
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            try:
                user32.SetProcessDPIAware()
            except (AttributeError, OSError):
                pass


# ---- windows -------------------------------------------------------------------

@dataclass
class Win:
    hwnd: int
    title: str
    app: str
    pid: int
    focused: bool = False
    minimized: bool = False
    maximized: bool = False
    frozen: bool = False

    def label(self) -> str:
        return f"{self.app} \u201c{self.title}\u201d"


# the desktop app runs in Python; the same page can be opened in a browser
_MAY_SHOW_CHRONOS = {"python", "pythonw", "msedge", "chrome", "firefox", "brave", "opera", "vivaldi", "msedgewebview2"}


def is_own(w: Win) -> bool:
    """One of Chronos's own windows. Nothing here may press, click or type in
    those: the Allow button is in there."""
    title, app = w.title.strip().casefold(), w.app.casefold()
    return app == "chronos" or w.pid in (os.getpid(), os.getppid()) or \
        app in _MAY_SHOW_CHRONOS and re.match(r"chronos( - | and \d+ more pages?|$)", title) is not None


OWN = "That's my own window, so I don't click or type in it. The person answers my questions, not me."


def _text(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _pid(hwnd) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


_exe_cache: dict[int, str] = {}


def _exe(pid: int) -> str:
    if pid in _exe_cache:
        return _exe_cache[pid]
    name = "unknown"
    h = kernel32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
    if h:
        try:
            size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                name = Path(buf.value).stem
        finally:
            kernel32.CloseHandle(h)
    if len(_exe_cache) > 500:
        _exe_cache.clear()
    _exe_cache[pid] = name
    return name


def _rank(process) -> int | None:
    """How trusted Windows holds a program to be (0x2000 an ordinary one,
    0x3000 one running as administrator). -1: it won't say, None: no idea."""
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(process, 0x8, ctypes.byref(token)):         # TOKEN_QUERY
        return -1 if ctypes.get_last_error() == 5 else None
    try:
        buf, size = ctypes.create_string_buffer(256), wintypes.DWORD()
        if not advapi32.GetTokenInformation(token, 25, buf, 256, ctypes.byref(size)):       # TokenIntegrityLevel
            return None
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        parts = advapi32.GetSidSubAuthorityCount(sid)[0]
        return advapi32.GetSidSubAuthority(sid, parts - 1)[0]
    finally:
        kernel32.CloseHandle(token)


def above_us(hwnd) -> bool:
    """Is this a window of a program running as administrator, when Chronos
    isn't? Windows throws away what's typed or clicked there, and says it
    worked."""
    ours = _rank(wintypes.HANDLE(-1))               # this program itself
    if ours is None or ours >= 0x4000:
        return False
    h = kernel32.OpenProcess(0x1000, False, _pid(hwnd))
    if not h:
        return False
    try:
        theirs = _rank(h)
    finally:
        kernel32.CloseHandle(h)
    return theirs is not None and (theirs == -1 or theirs > ours)


def _within_reach(w: Win) -> None:
    if above_us(w.hwnd):
        raise ComputerError(f"{w.app} is running as administrator, so Windows doesn't let me type or click in it.")


def _cloaked(hwnd) -> bool:
    """Hidden by the shell: suspended store apps, windows on other desktops."""
    val = ctypes.c_int(0)
    return dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(val), ctypes.sizeof(val)) == 0 and val.value != 0


def _store_app(hwnd, host_pid: int) -> str | None:
    """Store apps live inside ApplicationFrameHost; the real app owns a child."""
    found: list[str] = []

    def cb(child, _):
        pid = _pid(child)
        if pid != host_pid:
            found.append(_exe(pid))
            return False
        return True
    user32.EnumChildWindows(hwnd, WNDENUMPROC(cb), 0)
    return found[0] if found else None


_SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow"}


def list_windows() -> list[Win]:
    """Visible top-level windows on this desktop, front to back."""
    _need_windows()
    dpi_aware()
    fg = user32.GetForegroundWindow()
    fg_root = user32.GetAncestor(fg, 2) if fg else None
    out: list[Win] = []

    def cb(hwnd, _):
        try:
            if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):   # GW_OWNER: dialogs belong to their app
                return True
            ex = user32.GetWindowLongW(hwnd, -20)                               # GWL_EXSTYLE
            if ex & 0x80 and not ex & 0x40000:                                  # tool window, not an app window
                return True
            title = _text(hwnd).strip()
            if not title or _class(hwnd) in _SKIP_CLASSES or _cloaked(hwnd):
                return True
            pid = _pid(hwnd)
            app = _exe(pid)
            if app.lower() == "applicationframehost":
                app = _store_app(hwnd, pid) or title
            if app.lower() in ("python", "pythonw") and title == "Chronos":
                app = "Chronos"
            out.append(Win(int(hwnd), title, app, pid, focused=(hwnd == fg_root),
                           minimized=bool(user32.IsIconic(hwnd)), maximized=bool(user32.IsZoomed(hwnd)),
                           frozen=bool(user32.IsHungAppWindow(hwnd))))
        except Exception:
            pass
        return True
    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def _fold(s: str) -> str:
    s = re.sub(r"\.exe$", "", str(s or "").strip().casefold())
    return " ".join(s.split())


def find_window(query: str, wins: list[Win] | None = None) -> tuple[Win, list[Win]]:
    """The best match for a title or app name, plus the other close matches.
    Front-most wins a tie, which is usually the one the person means."""
    q = _fold(query)
    if not q:
        raise ComputerError("Say which window.")
    wins = list_windows() if wins is None else wins
    if q.isdigit():
        for w in wins:
            if w.hwnd == int(q):
                return w, []
    tiers = [
        [w for w in wins if _fold(w.title) == q or _fold(w.app) == q],
        [w for w in wins if _fold(w.title).startswith(q) or _fold(w.app).startswith(q)],
        [w for w in wins if re.search(r"\b" + re.escape(q) + r"\b", _fold(w.title))],
        [w for w in wins if q in _fold(w.title) or q in _fold(w.app)],
    ]
    for group in tiers:
        if group:
            return group[0], group[1:]
    names = {_fold(w.app): w for w in wins}
    close = difflib.get_close_matches(q, list(names), n=1, cutoff=0.75)
    if close:
        return names[close[0]], []
    open_now = ", ".join(sorted({w.app for w in wins})[:15]) or "none"
    raise ComputerError(f"No open window matches \u201c{query}\u201d. Open apps: {open_now}.")


def _responds(hwnd, ms: int = 3000) -> bool:
    """Is the program behind this window answering? One that has frozen would
    freeze whoever draws, moves or focuses its window as well."""
    ctypes.set_last_error(0)
    got = user32.SendMessageTimeoutW(hwnd, 0, 0, 0, 0x2, ms, ctypes.byref(ctypes.c_size_t()))   # WM_NULL: "are you there?"
    return bool(got) or ctypes.get_last_error() == 5          # 5: it's there, but may not be spoken to


def box_over(hwnd) -> int:
    """The box a window is waiting for ("Save changes?"), when that's a window
    of its own; 0 if there's none. Windows greys out the whole window behind."""
    if not WINDOWS or user32.IsWindowEnabled(hwnd):
        return 0
    over = user32.GetWindow(hwnd, 6)                # GW_ENABLEDPOPUP
    return int(over or 0) if over and over != hwnd and user32.IsWindowVisible(over) else 0


def box_win(w: Win) -> Win | None:
    """That box, as a window to look at and click in."""
    over = box_over(w.hwnd)
    return replace(w, hwnd=over, title=_text(over).strip() or "a box with no name") if over else None


def _alive(w: Win) -> None:
    if not _responds(w.hwnd):
        raise ComputerError(f"{w.label()} isn't responding: it's busy (some are for a while, when they've just been "
                            f"opened), or it has frozen. Try again in a moment; closing it is up to the person.")


def _front(hwnd) -> bool:
    fg = user32.GetForegroundWindow()
    return bool(fg) and (fg == hwnd or user32.GetAncestor(fg, 2) == hwnd)


def _wait_front(hwnd, seconds: float = 0.6) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if _front(hwnd):
            return True
        time.sleep(0.03)
    return _front(hwnd)


def _key(vk: int, up: bool = False, extended: bool = False) -> None:
    user32.keybd_event(vk, 0, (2 if up else 0) | (1 if extended else 0), 0)


def focus(hwnd) -> bool:
    """Bring a window to the front. Windows only lets the program the person
    last used change the front window, so this borrows that right the two
    usual ways: sharing input with the current front window, then a tap of
    Alt. Neither changes any setting."""
    if not _responds(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)                       # SW_RESTORE
    if _front(hwnd):
        return True
    msg = ctypes.create_string_buffer(64)
    user32.PeekMessageW(msg, None, 0, 0, 0)               # this thread needs a message queue to share input
    me = kernel32.GetCurrentThreadId()
    fg = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = bool(fg_tid and fg_tid != me and _responds(fg, 500) and user32.AttachThreadInput(me, fg_tid, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(me, fg_tid, False)
    if _wait_front(hwnd, 0.4):
        return True
    _key(0x12)
    _key(0x12, up=True)
    user32.SetForegroundWindow(hwnd)
    return _wait_front(hwnd, 0.6)


def _frame(hwnd) -> tuple[int, int, int, int]:
    """The window's visible edges (without Windows' invisible resize border)."""
    r = wintypes.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:   # DWMWA_EXTENDED_FRAME_BOUNDS
        user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


WINDOW_ACTIONS = ("focus", "minimize", "maximize", "restore", "close", "left", "right")


def window_action(query: str, action: str) -> str:
    _need_windows()
    dpi_aware()
    action = (action or "focus").lower()
    if action not in WINDOW_ACTIONS:
        raise ComputerError(f"I can {', '.join(WINDOW_ACTIONS)} a window, not \u201c{action}\u201d.")
    w, others = find_window(query)
    h = w.hwnd
    also = f" (there are {len(others) + 1} matches; I used the front one)" if others else ""
    if action != "close":
        _alive(w)
    if action == "focus":
        if not focus(h):
            raise ComputerError(f"Windows wouldn't let me bring {w.label()} to the front. "
                                f"It may be running as administrator.")
        return f"{w.label()} is in front{also}."
    if action == "minimize":
        user32.ShowWindow(h, 6)
        return f"Minimized {w.label()}{also}."
    if action == "maximize":
        user32.ShowWindow(h, 3)
        focus(h)
        return f"Maximized {w.label()}{also}."
    if action == "restore":
        user32.ShowWindow(h, 9)
        focus(h)
        return f"Restored {w.label()}{also}."
    if action in ("left", "right"):
        user32.ShowWindow(h, 9)
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW(user32.MonitorFromWindow(h, 2), ctypes.byref(mi))
        wa = mi.rcWork
        half = (wa.right - wa.left) // 2
        x = wa.left if action == "left" else wa.left + half
        user32.SetWindowPos(h, None, x, wa.top, half, wa.bottom - wa.top, 0x0004 | 0x0010)   # no z-order, no activate
        focus(h)
        return f"Put {w.label()} on the {action} half of the screen{also}."
    # close: the same as clicking its X, so the app can still ask to save
    user32.PostMessageW(h, 0x0010, 0, 0)                  # WM_CLOSE
    end = time.monotonic() + 2.5
    while time.monotonic() < end:
        if not user32.IsWindow(h) or not user32.IsWindowVisible(h):
            return f"Closed {w.label()}{also}."
        time.sleep(0.1)
    return (f"Asked {w.label()} to close, but it's still open: it's probably asking whether to save. "
            f"Tell the person; don't click through it for them.")


def describe_windows(wins: list[Win]) -> str:
    if not wins:
        return "No windows are open on this desktop."
    lines = []
    for i, w in enumerate(wins, 1):
        flags = [f for f, on in (("in front", w.focused), ("minimized", w.minimized),
                                 ("maximized", w.maximized), ("not responding: it has frozen", w.frozen)) if on]
        lines.append(f"{i}. {w.app}: {w.title}" + (f" ({', '.join(flags)})" if flags else ""))
    return "Open windows, front to back:\n" + "\n".join(lines)


# ---- apps ------------------------------------------------------------------------

_apps_lock = threading.Lock()
_apps: dict = {"t": 0.0, "items": []}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_NOT_THE_APP = re.compile(r"\b(uninstall|readme|read me|help|manual|documentation|release notes|license|"
                          r"website|support|changelog|setup)\b", re.I)


def start_apps(refresh: bool = False) -> list[dict]:
    """Everything in the Start menu (desktop and store apps), from Windows itself."""
    _need_windows()
    with _apps_lock:
        if not refresh and _apps["items"] and time.time() - _apps["t"] < 600:
            return _apps["items"]
        ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                                 capture_output=True, timeout=30, creationflags=_NO_WINDOW)
            data = json.loads(out.stdout.decode("utf-8-sig", "replace") or "[]")
        except (OSError, subprocess.TimeoutExpired, ValueError) as e:
            raise ComputerError(f"Couldn't read the Start menu ({e}).")
        if isinstance(data, dict):
            data = [data]
        items = [{"name": str(d.get("Name") or ""), "id": str(d.get("AppID") or "")}
                 for d in data if isinstance(d, dict) and d.get("Name") and d.get("AppID")]
        _apps.update(t=time.time(), items=items)
        return items


# What people say -> what the Start menu calls it.
APP_ALIASES = {"vscode": "visual studio code", "vs code": "visual studio code", "code": "visual studio code",
               "explorer": "file explorer", "files": "file explorer", "file manager": "file explorer",
               "edge": "microsoft edge", "chrome": "google chrome", "calc": "calculator",
               "cmd": "command prompt", "store": "microsoft store", "teams": "microsoft teams",
               "task manager": "task manager", "control panel": "control panel"}


def find_app(name: str, apps: list[dict] | None = None) -> tuple[dict | None, list[str]]:
    """(best match or None, other candidates by name)."""
    q = _fold(name)
    q = APP_ALIASES.get(q, q)
    apps = start_apps() if apps is None else apps
    if not q:
        return None, []

    def rank(group):
        return sorted(group, key=lambda a: (bool(_NOT_THE_APP.search(a["name"])), len(a["name"])))

    folded = [(_fold(a["name"]), a) for a in apps]
    for test in (lambda n: n == q, lambda n: n.startswith(q),
                 lambda n: re.search(r"\b" + re.escape(q) + r"\b", n), lambda n: q in n):
        group = rank([a for n, a in folded if test(n)])
        if group and not _NOT_THE_APP.search(group[0]["name"]):
            return group[0], [a["name"] for a in group[1:5]]
    by = {n: a for n, a in folded}
    close = difflib.get_close_matches(q, list(by), n=5, cutoff=0.6)
    if close and difflib.SequenceMatcher(None, q, close[0]).ratio() >= 0.85 \
            and not _NOT_THE_APP.search(by[close[0]]["name"]):      # a typo, not a different app
        return by[close[0]], [by[c]["name"] for c in close[1:]]
    return None, [by[c]["name"] for c in close]


def _app_path(name: str) -> str | None:
    """Programs that register themselves with Windows (what Win+R uses), for
    apps missing from the Start menu."""
    import winreg
    q = _fold(name)
    stems = {q.replace(" ", ""), q.split()[-1] if q else "", APP_ALIASES.get(q, q).split()[-1]}
    for stem in filter(None, stems):
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{stem}.exe") as k:
                    path = str(winreg.QueryValue(k, None) or "").strip('"')
                    if path and os.path.isfile(path):
                        return path
            except OSError:
                continue
    return None


def _running(name: str) -> Win | None:
    """An open window that is clearly this app (exact or leading match only)."""
    q = _fold(name)
    alias = APP_ALIASES.get(q, q)
    for w in list_windows():
        a, t = _fold(w.app), _fold(w.title)
        if a in (q, alias, alias.split()[-1]) or t == q or t.startswith(q + " ") or t.endswith(" " + alias):
            return w
    return None


def _new_window(before: set[int], seconds: float) -> Win | None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(0.25)
        fresh = [w for w in list_windows() if w.hwnd not in before]
        if fresh:
            return fresh[0]
    return None


def open_app(name: str, new_window: bool = False) -> str:
    _need_windows()
    dpi_aware()
    if not str(name or "").strip():
        raise ComputerError("Say which app.")
    if not new_window:
        w = _running(name)
        if w:
            if not focus(w.hwnd):
                raise ComputerError(f"{w.label()} is already open, but Windows wouldn't bring it to the front.")
            return f"{w.label()} was already open; it's in front now."
    app, others = find_app(name)
    before = {w.hwnd for w in list_windows()}
    try:
        if app:
            label = app["name"]
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app['id']}"], creationflags=_NO_WINDOW)
        else:
            exe = _app_path(name)
            if not exe:
                hint = f" Closest in the Start menu: {', '.join(others)}." if others else ""
                raise ComputerError(f"I can't find an app called \u201c{name}\u201d.{hint}")
            label = Path(exe).stem
            os.startfile(exe)
    except OSError as e:
        raise ComputerError(f"Windows wouldn't start it ({e}).")
    w = _new_window(before, 8.0)
    if w:
        return f"Opened {label}: {w.label()} is up."
    return (f"Asked Windows to open {label}. No new window yet: it may still be starting, "
            f"or it runs in the tray.")


# ---- files and links -------------------------------------------------------------------

URL_SCHEMES = ("http", "https", "mailto", "ms-settings")


def is_url(target: str) -> bool:
    return bool(re.match(r"^[a-z][a-z0-9+.-]+:", target.strip(), re.I)) and not re.match(r"^[a-z]:[\\/]", target, re.I)


def resolve_path(target: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(target.strip().strip('"'))))


def open_target(target: str, reveal: bool = False) -> str:
    _need_windows()
    target = str(target or "").strip()
    if not target:
        raise ComputerError("Say what to open.")
    if is_url(target):
        scheme = target.split(":", 1)[0].lower()
        if scheme not in URL_SCHEMES or re.search(r"[\s\x00-\x1f\"<>]", target):
            raise ComputerError(f"I only open web, email and Settings links, not \u201c{scheme}:\u201d links.")
        os.startfile(target)
        return {"mailto": "Started an email in your mail app (nothing is sent until you send it).",
                "ms-settings": "Opened that Settings page."}.get(scheme, "Opened it in your browser.")
    p = resolve_path(target)
    if not p.exists():
        raise ComputerError(f"There's nothing at {p}.")
    if reveal:
        subprocess.Popen(f'explorer.exe /select,"{p}"', creationflags=_NO_WINDOW)
        return f"Showing {p.name} in File Explorer."
    os.startfile(str(p))
    return f"Opened {p.name or p}."


# ---- media keys ---------------------------------------------------------------------

MEDIA_KEYS = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2,
              "mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF}


def media(action: str, steps: int = 1, level: int | None = None) -> str:
    """Media and volume keys, the same as the keys on a keyboard. Each volume
    step is 2 points; set_volume goes to 0 and counts back up, so it lands
    exactly without needing to read the current level."""
    _need_windows()
    action = (action or "").lower()
    if action == "set_volume":
        if level is None:
            raise ComputerError("Say what volume, 0 to 100.")
        level = max(0, min(100, int(level)))
        for _ in range(50):
            _key(0xAE, extended=True)
            _key(0xAE, up=True, extended=True)
        for _ in range(round(level / 2)):
            _key(0xAF, extended=True)
            _key(0xAF, up=True, extended=True)
        return f"Volume set to {round(level / 2) * 2}%."
    if action not in MEDIA_KEYS:
        raise ComputerError(f"Media actions: {', '.join(MEDIA_KEYS)}, set_volume.")
    n = max(1, min(50, int(steps or 1))) if action.startswith("volume") else 1
    vk = MEDIA_KEYS[action]
    for _ in range(n):
        _key(vk, extended=True)
        _key(vk, up=True, extended=True)
    return {"play_pause": "Pressed play/pause.", "next": "Skipped to the next track.",
            "previous": "Went back a track.", "stop": "Stopped playback.", "mute": "Toggled mute.",
            "volume_up": f"Volume up {n * 2} points.", "volume_down": f"Volume down {n * 2} points."}[action]


# ---- the screen ------------------------------------------------------------------------

MAX_EDGE = 1568                 # Claude reads images best at or under this
MAX_PIXELS = 1_150_000


@dataclass
class View:
    scale: float                # picture pixels per screen pixel
    origin: tuple[int, int]     # where the picture's top-left sits on the screen
    size: tuple[int, int]       # the picture's size
    hwnd: int | None
    at: float


_last_view: View | None = None


def _grab_window(hwnd, rect, frame):
    """The window's own pixels, even if something covers it."""
    from PIL import Image
    l, t, r, b = rect
    w, h = r - l, b - t
    if w <= 0 or h <= 0 or not _responds(hwnd):
        return None
    hdc_win = user32.GetWindowDC(hwnd)
    hdc = gdi32.CreateCompatibleDC(hdc_win)
    bmp = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
    old = gdi32.SelectObject(hdc, bmp)
    try:
        if not user32.PrintWindow(hwnd, hdc, 2):          # PW_RENDERFULLCONTENT
            return None
        bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * h * 4)
        if not gdi32.GetDIBits(hdc, bmp, 0, h, buf, ctypes.byref(bmi), 0):
            return None
        img = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    finally:
        gdi32.SelectObject(hdc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(hdc)
        user32.ReleaseDC(hwnd, hdc_win)
    fl, ft, fr, fb = frame
    return img.crop((fl - l, ft - t, fr - l, fb - t))


def _copy(rect: tuple, size: tuple[int, int], all_of_it: bool = False) -> bytes:
    """What the screen shows inside rect, at this size, as BGRX. See-through
    windows are only certain to be in it with all_of_it."""
    l, t, r, b = rect
    screen = user32.GetDC(None)
    hdc = gdi32.CreateCompatibleDC(screen)
    bmp = gdi32.CreateCompatibleBitmap(screen, *size)
    old = gdi32.SelectObject(hdc, bmp)
    try:
        gdi32.SetStretchBltMode(hdc, 4)                       # HALFTONE: averages, so one moved pixel changes nothing
        if not gdi32.StretchBlt(hdc, 0, 0, *size, screen, l, t, r - l, b - t, 0x00CC0020 | (0x40000000 if all_of_it else 0)):
            raise ComputerError("Windows wouldn't show me that part of the screen.")
        gdi32.SelectObject(hdc, old)
        info = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), size[0], -size[1], 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(size[0] * size[1] * 4)
        if not gdi32.GetDIBits(hdc, bmp, 0, size[1], buf, ctypes.byref(info), 0):
            raise ComputerError("Windows wouldn't show me that part of the screen.")
        return buf.raw
    finally:
        gdi32.SelectObject(hdc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(hdc)
        user32.ReleaseDC(None, screen)


def glimpse(rect: tuple) -> list[int]:
    """A spot on the screen as 64 shades of grey: enough to tell whether it
    still shows the same thing, and nothing anyone could read."""
    raw = _copy(rect, (8, 8))
    return [(raw[i] + raw[i + 1] + raw[i + 2]) // 3 for i in range(0, len(raw), 4)]


def _blank(img) -> bool:
    lo, hi = img.convert("L").getextrema()
    return hi < 12 or lo == hi


def lit() -> None:
    """Light the "looking at your screen" sign."""
    if ON_LOOK:
        try:
            ON_LOOK()
        except Exception:
            pass


def window_picture(w: Win):
    """(the window as a picture, where its top-left is on the screen, whether
    it had to be taken from the screen, with anything covering it)."""
    from PIL import ImageGrab
    rect = wintypes.RECT()
    user32.GetWindowRect(w.hwnd, ctypes.byref(rect))
    frame = _frame(w.hwnd)
    img = _grab_window(w.hwnd, (rect.left, rect.top, rect.right, rect.bottom), frame)
    covered = img is None or _blank(img)
    if covered:
        img = ImageGrab.grab(bbox=frame, all_screens=True)
    return img, frame[:2], covered


def look(window: str | None = None) -> tuple[str, bytes, str]:
    """(a note for Claude, the image bytes, the image type)."""
    global _last_view
    _need_windows()
    dpi_aware()
    from PIL import Image, ImageGrab
    note = ""
    target: Win | None = None
    if window:
        target, _ = find_window(window)
        if target.minimized:
            raise ComputerError(f"{target.label()} is minimized; restore it first, then look.")
    lit()
    if target:
        img, origin, covered = window_picture(target)
        if covered:
            note = " It was taken from the screen, so anything covering the window shows too."
        what = target.label()
    else:
        img = ImageGrab.grab(all_screens=True)
        origin = (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77))    # virtual screen's top-left
        what = "the whole screen"
    full = img.size
    scale = min(1.0, MAX_EDGE / max(full), (MAX_PIXELS / (full[0] * full[1])) ** 0.5)
    if scale < 1.0:
        img = img.resize((max(1, round(full[0] * scale)), max(1, round(full[1] * scale))), Image.LANCZOS)
    img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=False)
    mime = "image/png"
    if buf.tell() > 1_500_000:
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=85)
        mime = "image/jpeg"
    _last_view = View(scale, (int(origin[0]), int(origin[1])), img.size, target.hwnd if target else None,
                      time.monotonic())
    front = next((w for w in list_windows() if w.focused), None)
    text = (f"This is {what}, {full[0]}x{full[1]} screen pixels, shown at {img.size[0]}x{img.size[1]}."
            f"{note} In front: {front.label() if front else 'nothing'}. To click something here, use click "
            f"with x and y measured in THIS picture; look again first if anything may have changed.")
    return text, buf.getvalue(), mime


def _send(inputs: list) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _mouse(flags: int) -> INPUT:
    """flags: 2 and 4 are the main button going down and up, 8 and 16 the
    other one. With the buttons swapped, Windows wants to hear it the other
    way round."""
    if flags & 0x1E and user32.GetSystemMetrics(23):
        flags = flags << 2 if flags & 0x6 else flags >> 2
    return INPUT(type=0, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, 0, flags, 0, 0)))


def _root_at(x: int, y: int) -> int | None:
    h = user32.WindowFromPoint(wintypes.POINT(x, y))
    return user32.GetAncestor(h, 3) if h else None        # GA_ROOTOWNER: a dialog counts as its app


def _not_own_at(x: int, y: int) -> None:
    root = _root_at(x, y)
    w = next((w for w in list_windows() if w.hwnd == root), None) if root else None
    if w and is_own(w):
        raise ComputerError(OWN)
    if w:
        _within_reach(w)


def click_point(w: Win, x: int, y: int) -> None:
    """One left click at a point on the screen, only if it's this window that's there."""
    root = _root_at(x, y)
    if root not in (w.hwnd, user32.GetAncestor(w.hwnd, 3)):
        raise ComputerError("something else is covering that spot, so I didn't click")
    _within_reach(w)
    user32.SetCursorPos(x, y)
    time.sleep(0.03)
    _send([_mouse(0x2), _mouse(0x4)])


def spot(x: float, y: float) -> tuple[int, int, int | None, float]:
    """A point in the last picture: (x and y on the screen, the window it was
    a picture of, picture pixels per screen pixel). The window is brought to
    the front."""
    v = _last_view
    if v is None or time.monotonic() - v.at > 600:
        raise ComputerError("Look at the screen first, so I know where things are.")
    if not (0 <= x < v.size[0] and 0 <= y < v.size[1]):
        raise ComputerError(f"({x:g}, {y:g}) is outside the last picture ({v.size[0]}x{v.size[1]}).")
    if v.hwnd:
        if not user32.IsWindow(v.hwnd):
            raise ComputerError("That window has closed since I looked.")
        if _frame(v.hwnd)[:2] != v.origin:
            raise ComputerError("That window has moved since I looked; look again.")
        if not focus(v.hwnd):
            raise ComputerError("Couldn't bring that window to the front.")
    return v.origin[0] + round(x / v.scale), v.origin[1] + round(y / v.scale), v.hwnd, v.scale


def click(x: float, y: float, button: str = "left", double: bool = False) -> str:
    _need_windows()
    dpi_aware()
    sx, sy, _, _ = spot(x, y)
    _not_own_at(sx, sy)
    down, up = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}.get(button, (0x2, 0x4))
    user32.SetCursorPos(sx, sy)
    time.sleep(0.03)
    for i in range(2 if double else 1):
        _send([_mouse(down), _mouse(up)])
        if double and i == 0:
            time.sleep(0.06)
    return f"{'Double-c' if double else 'C'}licked ({button}) at screen point {sx},{sy}."


# ---- the keyboard ------------------------------------------------------------------------

_NAMED = {"enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
          "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
          "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22, "up": 0x26, "down": 0x28,
          "left": 0x25, "right": 0x27, "printscreen": 0x2C, "menu": 0x5D, "apps": 0x5D}
_MODS = {"ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "windows": 0x5B}
_EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5D}


def parse_keys(keys: str) -> list[tuple[list[int], int | None]]:
    """'ctrl+shift+t enter' -> [([ctrl, shift], T), ([], Enter)]."""
    combos = []
    for chunk in re.split(r"[\s,]+", str(keys or "").strip()):
        if not chunk:
            continue
        parts = [p for p in chunk.lower().split("+") if p] or ["+"]
        mods, main = [], None
        for p in parts:
            if p in _MODS:
                mods.append(_MODS[p])
            elif main is not None:
                raise ComputerError(f"\u201c{chunk}\u201d has two main keys; split it into two presses.")
            elif p in _NAMED:
                main = _NAMED[p]
            elif re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", p):
                main = 0x6F + int(p[1:])
            elif len(p) == 1 and p.isalnum():
                main = ord(p.upper())
            elif len(p) == 1 and WINDOWS:
                code = user32.VkKeyScanW(p)
                if code == -1:
                    raise ComputerError(f"I don't know the key \u201c{p}\u201d.")
                main = code & 0xFF
            else:
                raise ComputerError(f"I don't know the key \u201c{p}\u201d.")
        if main is None and not mods:
            continue
        if main is None:                                  # a lone modifier, like "win"
            main, mods = mods[-1], mods[:-1]
        combos.append((mods, main))
    if not combos:
        raise ComputerError("Say which keys, like ctrl+s or enter.")
    if len(combos) > 20:
        raise ComputerError("That's more than 20 key presses; do it in smaller steps.")
    return combos


def _target(window: str) -> Win:
    w, _ = find_window(window)
    if is_own(w):
        raise ComputerError(OWN)
    _alive(w)
    _within_reach(w)
    if not focus(w.hwnd):
        raise ComputerError(f"Couldn't bring {w.label()} to the front, so I didn't touch the keyboard.")
    time.sleep(0.12)
    return w


def press_keys(window: str, keys: str) -> str:
    _need_windows()
    dpi_aware()
    combos = parse_keys(keys)
    w = _target(window)
    for mods, main in combos:
        if not _front(w.hwnd):
            raise ComputerError(f"Stopped: {w.app} isn't in front any more.")
        for m in mods:
            _key(m, extended=m in _EXTENDED)
        _key(main, extended=main in _EXTENDED)
        _key(main, up=True, extended=main in _EXTENDED)
        for m in reversed(mods):
            _key(m, up=True, extended=m in _EXTENDED)
        time.sleep(0.05)
    return f"Pressed {keys} in {w.label()}."


def copy(text: str) -> None:
    """Put this on the clipboard, in place of what was there."""
    _need_windows()
    k, u = kernel32, user32
    data = str(text).replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le") + b"\0\0"
    owner = u.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, None, None, None, None)      # the clipboard wants to know whose it is
    try:
        for _ in range(20):                     # another program may have it open for a moment
            if u.OpenClipboard(owner):
                break
            time.sleep(0.03)
        else:
            raise ComputerError("Another program is holding on to the clipboard. Try again in a moment.")
        try:
            u.EmptyClipboard()
            mem = k.GlobalAlloc(0x2, len(data))
            at = k.GlobalLock(mem) if mem else None
            if not at:
                raise ComputerError("There wasn't room for that on the clipboard.")
            ctypes.memmove(at, data, len(data))
            k.GlobalUnlock(mem)
            if not u.SetClipboardData(13, mem):          # CF_UNICODETEXT: from here on it's Windows's
                k.GlobalFree(mem)
                raise ComputerError("Windows wouldn't take that for the clipboard.")
        finally:
            u.CloseClipboard()
    finally:
        u.DestroyWindow(owner)


MAX_TYPE = 5000


def type_text(window: str, text: str) -> str:
    _need_windows()
    dpi_aware()
    text = str(text or "")
    if not text:
        raise ComputerError("Nothing to type.")
    if len(text) > MAX_TYPE:
        raise ComputerError(f"That's over {MAX_TYPE} characters; paste it from a file instead.")
    w = _target(window)
    _type(w, text)
    return f"Typed {len(text)} characters into {w.label()}."


def replace_typed(w: Win, text: str) -> None:
    """Select everything in the field the cursor is in, and type over it."""
    if not _front(w.hwnd):
        raise ComputerError("another window came to the front")
    for vk, up in ((0x11, False), (0x41, False), (0x41, True), (0x11, True), (0x2E, False), (0x2E, True)):
        _key(vk, up=up, extended=vk in _EXTENDED)          # ctrl+a, delete
    _type(w, text)


def _type(w: Win, text: str, stop=lambda: False) -> None:
    for i, ch in enumerate(text.replace("\r\n", "\n")):
        if stop():
            return
        if i % 20 == 0 and not _front(w.hwnd):
            raise ComputerError(f"Stopped after {i} characters: another window came to the front.")
        if ch in "\n\t":
            vk = 0x0D if ch == "\n" else 0x09
            _key(vk)
            _key(vk, up=True)
        else:
            units = ch.encode("utf-16-le")
            for j in range(0, len(units), 2):
                code = int.from_bytes(units[j:j + 2], "little")
                _send([INPUT(type=1, u=_INPUTUNION(ki=KEYBDINPUT(0, code, 0x4, 0, 0))),
                       INPUT(type=1, u=_INPUTUNION(ki=KEYBDINPUT(0, code, 0x4 | 0x2, 0, 0)))])
        time.sleep(0.004)
