"""The desktop app: a tray icon, a floating companion, and the full window.

    pythonw -m chronos desktop [--background]

The shell is light and never touches the GPU. It runs the engine
(`chronos talk --no-browser`) as a child process inside a Windows job object,
so the engine can't outlive the app, and restarts it if it crashes. Both
windows are Edge WebView2 (pywebview) pages served by the engine itself, so
the desktop app and the browser face are one design.

The engine gets this launch's face token from the shell (CHRONOS_FACE_TOKEN),
so a restarted engine accepts the pages that are already open.

The shell also looks after updates (update.py): it restarts the engine into a
new version when you've been quiet a while, watches that it stays up, and
goes back to the old version if it doesn't.
"""
from __future__ import annotations

import ctypes
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from chronos.config import FACE_DIR, ROOT, STATE_DIR, load
from chronos.log import log

QUIET_FOR_S = 180                 # leave this much peace before restarting for an update
COME_UP_S = 900                   # a new version may have to download a model first
PREFS_FILE = STATE_DIR / "desktop.json"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_ID = "Chronos"
LAUNCHER = ROOT / "Chronos.pyw"


# ---- preferences (window positions, always-on-top) ---------------------------
def load_prefs() -> dict:
    try:
        return json.loads(PREFS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_prefs(prefs: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        PREFS_FILE.write_text(json.dumps(prefs, indent=1), encoding="utf-8")
    except OSError:
        pass


# ---- launch at login (HKCU Run; visible in Task Manager > Startup apps) ------
def pythonw() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def autostart_command() -> str:
    return f'"{pythonw()}" "{LAUNCHER}" --background'


def autostart_enabled() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_ID)
            return True
    except OSError:
        return False


def set_autostart(on: bool) -> bool:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_ID, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, APP_ID)
            except FileNotFoundError:
                pass
    log(f"[desktop] launch at login {'on' if on else 'off'}")
    return autostart_enabled()


# ---- one desktop app at a time ----------------------------------------------
class SingleInstance:
    """A named mutex says whether the app is running; a named event lets a
    second launch ask the first to show itself, then exit."""
    def __init__(self, name: str = "ChronosDesktop"):
        k = ctypes.windll.kernel32
        k.CreateMutexW.restype = ctypes.c_void_p
        k.CreateEventW.restype = ctypes.c_void_p
        self._k = k
        self._mutex = k.CreateMutexW(None, False, f"Local\\{name}")
        self.first = ctypes.GetLastError() != 183            # ERROR_ALREADY_EXISTS
        self._event = k.CreateEventW(None, False, False, f"Local\\{name}Show")

    def release(self) -> None:
        """Let a fresh copy of the app (after an update) be the first one."""
        self._k.CloseHandle(ctypes.c_void_p(self._mutex))

    def signal_show(self) -> None:
        self._k.SetEvent(ctypes.c_void_p(self._event))

    def on_show(self, callback) -> None:
        def wait():
            while True:
                if self._k.WaitForSingleObject(ctypes.c_void_p(self._event), 0xFFFFFFFF) == 0:
                    callback()
        threading.Thread(target=wait, name="desktop-show", daemon=True).start()


def join_kill_on_close_job():
    """Put this process in a job that kills everything in it when the app's
    handle closes, including on a crash. Children are born into the job, so
    the engine (and the venv launcher's real interpreter under it, and its
    Claude process) can never outlive the app. Returns the handle: keep it."""
    k = ctypes.windll.kernel32
    k.GetCurrentProcess.restype = ctypes.c_void_p
    job = _kill_on_close_job()
    if not k.AssignProcessToJobObject(ctypes.c_void_p(job), ctypes.c_void_p(k.GetCurrentProcess())):
        log(f"[desktop] couldn't join the job object (error {ctypes.GetLastError()})")
    return job


