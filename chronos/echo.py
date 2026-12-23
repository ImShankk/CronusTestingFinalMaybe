"""Hearing you over its own voice.

In hands-free the microphone picks up Chronos's voice from the speakers.
Chronos knows exactly what it's playing, so it can take that back out:

  Played   what's going to the speakers, lined up in time with what the
           microphone hears (the speakers and the microphone each run a
           little late, by an amount that has to be measured)
  Echo     learns how the speakers and the room change the voice on its way
           to the microphone, subtracts that, and turns down what's left

Plain numpy, on the processor: about 1% of one core, and only while
something's playing. Nothing is recorded: it works on the last second or so
in memory.

The filter is a partitioned-block frequency-domain Kalman filter (Enzner and
Vary 2006), followed by a small suppressor. The usual ready-made cancellers
were measured against it: with the speakers louder than the person, they mute
the person along with the echo.
"""
from __future__ import annotations

import threading

import numpy as np

RATE = 16000
N = 256                    # one step: 16 ms
PARTS = 24                 # how long an echo it can learn: 384 ms
_SPAN = RATE * 4           # how much of what was played is kept
_EARLY = 640               # what's played is known at least this long before it's heard
_LOUD = 1e-3               # quieter than this isn't playing anything
_SLIP = int(.03 * RATE)

# 24 kHz (the voice) to 16 kHz (the microphone): up 2, low-pass, down 3
_k = np.arange(-24, 25)
_LOWPASS = (np.sinc(_k / 3 * .92) * np.hamming(49) * .92 / 3 * 2).astype(np.float64)


