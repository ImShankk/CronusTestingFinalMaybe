"""Reminders that wait for something to happen, not for a time.

"Remind me when I'm back" and "next time I open Photoshop". Two things can be
waited for:

  back        you come back to the computer. Away is two minutes without the
              keyboard or mouse (presence.py), the PC asleep, or Chronos off.
  app:NAME    a window of that name comes to the front: an app, or a page in
              the browser. Only the front window's name is looked at, only
              while such a reminder waits, and it's kept nowhere.

Each has to begin after you asked: you leave first, or that window wasn't
already in front. With a time as well ("when I sit down tomorrow") it's the
first moment after that time. When it happens the reminder is simply due, and
everything after that is the same as for any other. One that has waited a
month goes off anyway, so nothing you asked for disappears in silence.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from pathlib import Path

from chronos import clock, computer
from chronos.log import log
from chronos.presence import AWAY_AFTER_S

BACK, APP = "back", "app:"
GIVE_UP = timedelta(days=30)
_NOTE_S = 60            # how often it's written down that Chronos was running


def parse(text: str) -> str:
    """"back" or "app:Photoshop", from however it was written."""
    t = " ".join(str(text or "").split())
    if t.lower() == BACK:
        return BACK
    m = re.match(r"(?i)app\s*:\s*(.+)$", t)
    if m and re.search(r"\w", m[1]):
        return APP + m[1][:80]
    raise ValueError("what to wait for is 'back', or 'app: ' and its name")


def words(r, now: datetime) -> str:
    """When it'll be, to be read after what it's for."""
    after = datetime.fromisoformat(r.after) if r.after else None
    first = after is not None and after > now
    what = (("when you're at the computer" if after else "when you're back at the computer") if r.wait_for == BACK else
            f"when you open {r.wait_for[len(APP):]}")
    return what + (f", from {clock.spoken_when(after.astimezone(now.tzinfo), now)}" if first else "")


def is_it(name: str, w: computer.Win | None) -> bool:
    """Is this the window of that app or page?"""
    if w is None:
        return False
    q, app, title = (computer._fold(s) for s in (name, w.app, w.title))
    return q.replace(" ", "") == app.replace(" ", "") or any(
        re.search(rf"(?<!\w){re.escape(q)}(?!\w)", s) for s in (app, title))


class Waiting:
    def __init__(self, store, note: Path):
        self.store, self.note = store, note
        self._seen = self._noted = 0.0          # when Chronos last looked, and last wrote that down
        self._grumbled = False

    def look(self, now: datetime, idle: float | None, front) -> None:
        """Has any of it happened? idle: seconds since you last did something at
        the computer, None if that can't be known. front(): the window that's
        in front, or None."""
        items = [r for r in self.store.all() if r.wait_for]
        if not items:
            self._seen = 0.0
            return
        off = self._was_off()
        here = idle is not None and idle < AWAY_AFTER_S
        w = None
        if any(r.wait_for != BACK for r in items):
            try:
                w = front()
            except Exception as e:              # those keep waiting; it says so once
                if not self._grumbled:
                    self._grumbled = True
                    log(f"[reminder] can't tell what's in front: {e!r}")
                items = [r for r in items if r.wait_for == BACK]
        ready, happened = set(), set()
        for r in items:
            if r.after and now < datetime.fromisoformat(r.after):
                continue
            if r.wait_for == BACK:
                if idle is None:
                    continue
                on, begins = here, off or not here
            else:
                on = is_it(r.wait_for[len(APP):], w)
                begins = not on
            if on and (r.ready or r.after or begins):
                happened.add(r.id)
            elif begins and not r.ready:
                ready.add(r.id)
        if ready or happened:
            self.store.mark(ready, happened, now)
        for i in happened:
            log(f"[reminder] #{i}: what it was waiting for has happened")

    def _was_off(self) -> bool:
        """The PC was asleep or Chronos wasn't running since it last looked,
        for long enough that you've been away."""
        t, slack = time.time(), 0
        if not self._seen:                      # just started, or the first to wait
            try:
                self._seen, slack = float(self.note.read_text()), _NOTE_S
            except (OSError, ValueError):
                self._seen = t
            if any(r.created and datetime.fromisoformat(r.created).timestamp() > self._seen for r in self.store.all() if r.wait_for):
                self._seen = t                  # an old note, from before you asked
        gap, self._seen = t - self._seen, t
        if t - self._noted >= _NOTE_S or t < self._noted:
            try:
                self.note.write_text(f"{t:.0f}")
                self._noted = t
            except OSError:
                pass                            # only means that a restart doesn't count as being away
        return gap > AWAY_AFTER_S + slack