def _kill_on_close_job():
    k = ctypes.windll.kernel32
    k.CreateJobObjectW.restype = ctypes.c_void_p
    job = k.CreateJobObjectW(None, None)

    class LIMIT(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32),
                    ("SchedulingClass", ctypes.c_uint32)]

    class IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

    class EXT(ctypes.Structure):
        _fields_ = [("Basic", LIMIT), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    info = EXT()
    info.Basic.LimitFlags = 0x2000                            # KILL_ON_JOB_CLOSE
    k.SetInformationJobObject(ctypes.c_void_p(job), 9, ctypes.byref(info), ctypes.sizeof(info))
    return job


# ---- the engine --------------------------------------------------------------
class Engine:
    """Runs `chronos talk --no-browser` and keeps it running. A clean exit
    (exit code 0: "goodbye Chronos", or Quit) ends the app; a crash restarts
    the engine, up to three times in two minutes. Restarts nobody asked for
    are silent: no greeting out of nowhere at three in the morning."""
    def __init__(self, port: int, token: str, on_event):
        self.port = port
        self.token = token
        self.on_event = on_event        # ("ready"|"restarting"|"failed"|"exited", detail)
        self.proc: subprocess.Popen | None = None
        self.stopping = False
        self._crashes: list[float] = []
        # Engines stopped on purpose. Their exit is never news, however late
        # the thread watching them wakes up: it used to be able to mistake a
        # restart for "goodbye" and close the whole app.
        self._dismissed: list[subprocess.Popen] = []
        self._one_at_a_time = threading.RLock()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def page(self, path: str = "") -> str:
        """A page for one of the app's own windows, with the key to it. (What
        follows a # stays in the window: it's never sent or logged.)"""
        return f"{self.url}{path}#k={self.token}"

    def state(self) -> dict | None:
        try:
            req = urllib.request.Request(self.url + "state", headers={"X-Chronos-Token": self.token})
            with urllib.request.urlopen(req, timeout=1.5) as r:
                return json.loads(r.read()) if r.status == 200 else None
        except Exception:
            return None

    def alive(self) -> bool:
        return self.state() is not None

    def _take_over(self) -> bool:
        """Chronos is already running some other way (chronos.bat console, an
        older window). There's only ever one: ask that one to close."""
        from chronos import window
        log("[desktop] another Chronos is running; taking over from it")
        window.ask_running("/quit", {"quiet": True})
        for _ in range(80):
            if not self.alive():
                time.sleep(0.5)          # let it finish letting go of the microphone and the port
                return True
            time.sleep(0.25)
        log("[desktop] the other Chronos didn't close")
        return False

    def start(self, quiet: bool = False) -> None:
        if self.alive() and not self._take_over():
            self.on_event("failed", "another Chronos is running and won't close")
            return
        env = dict(os.environ, CHRONOS_FACE_TOKEN=self.token, CHRONOS_DESKTOP="1")
        env.pop("CHRONOS_QUIET_START", None)
        if quiet:
            env["CHRONOS_QUIET_START"] = "1"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        extra = os.environ.get("CHRONOS_ENGINE_ARGS", "").split()      # testing: --mute --text
        self.proc = subprocess.Popen([pythonw(), "-m", "chronos", "talk", "--no-browser", *extra], cwd=str(ROOT),
                                     env=env, creationflags=flags, close_fds=True)
        log(f"[desktop] engine started (pid {self.proc.pid})")
        threading.Thread(target=self._watch, args=(self.proc,), name="desktop-engine", daemon=True).start()
        threading.Thread(target=self._wait_ready, args=(self.proc,), daemon=True).start()

    def _wait_ready(self, proc) -> None:
        t = time.time()
        while time.time() - t < 90 and proc.poll() is None:
            if self.alive():
                self.on_event("ready", f"{time.time() - t:.1f}s")
                return
            time.sleep(0.25)

    def _watch(self, proc) -> None:
        code = proc.wait()
        with self._one_at_a_time:        # a restart in progress finishes first
            if self.stopping or proc is not self.proc or proc in self._dismissed:
                return
        if code == 0:
            log("[desktop] engine exited cleanly; closing the app")
            self.on_event("exited", "")
            return
        now = time.time()
        self._crashes = [c for c in self._crashes if now - c < 120] + [now]
        if len(self._crashes) > 3:
            log(f"[desktop] engine crashed {len(self._crashes)} times in two minutes; giving up")
            self.on_event("failed", f"exit code {code}")
            return
        log(f"[desktop] engine exited with code {code}; restarting")
        self.on_event("restarting", f"exit code {code}")
        time.sleep(1.5 * len(self._crashes))
        with self._one_at_a_time:
            if not self.stopping and proc is self.proc:
                self.start(quiet=True)

    def post(self, path: str, body: dict | None = None, timeout: float = 3) -> bool:
        req = urllib.request.Request(self.url + path.lstrip("/"), data=json.dumps(body or {}).encode(),
                                     headers={"Content-Type": "application/json", "X-Chronos-Token": self.token},
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status == 200
        except Exception:
            return False

    def stop(self, timeout: float = 10, quiet: bool = False) -> None:
        self.stopping = True
        proc = self.proc
        if proc is None:
            return
        self._dismissed = [p for p in self._dismissed if p.poll() is None] + [proc]
        if proc.poll() is not None:
            return
        self.post("/quit", {"quiet": quiet})
        try:
            proc.wait(timeout)
        except subprocess.TimeoutExpired:
            log("[desktop] engine didn't stop in time; terminating it")
            proc.terminate()

    def restart(self, quiet: bool = False) -> None:
        with self._one_at_a_time:
            self.stop(quiet=quiet)
            self.stopping = False
            self._crashes.clear()
            self.start(quiet=quiet)


# ---- the shell ---------------------------------------------------------------
class Shell:
    COMPANION = (340, 440)

    def __init__(self, background: bool = False):
        self.cfg = load()
        self.prefs = load_prefs()
        self.background = background
        self.quitting = False
        self.engine = Engine(int(self.cfg.get("face_port", 8790)),
                             secrets.token_urlsafe(24), self._engine_event)
        self.companion = None
        self.main = None
        self.icon = None
        self.version = ""               # the version this app itself is running
        self._probation = 0             # which new version is being watched (0: none)
        self._probation_crashes = 0

    # pages call these through window.pywebview.api
    def api_for(self, role: str):
        shell = self

        class Api:
            def expand(self):
                shell.show_main()

            def compact(self):
                shell.show_companion()
                if shell.main:
                    shell.main.hide()

            def hide(self):
                (shell.companion if role == "companion" else shell.main).hide()

            def quit(self):
                threading.Thread(target=shell.quit, daemon=True).start()

            def key(self):               # only this app's own windows can ask
                return shell.engine.token

            def info(self):
                return {"desktop": True, "role": role, "on_top": shell.on_top,
                        "autostart": autostart_enabled()}

            def set_on_top(self, on):
                shell.set_on_top(bool(on))
                return shell.on_top

            def set_autostart(self, on):
                return set_autostart(bool(on))

            def restart_engine(self):
                threading.Thread(target=shell.engine.restart, daemon=True).start()
        return Api()

    @property
    def on_top(self) -> bool:
        return bool(self.prefs.get("on_top", True))

    def set_on_top(self, on: bool) -> None:
        self.prefs["on_top"] = on
        save_prefs(self.prefs)
        if self.companion:
            self.companion.on_top = on
        if self.icon:
            self.icon.update_menu()

    # ---- windows ----------------------------------------------------------------
    def _companion_pos(self):
        import webview
        pos = self.prefs.get("companion_pos")
        if pos:
            return pos
        try:
            s = webview.screens[0]
            return [s.width - self.COMPANION[0] - 24, s.height - self.COMPANION[1] - 72]
        except Exception:
            return [None, None]

    def make_windows(self) -> None:
        import webview
        x, y = self._companion_pos()
        hidden = self.background
        self.companion = webview.create_window(
            "Chronos", self.engine.page("?view=companion"), js_api=self.api_for("companion"),
            width=self.COMPANION[0], height=self.COMPANION[1], x=x, y=y, frameless=True, easy_drag=False,
            resizable=False, on_top=self.on_top, hidden=hidden, background_color="#06080b", shadow=True)
        size = self.prefs.get("main_size") or [1240, 820]
        self.main = webview.create_window(
            "Chronos", self.engine.page("app"), js_api=self.api_for("main"), width=size[0], height=size[1],
            min_size=(900, 600), hidden=True, background_color="#06080b")
        for w in (self.companion, self.main):
            w.events.closing += (lambda win=w: self._closing(win))
        self.companion.events.moved += self._companion_moved
        self.main.events.resized += self._main_resized

    def _closing(self, win):
        if self.quitting:
            return True
        win.hide()                       # closing a window hides it; Quit is in the tray
        return False

    def _companion_moved(self, x, y):
        self.prefs["companion_pos"] = [x, y]
        save_prefs(self.prefs)

    def _main_resized(self, w, h):
        self.prefs["main_size"] = [w, h]
        save_prefs(self.prefs)

    def show_companion(self) -> None:
        if self.companion:
            self.companion.show()
            self.companion.restore()

    def show_main(self) -> None:
        if self.main:
            self.main.show()
            self.main.restore()

    # ---- tray -------------------------------------------------------------------
    def make_tray(self) -> None:
        import pystray
        from PIL import Image
        try:
            image = Image.open(FACE_DIR / "chronos.ico")
        except Exception:
            image = Image.new("RGBA", (64, 64), (90, 200, 230, 255))
        item = pystray.MenuItem
        menu = pystray.Menu(
            item("Open Chronos", lambda: self.show_main(), default=True),
            item("Show companion", lambda: self.show_companion()),
            item("Hide windows", lambda: self.hide_all()),
            pystray.Menu.SEPARATOR,
            item("Companion always on top", lambda: self.set_on_top(not self.on_top),
                 checked=lambda i: self.on_top),
            item("Launch at login", lambda: self._toggle_autostart(), checked=lambda i: autostart_enabled()),
            item("Restart engine", lambda: threading.Thread(target=self.engine.restart, daemon=True).start()),
            pystray.Menu.SEPARATOR,
            item("Quit Chronos", lambda: threading.Thread(target=self.quit, daemon=True).start()))
        self.icon = pystray.Icon(APP_ID, image, "Chronos: starting", menu)
        self.icon.run_detached()

    def _toggle_autostart(self) -> None:
        try:
            set_autostart(not autostart_enabled())
        except OSError as e:
            log(f"[desktop] launch at login: {e!r}")
        self.icon.update_menu()

    def hide_all(self) -> None:
        for w in (self.companion, self.main):
            if w:
                w.hide()

    def notify(self, text: str) -> None:
        try:
            if self.icon:
                self.icon.title = f"Chronos: {text}"[:120]
                self.icon.notify(text, "Chronos")
        except Exception:
            pass

    # ---- engine events ----------------------------------------------------------
    def _engine_event(self, kind: str, detail: str) -> None:
        log(f"[desktop] engine {kind} {detail}")
        if self._probation and kind in ("restarting", "failed"):
            self._probation_crashes += 1
            if self._probation_crashes >= 2 or kind == "failed":
                threading.Thread(target=self._go_back, args=("the engine kept stopping",), daemon=True).start()
                return
        if kind == "ready":
            if self.icon:
                self.icon.title = "Chronos"
        elif kind == "restarting":
            self.notify("The engine stopped unexpectedly; restarting it.")
        elif kind == "failed":
            self.notify("The engine keeps stopping. Open Chronos > Health, or run chronos.bat doctor.")
        elif kind == "exited":
            threading.Thread(target=self.quit, args=(False,), daemon=True).start()

    def quit(self, stop_engine: bool = True) -> None:
        if self.quitting:
            return
        self.quitting = True
        log("[desktop] quitting")
        try:
            from chronos import update
            update.closed_normally()
        except Exception as e:
            log(f"[desktop] {e!r}")
        if stop_engine:
            self.engine.stop()
        for w in (self.main, self.companion):
            try:
                if w:
                    w.destroy()
            except Exception:
                pass
        try:
            if self.icon:
                self.icon.stop()
        except Exception:
            pass

    # ---- updates ----------------------------------------------------------------
    def _engine_idle(self) -> bool:
        """Nothing going on, and nothing has been for a few minutes (a pause
        between two things you say isn't the end of the conversation)."""
        s = self.engine.state()
        return bool(s and s.get("state") == "idle" and not s.get("pending") and not s.get("activity")
                    and float(s.get("quiet_s") or 0) >= QUIET_FOR_S)

    def _update_loop(self) -> None:
        while not self.quitting:
            try:
                self._update_once()
            except Exception as e:           # one bad check must never end the checking
                log(f"[desktop] update check failed: {e!r}")

    def _update_once(self) -> None:
        """Every 20 minutes: anything new on GitHub, and does it work? Then
        restart the engine into it at the next quiet moment, without a sound."""
        from chronos import update
        self._sleep(update.CHECK_EVERY_S)
        if self.quitting or self._probation or not load().get("auto_update", True):
            return
        r = update.check_and_pull()
        if not r.get("updated"):
            return
        r = update.apply(r)
        if not r.get("updated"):
            if r.get("undone"):
                self.notify("An update didn't pass its checks here, so I kept the version that works.")
            return
        while not self.quitting and not self._engine_idle():
            self._sleep(10)
        if self.quitting:
            return
        log(f"[desktop] updated to {r['to']}; restarting the engine")
        self.watch_new_version()
        self.engine.restart(quiet=True)
        self.notify("Chronos updated. Quit and reopen it to finish the update." if r.get("shell") else
                    "Chronos updated itself.")

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while not self.quitting and time.monotonic() < end:
            time.sleep(min(1.0, max(0.0, end - time.monotonic())))

    def watch_new_version(self) -> None:
        """A version that hasn't proved itself is running: keep it once it has
        come up and stayed up, or go back."""
        from chronos import update
        if update.record().get("status") != "trying":
            return
        self._probation += 1
        self._probation_crashes = 0
        threading.Thread(target=self._watch_new_version, args=(self._probation,), name="desktop-probation",
                         daemon=True).start()

    def _watch_new_version(self, this: int) -> None:
        from chronos import update
        started, up_since = time.monotonic(), None
        while not self.quitting and self._probation == this:
            self._sleep(2)
            up = bool(((self.engine.state() or {}).get("info") or {}).get("up"))
            up_since = (up_since or time.monotonic()) if up else None
            if up_since and time.monotonic() - up_since >= update.PROBATION_S:
                self._probation = 0
                if not update.keep(self.version):
                    log("[desktop] the engine's half of the update works; the app's half starts next time it opens")
                return
            if not up_since and time.monotonic() - started > COME_UP_S:
                self._go_back("the engine never came up")
                return

    def _go_back(self, why: str) -> None:
        from chronos import update
        if not self._probation or self.quitting:
            return
        self._probation = 0
        if update.undo(why):
            self.engine.restart(quiet=True)
            self.notify("An update didn't work, so I went back to the version before it.")
        else:
            self.notify("An update isn't working and I couldn't undo it. Run chronos.bat doctor.")

    # ---- run --------------------------------------------------------------------
    def run(self) -> int:
        import webview
        if sys.platform == "win32":
            self._job = join_kill_on_close_job()
        self.engine.start()
        self.make_windows()
        self.make_tray()
        threading.Thread(target=self._update_loop, name="desktop-update", daemon=True).start()
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        webview.start(gui="edgechromium", private_mode=True, debug=bool(os.environ.get("CHRONOS_DEBUG")))
        self.quit()                      # the last window closed some other way
        return 0


def _hand_over(background: bool) -> int:
    """Start the app again on the new code, and stay long enough to see it
    stand up. If it falls over straight away, go back and start the old one."""
    from chronos import update
    args = [pythonw(), "-m", "chronos", "desktop"] + (["--background"] if background else [])
    env = dict(os.environ, CHRONOS_JUST_UPDATED="1")
    proc = subprocess.Popen(args, cwd=str(ROOT), env=env, close_fds=True)
    try:
        code = proc.wait(30)
    except subprocess.TimeoutExpired:
        return 0
    if code != 0 and update.undo(f"the app closed straight away (exit code {code})"):
        subprocess.Popen(args, cwd=str(ROOT), env=env, close_fds=True)
    return 0


def run(background: bool = False) -> int:
    inst = SingleInstance()
    if not inst.first:
        inst.signal_show()               # already running: bring it up instead
        return 0
    from chronos import update
    try:
        if update.starting():            # this version has had its chances
            inst.release()
            return _hand_over(background)
        if load().get("auto_update", True) and not os.environ.get("CHRONOS_JUST_UPDATED"):
            r = update.check_and_pull()
            if r.get("updated"):
                r = update.apply(r)
            log(f"[desktop] update check: {r.get('why')}")
            if r.get("updated") and r.get("shell"):
                inst.release()           # this very file changed: start the new version instead
                return _hand_over(background)
    except Exception as e:
        log(f"[desktop] update check failed: {e!r}")
    try:
        update.ensure_requirements()     # new packages, however the code arrived
    except Exception as e:
        log(f"[desktop] installing requirements failed: {e!r}")
    shell = Shell(background=background)
    shell.version = update.version()
    inst.on_show(lambda: (shell.show_companion(), shell.show_main()))
    shell.watch_new_version()
    return shell.run()
