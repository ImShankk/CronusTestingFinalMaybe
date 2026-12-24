"""A desk made of numbers: speakers, a room, a microphone, and people who talk.

It stands in for `sounddevice`, in real time: what the app writes to the
speakers comes back to the microphone late, through a room, along with
whoever's talking. The timing (40 ms blocks, buffers on both sides) is what a
Windows sound card does.
"""
import asyncio
import sys
import threading
import time
import types

import numpy as np

from chronos.echo import _LOWPASS

RATE = 16000


def room(seconds: float = .25, seed: int = 0) -> np.ndarray:
    """How a small room answers a click, at 24 kHz."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * 24000)) / 24000
    h = rng.standard_normal(t.size) * np.exp(-6.9 * t / seconds) * .1
    h[:40] = 0
    h[60] += 1
    return h / np.sqrt((h ** 2).sum())


class Desk:
    def __init__(self, echo: float = 1.0, out_s: float = .04, in_s: float = .03, answer=None, length_s: float = 120.0):
        self.t0 = time.perf_counter()
        self.echo, self.out_s, self.in_s = echo, out_s, in_s
        self.h = room() if answer is None else answer
        self.air = np.zeros(int(length_s * 24000), np.float32)     # what the speakers play
        self.near = np.zeros(int(length_s * RATE), np.float32)     # what people say
        self.near += np.random.default_rng(1).standard_normal(self.near.size).astype(np.float32) * .001
        self.w = 0
        self.lock = threading.Lock()
        self.broken = False
        self.opened = 0
        self.hiccup_s = 0.0                                        # the speakers lose this long at the next write
        self.behind = []                                           # (when, how far behind the app's listening was)
        self.late = []                                             # (when, how late the app's loop woke up)
        self.dry = []                                              # (when, how long the speakers had nothing to play)

    def now(self) -> float:
        return time.perf_counter() - self.t0

    def talk(self, sound: np.ndarray, wait: float = 0.0) -> float:
        """Somebody says this, starting now. Returns how long it takes."""
        at = int((self.now() + wait) * RATE)
        self.near[at:at + sound.size] += sound[:self.near.size - at]
        return sound.size / RATE + wait

    def loud(self, a: float, b: float) -> bool:
        """Did anything come out of the speakers between these times?"""
        return bool(np.abs(self.air[int(a * 24000):int(b * 24000)]).max(initial=0) > .01)

    def story(self, t0: float, s: float = 3.0) -> str:
        """What came out from half a second before t0, and how the listening kept up: for when a test fails."""
        steps = [k / 20 - .5 for k in range(int((s + .5) * 20))]
        late = [(t - t0, b) for t, b in self.behind if -.5 <= t - t0 < s]
        most = lambda rows: [round(max((b for t, b in rows if k <= t < k + 2), default=0), 2) for k in range(0, int(self.now()) + 1, 2)]
        return (f"heard from the speakers at {[round(k, 2) for k in steps if self.loud(t0 + k, t0 + k + .05)]}; "
                f"listening behind by {[(round(t, 2), round(b, 2)) for t, b in late[::6]]}, "
                f"at most {max((b for _, b in self.behind), default=0):.2f} s in all. Every 2 s since the start, seconds behind: "
                f"listening {most(self.behind)}, the loop {most(self.late)}, the speakers {most(self.dry)}")

    async def watch(self) -> None:
        """Runs beside a test: is the app's own loop kept waiting?"""
        while True:
            t = self.now()
            await asyncio.sleep(.05)
            self.late.append((t, self.now() - t - .05))

    def silent_for(self) -> float:
        """How long the speakers have been quiet."""
        end = min(self.w, int(self.now() * 24000))
        on = np.flatnonzero(np.abs(self.air[:end]) > .01)
        return self.now() - (on[-1] / 24000 if on.size else 0)

    # what the app sees as `sounddevice`
    def module(self):
        desk = self

        class Out:
            latency = desk.out_s

            def __init__(self, **kw):
                pass

            def start(self):
                pass

            abort = close = start

            def write(self, block):
                x = np.asarray(block, np.float32).ravel()
                with desk.lock:
                    now = int((desk.now() + .002) * 24000)
                    if 0 < desk.w < now:
                        desk.dry.append((desk.now(), (now - desk.w) / 24000))
                    desk.w = max(desk.w, now) + int(desk.hiccup_s * 24000)
                    desk.hiccup_s = 0.0
                    desk.air[desk.w:desk.w + x.size] = x[:max(0, desk.air.size - desk.w)]
                    desk.w += x.size
                    ahead = desk.w / 24000 - desk.now() - desk.out_s
                if ahead > 0:
                    time.sleep(ahead)
                return False

        class In:
            def __init__(self, blocksize=480, **kw):
                desk.opened += 1
                if desk.broken:
                    raise OSError("no such microphone")
                self.m = int(desk.now() * RATE)
                self.ready = np.zeros(0, np.float32)

            def start(self):
                pass

            abort = close = start

            @property
            def read_available(self):
                return 0 if desk.broken else max(0, int((desk.now() - desk.in_s) * RATE) - self.m)

            def read(self, n):
                while (there := self.read_available) < n:
                    time.sleep(.002)
                if self.ready.size < n:        # everything there is, in one go: a sound card's work isn't the app's
                    more = (there - self.ready.size) // 2 * 2
                    self.ready = np.concatenate([self.ready, desk.hear(self.m + self.ready.size, more)])
                x, self.ready = self.ready[:n], self.ready[n:]
                self.m += n
                desk.behind.append((desk.now(), self.read_available / RATE))
                return x[:, None], False

        return types.SimpleNamespace(OutputStream=Out, InputStream=In, query_hostapis=lambda: [], query_devices=lambda: [],
                                     _terminate=lambda: None, _initialize=lambda: None)

    def hear(self, m: int, n: int) -> np.ndarray:
        # the speakers' samples reach the air out_s after they're written: `air` is laid out by when they're
        # written, less what was already waiting, so it's the time they're heard
        a, b = m // 2 * 3 - 48, m // 2 * 3 + n // 2 * 3 + 48
        x = np.zeros(b - a + self.h.size)
        lo = a - self.h.size
        src = self.air[max(0, lo):max(0, b)]
        x[x.size - src.size:] = src
        y = np.convolve(x, self.h, "valid")[1:]
        up = np.zeros(2 * y.size)
        up[::2] = y
        y = np.convolve(up, _LOWPASS, "same")[96:-96][::3][:n]
        y = np.tanh(y * 1.5) / 1.5                    # small speakers
        return (y * self.echo + self.near[m:m + n]).astype(np.float32)

    def install(self, monkeypatch=None):
        mod = self.module()
        if monkeypatch:
            monkeypatch.setitem(sys.modules, "sounddevice", mod)
        else:
            sys.modules["sounddevice"] = mod
        return self
