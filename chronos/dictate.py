"""Your words, typed where the cursor is.

Hold Shift with the talk key, speak, and let go: what you said is typed into
whatever you're working in. Whisper hears it on this PC, and that's as far as
it goes: Claude doesn't get it, and it isn't kept in the conversation, the log
or memory.

It's you doing the typing, so nothing is asked. It only ever types: no Enter,
so nothing is sent by it, and if another window comes to the front it stops.
"""
from __future__ import annotations

import time

from chronos import computer
from chronos.computer import ComputerError

LONGEST_S = 300                 # what you can say in one go
AGAIN_S = 120                   # said within this long after the last bit, it carries on from it
_HELD = (0x10, 0x11, 0x12, 0x5B, 0x5C)          # Shift, Ctrl, Alt, Windows


def front() -> computer.Win | None:
    """The window the words would go to. None if it's one of Chronos's own:
    then you're talking to Chronos."""
    w = next((w for w in computer.list_windows() if w.focused), None)
    return None if w is None or computer.is_own(w) else w


def _let_go(seconds: float = 2.0) -> bool:
    """Wait for your fingers: letters with Ctrl still down are shortcuts."""
    end = time.monotonic() + seconds
    while any(computer.user32.GetAsyncKeyState(vk) & 0x8000 for vk in _HELD):
        if time.monotonic() > end:
            return False
        time.sleep(0.02)
    return True


class Dictation:
    def __init__(self):
        self.hwnd, self.at = 0, 0.0             # where the last words went, and when

    def write(self, w: computer.Win, text: str, key_at: float = 0.0, stop=lambda: False) -> None:
        """Type this in the window that's in front. `key_at`: when you last
        pressed another key. `stop`: you've had enough. ComputerError says why
        it couldn't, or stopped by itself."""
        text = " ".join(text.split())
        if not _let_go():
            raise ComputerError("Shift or Ctrl was still held down.")
        computer.dpi_aware()
        computer._within_reach(w)
        now = time.monotonic()
        if w.hwnd == self.hwnd and key_at < self.at + 0.3 and now - self.at < AGAIN_S:
            text = " " + text                   # the next sentence, not the same word
        self.hwnd = 0
        computer._type(w, text, stop)
        self.hwnd, self.at = w.hwnd, time.monotonic()
