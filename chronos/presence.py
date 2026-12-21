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


def at_computer(idle: float | None, threshold: float = AWAY_AFTER_S) -> bool:
    """Unknown counts as here: better to speak than to hold forever."""
    return idle is None or idle < threshold
