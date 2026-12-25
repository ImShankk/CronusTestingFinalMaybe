"""The live state the face draws from.

Everything that happens (state changes, the waveform, captions, on-screen
cards, a pending permission ask) is written here by the voice side and read
by the face server. One lock, small data, and no method ever raises: the
show must go on even if the face never connects.
"""
from __future__ import annotations

import itertools
import threading
import time
from collections import deque

import numpy as np

from chronos.speech import plain, to_paste

STATES = ("idle", "listening", "thinking", "speaking")
_WAVE_STALE_S = 0.25
_SPEAKING_HOLD_S = 3.0        # a "speaking" with no voice for this long is stale
N_BANDS = 32
_FFT_N = 1024
_WINDOW = np.hanning(_FFT_N).astype(np.float32)
_FREQS = np.fft.rfftfreq(_FFT_N, 1 / 24000)
_EDGES = np.geomspace(90, 7000, N_BANDS + 1)
_BAND_IDX = [np.flatnonzero((_FREQS >= lo) & (_FREQS < hi)) for lo, hi in zip(_EDGES[:-1], _EDGES[1:])]
_BAND_IDX = [ix if ix.size else np.array([np.argmin(np.abs(_FREQS - lo))]) for ix, lo in zip(_BAND_IDX, _EDGES[:-1])]
_TILT = np.linspace(0.0, 24.0, N_BANDS)


def spectrum(block: np.ndarray) -> np.ndarray:
    """32 voice bands (90 Hz to 7 kHz, log spaced), 0..1, from one block."""
    x = np.zeros(_FFT_N, dtype=np.float32)
    n = min(block.size, _FFT_N)
    x[:n] = block[:n]
    mag = np.abs(np.fft.rfft(x * _WINDOW)) / (_WINDOW.sum() / 2)
    bands = np.array([mag[ix].mean() for ix in _BAND_IDX])
    # speech energy falls with pitch; lift the highs so every band moves
    db = 20 * np.log10(bands + 1e-7) + _TILT
    return np.clip((db + 62.0) / 44.0, 0.0, 1.0).astype(np.float32)


def _loudness(block: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(block, dtype=np.float64)))) if block.size else 0.0


def numbers():
    """Numbers for messages, cards and sounds. They start from the clock, so
    the next run never uses one again: a page left open while Chronos
    restarts tells what's new by them."""
    return itertools.count(int(time.time() * 1000))


