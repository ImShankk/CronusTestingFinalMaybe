"""Hearing you over its own voice.

In hands-free the microphone picks up Chronos's voice from the speakers.
Chronos knows exactly what it's playing, so it can take that back out:

  Played   what's going to the speakers, lined up in time with what the
           microphone hears (the speakers and the microphone each run a
           little late, by an amount that has to be measured)
  Echo     learns how the speakers and the room change the voice on its way
           to the microphone, subtracts that, and turns down what's left

Plain numpy, on the processor: about 3% of one core, and only while
something's playing. Nothing is recorded: it works on the last second or so
in memory.

The filter is a partitioned-block frequency-domain Kalman filter (Enzner and
Vary 2006), followed by a small suppressor. The usual ready-made cancellers
were measured against it: with the speakers louder than the person, they mute
the person along with the echo.
"""
from __future__ import annotations

import collections
import threading

import numpy as np

RATE = 16000
N = 256                    # one step: 16 ms
PARTS = 24                 # how long an echo it can learn: 384 ms
_SPAN = RATE * 4           # how much of what was played is kept
_EARLY = 640               # what's played is known at least this long before it's heard
SLIP = 640                 # how far (40 ms) the echo can move without starting again
_DRY = int(.005 * RATE)    # the speakers had nothing to play for longer than this
_CALM = 300                # microphone reads (10 s) to judge two clocks by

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
        self._late: list[float] = []     # how late each block came since the speakers last ran dry
        self._usual = 0.0                # ...usually (it's early: the speakers have some in hand)
        self._ahead: collections.deque = collections.deque(maxlen=_CALM)
        self._right: float | None = None # how far ahead of the microphone it was when they were known to line up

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
            if late > _DRY:                      # they ran out before this came: that was silence
                self._write(np.zeros(min(int(late), _SPAN)), int(late))
                self._late.clear()
            elif len(self._late) < 50:
                self._late.append(late)
                self._usual = float(np.median(self._late))
            else:                                # two clocks never agree exactly
                self._t0 += .002 * (late - self._usual) / RATE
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
            self._ahead.append(self._w - self._r)
            out = np.empty(n)
            for k in range(0, n, N):                 # (a little at a time: see Echo.clean)
                i = np.arange(self._r + k, self._r + min(k + N, n))
                part = self._buf[i % _SPAN]
                part[(i >= self._w) | (i < max(0, self._w - _SPAN))] = 0
                out[k:k + N] = part
            self._r += n
            return out

    def resync(self) -> None:
        """The microphone was opened again, or lost some sound."""
        with self._lock:
            self._r = self._right = None
            self._ahead.clear()

    def shift(self, by: int) -> None:
        """Read further back (or forward), because that's where the echo is."""
        with self._lock:
            self.lead = int(np.clip(self.lead + by, 0, _SPAN // 2))
            if self._r is not None:
                self._r -= by
            if self._right is not None:
                self._right += by
            self._ahead.clear()

    def good(self) -> None:
        """They line up now."""
        with self._lock:
            if len(self._ahead) > _CALM // 4:
                self._right = float(np.mean(self._ahead))

    def drift(self) -> int:
        """In a silence: undo how far the two have moved apart since they last
        lined up. The speakers and the microphone each have a clock of their
        own, and an hour is enough to lose a fifth of a second."""
        with self._lock:
            if self._right is None or len(self._ahead) < _CALM:
                return 0
            by = round(self._right - float(np.mean(self._ahead)))
            if abs(by) < 32:
                return 0
            self._r -= by
            self._ahead.clear()
            return by


class Echo:
    """clean(microphone, played) -> the microphone without what was played,
    N samples at a time.

    A sound card that hiccups makes the echo a few milliseconds later or
    earlier from then on, and even one is enough to spoil the subtraction. So
    each time the voice starts, what comes back is compared with what should,
    and the filter is moved to match (`steady` is false until that's done)."""

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        f = N + 1
        self._known: np.ndarray | None = None        # the filter when it last worked well
        self._came = np.zeros(4096)                  # what came back lately...
        self._should = np.zeros(4096)                # ...and what should have, by that filter
        self._at = 0                                 # (both go round and round: this is where the oldest is)
        self._on = self._quiet = self._unsure = 0
        self._errs = np.zeros(3)                     # how much is left: by this filter, by the known one, by none
        self.steady = True
        self.off = 0                                 # how far it has been moved
        self.slips = 0
        self._X = collections.deque([np.zeros(f, complex)] * PARTS, PARTS)      # what was played lately, newest first
        self._loud = collections.deque([np.zeros(f)] * PARTS, PARTS)            # ...and how loud that was
        self._W = np.zeros((PARTS, f), complex)      # what the room does to it
        self._P = np.ones((PARTS, f))                # ...and how unsure that is
        self._x = np.zeros(2 * N)
        self._was = 0.0                              # how loud the last of it was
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
        """numpy lets other threads have Python during every Fourier transform,
        and any step on more than 500 numbers, even a copy. If one of them is
        busy, it's a millisecond before this one gets it back, and there are only
        16 for all of this. So the transforms are done together where they can
        be, and everything else a row at a time, however odd that looks."""
        # 1: what should have come back, and what did
        self._x = np.concatenate([self._x[N:], played])
        self._X.appendleft(np.fft.rfft(self._x))
        self._loud.appendleft(_power(self._X[0]))
        y, should = self._expected()
        if self._follow(mic, y, should):
            y, _ = self._expected()
        e = mic - y
        self._e = np.concatenate([self._e[N:], e])
        self._y = np.concatenate([self._y[N:], y])
        three, w = np.zeros((3, 2 * N)), self._window
        three[0, N:] = e
        for half in (slice(0, N), slice(N, 2 * N)):
            three[1, half] = self._e[half] * w[half]
            three[2, half] = self._y[half] * w[half]
        E, S, Y = np.fft.rfft(three)
        # 2: learn from the difference, less when somebody else is talking
        self._noise = .7 * self._noise + .3 * _power(E)
        PX = [p * loud for p, loud in zip(self._P, self._loud)]
        mu = 1 / (sum(PX) + .2 * self._noise + 1e-9)
        back = np.empty((PARTS + 1, N + 1), complex)             # (the last is what comes out, from 3)
        muE = (mu * E).conj()
        for i in range(PARTS):
            back[i] = (self._X[i] * muE).conj() * self._P[i]
        # 3: turn down what's still explained by the voice (and only that)
        self._E = .55 * self._E + .45 * _power(S)
        self._Y = .55 * self._Y + .45 * _power(Y)
        seen = self._E / (self._Y + 1e-9)
        left = np.where(seen < self._left, .86 * self._left + .14 * seen, np.minimum(self._left * 1.016, seen))
        self._left = np.where(self._Y > 1e-5, left, self._left)
        self._R = np.maximum(self._left * self._Y, .63 * self._R)
        gain = np.maximum(1 - 3 * self._R / (self._E + 1e-9), .05)
        self._gain = np.where(gain > self._gain, .4 * self._gain + .6 * gain, gain)
        back[PARTS] = S * self._gain
        back = np.fft.irfft(back, axis=1)
        out, g = back[PARTS], back[:PARTS]
        for row in g:
            row[N:] = 0
        a = .9984 if max(np.abs(played).max(), self._was) > 1e-4 else 1.0       # nothing's playing: nothing to unlearn
        self._was = np.abs(played).max()
        g = np.fft.rfft(g, axis=1)
        for i in range(PARTS):
            PX[i] *= mu
            W, P = self._W[i], self._P[i]
            W += g[i]
            W *= a
            P *= a * a * (1 - .5 * PX[i])
            P += (1 - a * a) * _power(W)
        done = out[:N] * w[:N] + self._ola
        self._ola = out[N:] * w[N:]
        self.level = max(float(np.sqrt(np.mean(y * y))), .8 * self.level)
        return done.astype(np.float32)

    def _expected(self) -> np.ndarray:
        """What should come back by the filter as it is, and by the known one."""
        both = np.zeros((2, N + 1), complex)
        for x, w in zip(self._X, self._W):
            both[0] += x * w
        if self._known is None:
            both[1] = both[0]
        else:
            for x, w in zip(self._X, self._known):
                both[1] += x * w
        return np.fft.irfft(both)[:, N:]

    def _lately(self, n: int) -> tuple[np.ndarray, np.ndarray]:
        """The last `n` samples of what came back and what should have."""
        i = np.arange(self._at - n, self._at)
        return self._came[i], self._should[i]

    def _follow(self, mic: np.ndarray, y: np.ndarray, should: np.ndarray) -> bool:
        """Has the echo moved? True if the filter was moved with it."""
        known = self._known
        self._came[self._at:self._at + N], self._should[self._at:self._at + N] = mic, should
        self._at = (self._at + N) % 4096
        if float(np.mean(should * should)) < 1e-7:
            self._quiet += 1
            return False
        if self._quiet >= 6:                         # its voice starts again
            self.steady, self._on, self._unsure = known is None, 0, 0
        self._quiet = 0
        self._on += 1
        self._errs = .95 * self._errs + .05 * np.array([np.sum((mic - y) ** 2), np.sum((mic - should) ** 2), np.sum(mic * mic)])
        if known is None or self.steady and self._on % 8 == 0:
            if self._on > 30 and self._errs[0] < (.5 * self._errs[2] if known is None else self._errs[1]):
                self._known = self._W.copy()
        if self._known is None or self._on < 6 or self._on % (4 if self.steady else 2):
            return False
        self._unsure += not self.steady
        by, sure = self._moved(min(self._on * N, 3072))
        if sure and by and self._catch_up(by):
            return True
        if sure and not by or self._unsure > 30:     # (after a second of not being able to tell: carry on)
            self.steady = True
        return False

    def moved(self) -> bool:
        """Something was just heard over the voice. Is it only the voice, a
        little early or late? (If so the filter has been moved.)"""
        if self._known is None or self._quiet > 4:
            return False
        by, sure = self._moved(2048)
        return sure and by != 0 and self._catch_up(by)

    def _catch_up(self, by: int) -> bool:
        if abs(self.off + by) > SLIP:
            return False
        self._move(by)
        self._should = np.roll(self._should, by)
        self._errs[:] = 0
        self.slips += 1
        self.steady = False
        return True

    def _move(self, by: int) -> None:
        w = np.roll(np.fft.irfft(self._known, axis=1)[:, :N].ravel(), by)
        w[:max(0, by)] = 0
        w[w.size + min(0, by):] = 0
        self._known = np.fft.rfft(np.concatenate([w.reshape(PARTS, N), np.zeros((PARTS, N))], axis=1), axis=1)
        self._W = self._known.copy()
        self.off += by

    def middle(self) -> int:
        """In a silence: move back to where it began. Returns how much further
        back to read what's played instead."""
        by = self.off
        if abs(by) < SLIP // 4:
            return 0
        self._move(-by)
        return by

    def _moved(self, n: int) -> tuple[int, bool]:
        """(samples later than it should be, whether that's clear)"""
        a, b = map(np.diff, self._lately(n))
        size = 8192
        c = np.fft.irfft(np.fft.rfft(a, size) * np.fft.rfft(b, size).conj())
        c = np.concatenate([c[-SLIP:], c[:SLIP + 1]]) / (np.sqrt((a @ a) * (b @ b)) + 1e-12)
        k = int(c.argmax())
        if c[k] < .4:
            return 0, False
        return (k - SLIP, True) if c[k] > c[SLIP] + .02 else (0, True)


def join(*parts: np.ndarray) -> np.ndarray:
    """np.concatenate, but keeping its turn (see Echo.clean)."""
    out, at = np.empty(sum(p.size for p in parts), parts[0].dtype), 0
    for p in parts:
        for k in range(0, p.size, N):
            bit = p[k:k + N]
            out[at:at + bit.size] = bit
            at += bit.size
    return out


def loudest(x: np.ndarray) -> float:
    return max(float(np.abs(x[k:k + N]).max()) for k in range(0, x.size, N))


def loudness(x: np.ndarray) -> float:
    """Its root mean square."""
    return float(np.sqrt(sum(float(np.sum(x[k:k + N] * x[k:k + N])) for k in range(0, x.size, N)) / x.size))


def _power(x: np.ndarray) -> np.ndarray:
    return x.real ** 2 + x.imag ** 2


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