class Played:
    """The mouth puts, the microphone's thread takes. Both go by the same
    clock, so it doesn't matter which was opened first or how long either
    was silent."""

    def __init__(self, now: float):
        self._lock = threading.Lock()
        self._buf = np.zeros(_SPAN)
        self._w = 0                 # samples put so far
        self._r: int | None = None  # ...and how far the microphone has got
        self._t0 = now
        self._tail = np.zeros(48)
        self._over = np.zeros(0)
        self.lead = 2 * N + _EARLY  # how far behind the newest sample the microphone reads
        self.moved = 0              # how many times the two had to be lined up again

    def _down(self, block: np.ndarray) -> np.ndarray:
        x = np.concatenate([self._over, block])
        whole = x.size // 3 * 3
        self._over, x = x[whole:], x[:whole]
        up = np.zeros(2 * whole)
        up[::2] = x
        y = np.convolve(np.concatenate([self._tail, up]), _LOWPASS, "valid")
        self._tail = np.concatenate([self._tail, up])[-48:]
        return y[::3]

    def put(self, block: np.ndarray, now: float) -> None:
        """A block of the voice (24 kHz), just before it goes to the speakers."""
        with self._lock:
            x = self._down(np.asarray(block, dtype=np.float64).ravel())
            late = (now - self._t0) * RATE - self._w
            if late > _SLIP:                     # nothing was put for a while: the speakers were silent
                self._write(np.zeros(min(int(late), _SPAN)), int(late))
            else:
                self._t0 += .001 * late / RATE   # two clocks never agree exactly
            self._write(x, x.size)

    def _write(self, x: np.ndarray, n: int) -> None:
        self._w += n
        if x.size:
            self._buf[np.arange(self._w - x.size, self._w) % _SPAN] = x

    def take(self, n: int, now: float) -> np.ndarray:
        """What the speakers were given at the time of the next `n` samples
        from the microphone."""
        with self._lock:
            if self._r is None:
                self._r = max(self._w, int((now - self._t0) * RATE)) - self.lead
            i = np.arange(self._r, self._r + n)
            self._r += n
            out = self._buf[i % _SPAN]
            out[(i >= self._w) | (i < max(0, self._w - _SPAN))] = 0
            return out

    def resync(self) -> None:
        """The microphone was opened again, or lost some sound."""
        with self._lock:
            self._r = None
            self.moved += 1

    def shift(self, by: int) -> None:
        """Read further back (or forward), because that's where the echo is."""
        with self._lock:
            self.lead = int(np.clip(self.lead + by, 0, _SPAN // 2))
            if self._r is not None:
                self._r -= by


class Echo:
    """clean(microphone, played) -> the microphone without what was played,
    N samples at a time."""

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        f = N + 1
        self._X = np.zeros((PARTS, f), complex)      # what was played lately
        self._W = np.zeros((PARTS, f), complex)      # what the room does to it
        self._P = np.ones((PARTS, f))                # ...and how unsure that is
        self._x = np.zeros(2 * N)
        self._noise = np.full(f, 1e-4)
        self._e = np.zeros(2 * N)
        self._y = np.zeros(2 * N)
        self._ola = np.zeros(N)
        self._window = np.sqrt(np.hanning(2 * N + 1)[:-1])
        self._left = np.full(f, .3)                  # how much of it gets through the subtraction
        self._R = np.zeros(f)
        self._E = np.zeros(f)
        self._Y = np.zeros(f)
        self._gain = np.ones(f)
        self.level = 0.0                             # how loud the echo is, by its own account

    def clean(self, mic: np.ndarray, played: np.ndarray) -> np.ndarray:
        # 1: what should have come back, and what did
        self._x = np.concatenate([self._x[N:], played])
        self._X = np.roll(self._X, 1, axis=0)
        self._X[0] = np.fft.rfft(self._x)
        y = np.fft.irfft((self._X * self._W).sum(0))[N:]
        e = mic - y
        E = np.fft.rfft(np.concatenate([np.zeros(N), e]))
        # 2: learn from the difference, less when somebody else is talking
        self._noise = .7 * self._noise + .3 * np.abs(E) ** 2
        PX = self._P * np.abs(self._X) ** 2
        mu = 1 / (PX.sum(0) + .2 * self._noise + 1e-9)
        g = np.fft.irfft(self._P * self._X.conj() * mu * E, axis=1)
        g[:, N:] = 0
        a = .9984 if np.abs(self._x).max() > 1e-4 else 1.0       # nothing's playing: nothing to unlearn
        self._W = a * (self._W + np.fft.rfft(g, axis=1))
        self._P = a * a * (1 - .5 * PX * mu) * self._P + (1 - a * a) * np.abs(self._W) ** 2
        # 3: turn down what's still explained by the voice (and only that)
        self._e = np.concatenate([self._e[N:], e])
        self._y = np.concatenate([self._y[N:], y])
        S = np.fft.rfft(self._e * self._window)
        self._E = .55 * self._E + .45 * np.abs(S) ** 2
        self._Y = .55 * self._Y + .45 * np.abs(np.fft.rfft(self._y * self._window)) ** 2
        seen = self._E / (self._Y + 1e-9)
        left = np.where(seen < self._left, .86 * self._left + .14 * seen, np.minimum(self._left * 1.016, seen))
        self._left = np.where(self._Y > 1e-5, left, self._left)
        self._R = np.maximum(self._left * self._Y, .63 * self._R)
        gain = np.maximum(1 - 3 * self._R / (self._E + 1e-9), .05)
        self._gain = np.where(gain > self._gain, .4 * self._gain + .6 * gain, gain)
        out = np.fft.irfft(S * self._gain) * self._window
        done = out[:N] + self._ola
        self._ola = out[N:]
        self.level = max(float(np.sqrt(np.mean(y * y))), .8 * self.level)
        return done.astype(np.float32)


def delay(mic: np.ndarray, played: np.ndarray, before: int = 960, after: int = 12000) -> int | None:
    """How many samples later `played` turns up in `mic` (up to 3/4 of a
    second), or None if it can't be made out: headphones, say."""
    n = 1 << int(np.ceil(np.log2(mic.size + played.size)))
    X = np.fft.rfft(mic, n) * np.fft.rfft(played, n).conj()
    f = np.fft.rfftfreq(n, 1 / RATE)
    X = np.where((f > 150) & (f < 6000), X / (np.abs(X) + 1e-12), 0)     # by timing, not by loudness
    c = np.fft.irfft(X)
    c = np.abs(np.concatenate([c[-before:], c[:after]]))
    peak = int(c.argmax())
    return peak - before if c[peak] > 9 * np.median(c) else None
