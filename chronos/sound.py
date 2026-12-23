"""The speakers and microphones there are right now.

PortAudio, which plays and records, looks at what's plugged in once, when it
starts. For it, headphones that came later don't exist and a speaker that's
gone still does, until it starts again, and that ends every sound stream there
is. So the streams are counted here. Whoever finds a device gone, or learns
that Windows' default has changed, asks for a fresh look: everyone lets go of
theirs, the list is read again, and they carry on with what's there now.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from contextlib import contextmanager

from chronos.log import log

TURN_S = .0002           # how long a busy thread may keep the others waiting
FRESH_S = 3.0            # looked this lately: no need to look again
WATCH_S = 2.0            # how often Windows is asked what its defaults are



def keep_up() -> None:
    """Sound doesn't wait. The threads that listen and play need Python several
    times for every few hundredths of a second of it, and Python lets a busy
    thread (one that's reading notes, say) keep each of them waiting for 5 ms
    every time; on Windows, for up to 16, the length of its tick. That's enough
    to fall behind, and then Chronos can't tell its own voice from yours.

    Windows can only wait whole milliseconds. Less than one is none: the thread
    asks for its turn at once, which is what's wanted here."""
    sys.setswitchinterval(TURN_S)
    if sys.platform == "win32":
        try:
            ctypes.WinDLL("winmm").timeBeginPeriod(1)          # for this program only, until it ends
        except Exception as e:
            log(f"[sound] Windows kept its long tick: {e!r}")


_cv = threading.Condition()
_open = 0                # streams there are now
_asking = 0              # how many are waiting for everyone to let go
_looked = -1e9           # when the list was last read
_looks = 0               # how many times it has been
_stale = False           # the default has changed since
_watching = False


def opened(make):
    """`make()` a stream and start it. Give it back with closed()."""
    global _open
    with _cv:
        _cv.wait_for(lambda: not _asking, 3)
        stream = make()
        try:
            stream.start()
        except Exception:
            stream.close()
            raise
        _open += 1
        return stream


def closed(stream) -> None:
    """Drop what it was still playing, and let go of it."""
    global _open
    try:
        stream.abort()
        stream.close()
    except Exception:
        pass
    with _cv:
        _open = max(0, _open - 1)
        _cv.notify_all()


@contextmanager
def using(make):
    stream = opened(make)
    try:
        yield stream
    finally:
        closed(stream)


def let_go() -> bool:
    """Time to close your stream and open it again?"""
    return bool(_asking) or _stale


def look_again(timeout: float = 1.5) -> bool:
    """Read the list of devices again. Close your own stream first. True if
    it's worth trying again now: not if it was read a moment ago, or if
    somebody else is using theirs and didn't let go."""
    global _asking, _looked, _looks, _stale
    import sounddevice as sd
    with _cv:
        if not _stale and time.monotonic() - _looked < FRESH_S:
            return False
        _asking, before = _asking + 1, _looks
        try:
            if not _cv.wait_for(lambda: _looks != before or _open == 0, timeout):
                return False
            if _looks != before:
                return True                      # somebody else just did
            _stale, _looked, _looks = False, time.monotonic(), _looks + 1
            sd._terminate()
            sd._initialize()
            return True
        except Exception as e:
            log(f"[sound] couldn't read the list of devices again: {e!r}")
            return False
        finally:
            _asking -= 1
            _cv.notify_all()


def stale() -> bool:
    return _stale


# ---- which ones Windows uses by default -------------------------------------------------
def _call(obj, index: int, *args, types=()) -> int:
    """Method number `index` of a COM object."""
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[index])(obj, *args)


def defaults() -> tuple[str, str] | None:
    """Windows' names for the default speakers and microphone ("" if there's
    none), or None if it can't be asked. Call from a thread that has
    initialised COM."""
    ole = ctypes.windll.ole32
    clsid, iid = (ctypes.c_byte * 16)(), (ctypes.c_byte * 16)()
    ole.CLSIDFromString(ctypes.c_wchar_p("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), clsid)     # MMDeviceEnumerator
    ole.CLSIDFromString(ctypes.c_wchar_p("{A95664D2-9614-4F35-A746-DE8DB63617E6}"), iid)
    enum = ctypes.c_void_p()
    if ole.CoCreateInstance(clsid, None, 1, iid, ctypes.byref(enum)) or not enum:
        return None
    try:
        return _default(enum, 0), _default(enum, 1)
    finally:
        _call(enum, 2)                      # Release


def _default(enum, flow: int) -> str:
    device, name = ctypes.c_void_p(), ctypes.c_void_p()
    if _call(enum, 4, flow, 0, ctypes.byref(device),           # GetDefaultAudioEndpoint(flow, for ordinary sound)
             types=(ctypes.c_int, ctypes.c_int, ctypes.c_void_p)) or not device:
        return ""
    try:
        if _call(device, 5, ctypes.byref(name), types=(ctypes.c_void_p,)) or not name:       # GetId
            return ""
        try:
            return ctypes.wstring_at(name.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(name)
    finally:
        _call(device, 2)


def watch() -> None:
    """From now on, notice when Windows' default speakers or microphone change
    (headphones plugged in, say). Once is enough; elsewhere it does nothing."""
    global _watching
    if _watching or sys.platform != "win32":
        return
    _watching = True
    threading.Thread(target=_watch, name="sound-devices", daemon=True).start()


def _watch() -> None:
    global _stale
    try:
        ctypes.windll.ole32.CoInitializeEx(None, 0)
        was = defaults()
        while was is not None:
            time.sleep(WATCH_S)
            now = defaults()
            if now is None:
                break
            if now != was:
                was = now
                log("[sound] the default speakers or microphone changed; moving to the new ones")
                with _cv:
                    _stale = True
                    _cv.notify_all()
    except Exception as e:
        log(f"[sound] can't tell when the default speakers change: {e!r}")
