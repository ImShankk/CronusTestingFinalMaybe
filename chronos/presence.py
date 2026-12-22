"""Are you at the computer? One number from Windows, nothing more.

Windows keeps the time of the last keyboard or mouse input (it's what dims
the screen). Chronos reads only that: how many seconds ago you last touched
the keyboard or mouse. Not which keys, not where, not which app. Nothing is
recorded. Routine results and follow-ups wait until you're back, so they're
heard rather than spoken to an empty room. Switch it off in Settings
(away_detection) and they're spoken as soon as they're ready.
"""
from __future__ import annotations

import ctypes
import sys

AWAY_AFTER_S = 120          # no input for this long: you've stepped away


class _LastInput(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def idle_seconds() -> float | None:
    """Seconds since the last keyboard or mouse input, or None if unknown
    (not Windows, or the call failed)."""
    if sys.platform != "win32":
        return None
    try:
        info = _LastInput(ctypes.sizeof(_LastInput), 0)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        tick = ctypes.windll.kernel32.GetTickCount
        tick.restype = ctypes.c_uint32
        return ((tick() - info.dwTime) & 0xFFFFFFFF) / 1000.0
    except (OSError, AttributeError):
        return None


def full_screen(ours: str = "") -> bool:
    """A game, a film or a presentation fills the screen: not a moment to talk
    over. Windows' own answer (it holds back its notifications for the same
    reason). Chronos's own window filling the screen doesn't count."""
    if sys.platform != "win32":
        return False
    try:
        state = ctypes.c_int()
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0 or state.value not in (2, 3, 4):
            return False
        user32 = ctypes.WinDLL("user32")
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        title = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(ctypes.c_void_p(user32.GetForegroundWindow()), title, 256)
        return not (ours and title.value.split(" - ")[0].strip() == ours)
    except (OSError, AttributeError):
        return False


def at_computer(idle: float | None, threshold: float = AWAY_AFTER_S) -> bool:
    """Unknown counts as here: better to speak than to hold forever."""
    return idle is None or idle < threshold
