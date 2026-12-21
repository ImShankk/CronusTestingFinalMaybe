"""The desktop app: a tray icon, a floating companion, and the full window.

    pythonw -m chronos desktop [--background]

The shell is light and never touches the GPU. It runs the engine
(`chronos talk --no-browser`) as a child process inside a Windows job object,
so the engine can't outlive the app, and restarts it if it crashes. Both
windows are Edge WebView2 (pywebview) pages served by the engine itself, so
the desktop app and the browser face are one design.

The engine gets this launch's face token from the shell (CHRONOS_FACE_TOKEN),
so a restarted engine accepts the pages that are already open.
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

FACE_FILE = STATE_DIR / "face.json"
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
    the engine, up to three times in two minutes."""
    def __init__(self, port: int, token: str, on_event):
        self.port = port
        self.token = token
        self.on_event = on_event        # ("ready"|"restarting"|"failed"|"exited", detail)
        self.proc: subprocess.Popen | None = None
        self.attached = False           # an engine that was already running (not ours)
        self.stopping = False
        self._crashes: list[float] = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def alive(self) -> bool:
        try:
            with urllib.request.urlopen(self.url + "state", timeout=1.5) as r:
                return r.status == 200
        except Exception:
            return False

    def start(self) -> None:
        if self.alive():                 # started some other way: use it, don't own it
            try:
                info = json.loads(FACE_FILE.read_text(encoding="utf-8"))
                self.token = info.get("token") or self.token
            except (OSError, ValueError):
                pass
            self.attached = True
            log("[desktop] attached to a running engine")
            self.on_event("ready", "attached")
            return
        env = dict(os.environ, CHRONOS_FACE_TOKEN=self.token, CHRONOS_DESKTOP="1")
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
        if self.stopping or proc is not self.proc:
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
        if not self.stopping:
            self.start()

    def post(self, path: str, body: dict | None = None, timeout: float = 3) -> bool:
        req = urllib.request.Request(self.url + path.lstrip("/"), data=json.dumps(body or {}).encode(),
                                     headers={"Content-Type": "application/json", "X-Chronos-Token": self.token},
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status == 200
        except Exception:
            return False

    def stop(self, timeout: float = 10) -> None:
        self.stopping = True
        if self.attached:
            return                       # not ours to stop
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        self.post("/quit")
        try:
            proc.wait(timeout)
        except subprocess.TimeoutExpired:
            log("[desktop] engine didn't stop in time; terminating it")
            proc.terminate()

    def restart(self) -> None:
        self.stop()
        self.stopping = False
        self._crashes.clear()
        self.attached = False
        self.start()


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
            "Chronos", self.engine.url + "?view=companion", js_api=self.api_for("companion"),
            width=self.COMPANION[0], height=self.COMPANION[1], x=x, y=y, frameless=True, easy_drag=False,
            resizable=False, on_top=self.on_top, hidden=hidden, background_color="#06080b", shadow=True)
        size = self.prefs.get("main_size") or [1240, 820]
        self.main = webview.create_window(
            "Chronos", self.engine.url + "app", js_api=self.api_for("main"), width=size[0], height=size[1],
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
        try:
            with urllib.request.urlopen(self.engine.url + "state", timeout=2) as r:
                s = json.loads(r.read())
        except Exception:
            return False
        return s.get("state") == "idle" and not s.get("pending") and not s.get("activity")

    def _update_loop(self) -> None:
        """Every 20 minutes: anything new on GitHub? Take it, then restart
        the engine at the next quiet moment."""
        from chronos import update
        while not self.quitting:
            time.sleep(update.CHECK_EVERY_S)
            if self.quitting or not load().get("auto_update", True):
                continue
            r = update.check_and_pull()
            if not r.get("updated"):
                continue
            update.apply(r)
            while not self.quitting and not self._engine_idle():
                time.sleep(10)
            if self.quitting:
                return
            log(f"[desktop] updated to {r['to']}; restarting the engine")
            if r.get("shell"):
                self.notify("Chronos updated. Quit and reopen it to finish the update.")
            else:
                self.notify("Chronos updated itself; back in a few seconds.")
            if not self.engine.attached:
                self.engine.restart()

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


def run(background: bool = False) -> int:
    inst = SingleInstance()
    if not inst.first:
        inst.signal_show()               # already running: bring it up instead
        return 0
    if load().get("auto_update", True) and not os.environ.get("CHRONOS_JUST_UPDATED"):
        try:
            from chronos import update
            r = update.check_and_pull()
            log(f"[desktop] update check: {r.get('why')}")
            if r.get("updated") and update.apply(r).get("shell"):
                # this very file changed: start the new version instead
                inst.release()
                args = [pythonw(), "-m", "chronos", "desktop"] + (["--background"] if background else [])
                subprocess.Popen(args, cwd=str(ROOT), env=dict(os.environ, CHRONOS_JUST_UPDATED="1"),
                                 close_fds=True)
                return 0
        except Exception as e:
            log(f"[desktop] update check failed: {e!r}")
    try:
        from chronos import update
        update.ensure_requirements()     # new packages, however the code arrived
    except Exception as e:
        log(f"[desktop] installing requirements failed: {e!r}")
    shell = Shell(background=background)
    inst.on_show(lambda: (shell.show_companion(), shell.show_main()))
    return shell.run()
