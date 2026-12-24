"""The talk key: hold to speak. A global keyboard hook (pynput), so it works
whatever window has focus."""
from __future__ import annotations

import sys
import threading
import time

_ALIASES = {"right_ctrl": "ctrl_r", "left_ctrl": "ctrl_l", "right_alt": "alt_gr",
            "left_alt": "alt_l", "right_shift": "shift_r", "left_shift": "shift_l",
            "scrolllock": "scroll_lock", "pause_break": "pause", "capslock": "caps_lock"}


def resolve(name: str):
    from pynput import keyboard
    n = (name or "right_ctrl").strip().lower().replace(" ", "_")
    n = _ALIASES.get(n, n)
    if hasattr(keyboard.Key, n):
        return getattr(keyboard.Key, n)
    if len(n) == 1:
        return keyboard.KeyCode.from_char(n)
    raise ValueError(f"unknown talk key {name!r}; try right_ctrl, f9, home, scroll_lock")


def _really_down(vk: int) -> bool:
    import ctypes
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


class TalkKey:
    def __init__(self, name: str):
        from pynput import keyboard
        self.key = resolve(name)
        self._held = False
        self._pressed_at = 0.0
        self._seen = False              # Windows agrees that it's down (another program may keep the key from it)
        k = getattr(self.key, "value", self.key)
        self._vk = getattr(k, "vk", None) if sys.platform == "win32" else None
        self._event = threading.Event()
        self._listener = keyboard.Listener(on_press=self._down, on_release=self._up)
        self._listener.daemon = True
        self._listener.start()

    def _match(self, k) -> bool:
        return k == self.key

    def _down(self, k):
        if self._match(k) and not self._held:      # ignore auto-repeat
            self._seen = False
            self._held = True
            self._pressed_at = time.monotonic()
            self._event.set()

    def _up(self, k):
        if self._match(k):
            self._held = False

    def wait_press(self, timeout: float | None = None) -> float | None:
        """Block until the key goes down; returns when (monotonic)."""
        if not self._event.wait(timeout):
            return None
        self._event.clear()
        return self._pressed_at

    def is_held(self) -> bool:
        """Down, as far as Windows is concerned too. Its coming up isn't
        always reported: the lock screen or an "allow this app" question can
        take the keyboard away in between."""
        if self._held and self._vk:
            if _really_down(self._vk):
                self._seen = True
            elif self._seen:
                self._held = False
        return self._held

    def stop(self):
        try:
            self._listener.stop()
        except Exception:
            pass