class Bus:
    def __init__(self, info: dict | None = None):
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self._seq = numbers()
        self.version = next(self._seq)      # bumped on every change a phone would show
        self.state = "idle"
        self.activity = ""
        self.voice = False            # the mouth has something queued or playing
        self._sounding = self._drawn = self._heard = np.zeros(0, dtype=np.float32)
        self._level, self._bands = 0.0, np.zeros(N_BANDS, dtype=np.float32)     # ...of what's drawn
        self._wave_ts = 0.0
        self._mic_ts = 0.0
        self.turn = 0                 # what's put on screen now belongs to this (new_turn)
        self.captions: deque[dict] = deque(maxlen=8)
        self.cards: deque[dict] = deque(maxlen=3)
        self.pending: dict | None = None
        self.reminders: list[dict] = []
        self.tasks: list[dict] = []   # work going on beside the conversation (tasks.Manager.brief)
        self.lists = 0
        self.past = 0                 # changes when something said earlier is forgotten
        self.rang: list[dict] = []    # reminders that have just gone off, until they're dealt with
        self.shown: dict | None = None    # what's going along with your next question
        self.screen_at = 0.0          # when Chronos last took a picture of the screen
        self.info: dict = dict(info or {})
        self._busy_at = time.time()   # the last time anything was going on

    # ---- state -------------------------------------------------------------
    def _bump(self) -> None:
        """Call with the lock held."""
        self.version += 1
        self._changed.notify_all()

    def bump(self) -> None:
        with self._lock:
            self._bump()

    def wait_change(self, version: int, timeout: float) -> int:
        """Block until something changes after `version` (or the timeout);
        the phone's long poll."""
        with self._lock:
            self._changed.wait_for(lambda: self.version != version, timeout)
            return self.version

    def set_state(self, state: str, activity: str | None = None) -> None:
        if state not in STATES:
            return
        with self._lock:
            self._bump()
            if state != "idle" or self.state != "idle":
                self._busy_at = time.time()
            self.state = state
            if activity is not None:
                self.activity = activity
            if state == "idle":
                self.activity = ""

    def set_activity(self, text: str) -> None:
        with self._lock:
            if text != self.activity:
                self._bump()
            self.activity = text

    def set_info(self, **kw) -> None:
        with self._lock:
            self._bump()
            self.info.update(kw)

    # ---- audio -------------------------------------------------------------
    def feed_audio(self, block: np.ndarray) -> None:
        """One block of float32 audio (-1..1) that is playing right now. How
        it looks is worked out when a page asks (snapshot): the thread that's
        here has the speakers to keep fed."""
        with self._lock:
            self._sounding = block
            self._wave_ts = time.time()
            self.state = "speaking"

    def set_voice(self, on: bool) -> None:
        with self._lock:
            if bool(on) != self.voice:
                self._bump()
            self.voice = bool(on)
            if on:
                self._wave_ts = max(self._wave_ts, time.time() - _WAVE_STALE_S)

    def feed_mic(self, block: np.ndarray) -> None:
        with self._lock:
            self._heard = block
            self._mic_ts = time.time()

    # ---- conversation --------------------------------------------------------
    def new_turn(self) -> int:
        """A number for words and cards that belong together: one reply and
        what it showed, or one briefing and its card."""
        with self._lock:
            return next(self._seq)

    def cards_of(self, turn: int) -> list[dict]:
        """The cards of one turn, as the history keeps them."""
        with self._lock:
            return [{k: c[k] for k in ("seq", "title", "text", "rich", "paste", "file") if k in c}
                    for c in self.cards if turn and c.get("turn") == turn]

    def caption(self, who: str, text: str, final: bool = True, ts: float | None = None, turn: int = 0,
                of: dict | None = None) -> int:
        """`ts`: when it belongs, if that isn't now. A phone leaves out what's
        older than the history it has just loaded. `of`: what brought it
        ({"kind": "routine", "name": "Morning briefing"}), if you didn't ask."""
        with self._lock:
            self._bump()
            self._busy_at = time.time()
            seq = next(self._seq)
            self.captions.append({"seq": seq, "who": who, "text": plain(text) if who == "chronos" else text,
                                  "final": final, "ts": ts or time.time(), "turn": turn, **({"of": of} if of else {})})
            return seq

    def update_caption(self, seq: int, text: str, final: bool = False) -> None:
        with self._lock:
            self._bump()
            for c in self.captions:
                if c["seq"] == seq:
                    c["text"], c["final"] = plain(text) if c["who"] == "chronos" else text, final
                    return

    def card(self, title: str, text: str, rich: bool = False, file: dict | None = None, turn: int = 0) -> int:
        """Something to read. rich: written in light markdown, and drawn that
        way (face/phone/cards.js); otherwise it's shown exactly as it is.
        file: one the phone can fetch (share.Shared.public)."""
        with self._lock:
            self._bump()
            seq = next(self._seq)
            card = {"seq": seq, "title": title[:120], "text": (plain(text) if rich else text)[:6000], "ts": time.time(),
                    "turn": turn or self.turn}
            if file:
                card["file"] = file
            if rich:
                card["rich"] = text[:6000]
                if (cells := to_paste(card["text"])) != card["text"]:
                    card["paste"] = cells
            self.cards.append(card)
            return seq

    def dismiss_card(self, seq: int) -> None:
        with self._lock:
            self._bump()
            self.cards = deque((c for c in self.cards if c["seq"] != seq),
                               maxlen=self.cards.maxlen)

    def forget(self, hits, keep: int = 0) -> None:
        """What's forgotten goes from the screens as well. `keep`: the reply
        that says so, which may name it and may still be being said."""
        with self._lock:
            self._bump()
            self.past = next(self._seq)
            self.captions = deque((c for c in self.captions if keep and c["turn"] == keep and c["who"] == "chronos" or not hits(c["text"])), maxlen=self.captions.maxlen)
            self.cards = deque((c for c in self.cards if not hits(f"{c['title']}\n{c['text']}")), maxlen=self.cards.maxlen)

    def set_pending(self, pid: str, what: str, detail: str, tier: str = "", reason: str = "", task: str = "",
                    aloud: bool = True) -> None:
        """`task`: which background task is asking. `aloud`: a spoken answer
        would go to this question right now (a button always does)."""
        with self._lock:
            self._bump()
            self.pending = {"id": pid, "what": what, "detail": detail[:1500], "tier": tier, "reason": reason,
                            "task": task, "aloud": aloud}

    def clear_pending(self) -> None:
        with self._lock:
            self._bump()
            self.pending = None

    def set_reminders(self, items: list[dict]) -> None:
        with self._lock:
            if items[:5] != self.reminders:
                self._bump()
            self.reminders = items[:5]

    def set_tasks(self, items: list[dict]) -> None:
        with self._lock:
            if items != self.tasks:
                self._bump()
                self._busy_at = time.time()
            self.tasks = items

    def looked(self) -> None:
        """A picture of the screen is being taken: the face shows it."""
        with self._lock:
            self._bump()
            self.screen_at = time.time()

    def set_shown(self, what: dict | None) -> None:
        with self._lock:
            if what != self.shown:
                self._bump()
            self.shown = what

    def set_lists(self, stamp: int) -> None:
        """When your lists last changed, so the pages know to look again."""
        with self._lock:
            if stamp != self.lists:
                self._bump()
            self.lists = stamp

    def set_rang(self, items: list[dict]) -> None:
        with self._lock:
            self._bump()
            self.rang = [{k: r[k] for k in ("id", "text", "kind", "at")} for r in items]

    # ---- read side -----------------------------------------------------------
    def _look(self) -> None:
        """How what's playing just now looks, unless that's known already."""
        block = self._sounding
        if block is not self._drawn and block.size:
            level, bands = min(1.0, 4 * _loudness(block)), spectrum(block)
            with self._lock:
                self._drawn, self._level, self._bands = block, level, bands

    def snapshot(self) -> dict:
        now = time.time()
        if now - self._wave_ts < _WAVE_STALE_S:
            self._look()
        mic = min(1.0, 8 * _loudness(self._heard)) if now - self._mic_ts < 0.3 else 0.0
        with self._lock:
            fresh = now - self._wave_ts < _WAVE_STALE_S
            state = self.state
            if state == "speaking" and not self.voice and now - self._wave_ts > _SPEAKING_HOLD_S:
                # a safety net: never freeze on "speaking" if nobody reset it
                state = "thinking" if self.activity else "idle"
            return {
                "state": state,
                "activity": self.activity,
                "level": round(self._level, 3) if fresh else 0.0,
                "bands": [round(float(b), 3) for b in self._bands] if fresh else [0.0] * N_BANDS,
                "voice": self.voice,
                "mic": mic,
                "captions": list(self.captions),
                "cards": list(self.cards),
                "pending": dict(self.pending) if self.pending else None,
                "reminders": list(self.reminders),
                "tasks": list(self.tasks),
                "rang": list(self.rang),
                "lists": self.lists,
                "past": self.past,
                "shown": self.shown,
                "screen_at": self.screen_at,
                "info": dict(self.info),
                "ts": now,
                "quiet_s": round(now - self._busy_at, 1) if state == "idle" and not self.tasks else 0,
                "version": self.version,
            }
