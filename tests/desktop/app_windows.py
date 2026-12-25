"""Opens the desktop app's real windows (without the engine), pushes them
about, and prints what happened. Run by test_real_app.py."""
import ctypes
import json
import sys
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import webview  # noqa: E402

from chronos import config  # noqa: E402

config.STATE_DIR = Path(sys.argv[1])                 # before the rest, which works out from it where things go
from chronos import desktop, shown, update  # noqa: E402

update.closed_normally = lambda *a: out.__setitem__("closed_normally", True)
out: dict = {}
u = ctypes.WinDLL("user32")
u.SendMessageW.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
u.SendMessageW.restype = ctypes.c_ssize_t


def rect(w):
    r = wintypes.RECT()
    u.GetWindowRect(ctypes.c_void_p(w.native.Handle.ToInt64()), ctypes.byref(r))
    return [r.left, r.top, r.right, r.bottom]


def until(pred, s=10):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(.05)
    return False


def saved():
    return json.loads(desktop.PREFS_FILE.read_text(encoding="utf-8"))


def go(shell):
    try:
        main, comp = shell.main, shell.companion
        until(lambda: main.native is not None and comp.native is not None, 30)
        main.events.shown.wait(30)
        work = wintypes.RECT()
        u.SystemParametersInfoW(0x30, 0, ctypes.byref(work), 0)
        out["work"] = [work.left, work.top, work.right, work.bottom]
        out["companion"] = rect(comp)
        hwnd = ctypes.c_void_p(main.native.Handle.ToInt64())

        shell.show_main()
        time.sleep(.5)
        out["main"] = rect(main)
        u.ShowWindow(hwnd, 6)                                   # minimised, by its own button
        until(lambda: u.IsIconic(hwnd))
        time.sleep(1.2)
        out["size_after_minimising"] = saved().get("main_size")
        shell.show_main()
        out["comes_back"] = until(lambda: not u.IsIconic(hwnd))
        u.ShowWindow(hwnd, 3)                                   # maximised
        until(lambda: u.IsZoomed(hwnd))
        time.sleep(1.2)
        out["prefs_maximised"] = saved()
        u.SendMessageW(hwnd, 0x10, 0, 0)                        # its X
        out["x_hides"] = until(lambda: not u.IsWindowVisible(hwnd)) and bool(u.IsWindow(hwnd))
        shell.show_main()
        time.sleep(.5)
        out["still_maximised"] = bool(u.IsZoomed(hwnd))

        ch = ctypes.c_void_p(comp.native.Handle.ToInt64())
        for i in range(60):                                     # a drag
            u.SetWindowPos(ch, None, 100 + i, 120 + i, 0, 0, 0x15)
        time.sleep(1.2)
        out["dragged_to"] = saved().get("companion_pos")
        out["tmp_left"] = desktop.PREFS_FILE.with_suffix(".tmp").exists()
        u.SetWindowPos(ch, None, 30000, 100, 0, 0, 0x15)        # on a screen that has gone
        time.sleep(.3)
        shell.show_companion()
        time.sleep(.3)
        out["found_again"] = rect(comp)

        # the talk key was tapped twice: the companion comes to the front, to type in
        comp.hide()
        until(lambda: not u.IsWindowVisible(ch))
        out["asked"] = shown.open_box()
        out["ask_box"] = until(lambda: u.IsWindowVisible(ch) and u.GetForegroundWindow() == comp.native.Handle.ToInt64())

        out["may_shut_down"] = u.SendMessageW(hwnd, 0x11, 0, -0x80000000)      # Windows: may I log you off?
        until(lambda: out.get("closed_normally"))
        out["alive_if_called_off"] = bool(u.IsWindow(hwnd))
    except Exception as e:
        out["error"] = repr(e)
    finally:
        shell.quit()


shell = desktop.Shell()
inst = desktop.SingleInstance()
inst.on_ask(shell.ask_here)
shell.make_windows()
webview.start(go, (shell,), gui="edgechromium", private_mode=True)
print("RESULT " + json.dumps(out), flush=True)
