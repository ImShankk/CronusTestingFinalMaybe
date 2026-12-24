"""Hearing you over its own voice.

In hands-free the microphone picks up Chronos's voice from the speakers.
Chronos knows exactly what it's playing, so it can take that back out:

  Played   what's going to the speakers, lined up in time with what the
           microphone hears (the speakers and the microphone each run a
           little late, by an amount that has to be measured)
  Echo     learns how the speakers and the room change the voice on its way
           to the microphone, subtracts that, and turns down what's left

On the processor: about 3% of one core, and only while something's playing.
Nothing is recorded: it works on the last second or so in memory.

The filter is a partitioned-block frequency-domain Kalman filter (Enzner and
Vary 2006), followed by a small suppressor. The usual ready-made cancellers
were measured against it: with the speakers louder than the person, they mute
the person along with the echo.
"""
from __future__ import annotations

import collections
import threading
from pathlib import Path

import numpy as np

from chronos.log import log

RATE = 16000
N = 256                    # one step: 16 ms
PARTS = 24                 # how long an echo it can learn: 384 ms
_SPAN = RATE * 4           # how much of what was played is kept
_EARLY = 640               # what's played is known at least this long before it's heard
SLIP = 640                 # how far (40 ms) the echo can move without starting again
AGAIN = 32                 # steps (half a second) it can go back over
LATELY = 4096              # samples of what came back and should have, to compare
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
        x = join(self._over, block)
        whole = x.size // 3 * 3
        self._over, x = x[whole:], x[:whole]
        up = np.zeros(48 + 2 * whole)
        up[:48] = self._tail
        for k in range(0, whole, N):                 # (a little at a time: see _native)
            up[48 + 2 * k:48 + 2 * min(k + N, whole):2] = x[k:k + N]
        self._tail = up[-48:]
        return np.convolve(up, _LOWPASS, "valid")[::3]

    def put(self, block: np.ndarray, now: float) -> None:
        """A block of the voice (24 kHz), just before it goes to the speakers."""
        with self._lock:
            x = self._down(np.ravel(block))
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
        for k in range(0, x.size, N):
            part = x[k:k + N]
            self._buf[np.arange(self._w - x.size + k, self._w - x.size + k + part.size) % _SPAN] = part

    def take(self, n: int, now: float) -> np.ndarray:
        """What the speakers were given at the time of the next `n` samples
        from the microphone."""
        with self._lock:
            if self._r is None:
                self._r = max(self._w, int((now - self._t0) * RATE)) - self.lead
            self._ahead.append(self._w - self._r)
            out = np.empty(n)
            for k in range(0, n, N):                 # (a little at a time: see _native)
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


_models: dict[str, object] = {}


def _native(name: str):
    """Two pieces of this file's arithmetic as one native call each, built by
    scripts/make_echo_model.py. None if they can't be loaded: then it's done
    in numpy, which gives the same and only suffers beside a busy thread.

    numpy lets other threads have Python during every Fourier transform and
    any step on more than 500 numbers. If one of them is busy, it's a
    millisecond or more before this one gets it back, there are twenty such
    steps in 32 ms of sound, and on a slow PC it fell seconds behind."""
    if name not in _models:
        try:
            import onnxruntime as ort
            o = ort.SessionOptions()
            o.intra_op_num_threads = o.inter_op_num_threads = 1
            o.log_severity_level = 4
            _models[name] = ort.InferenceSession(str(Path(__file__).with_name(name)), o, providers=["CPUExecutionProvider"]).run
        except Exception as e:
            log(f"[ears] {name} couldn't be loaded ({e!r}); doing without it, a little slower")
            _models[name] = None
    return _models[name]


class Echo:
    """clean(microphone, played) -> the microphone without what was played,
    any whole number of steps of N samples at a time.

    A sound card that hiccups makes the echo a few milliseconds later or
    earlier from then on, and even one is enough to spoil the subtraction. So
    each time the voice starts, and every so often, what comes back is
    compared with what should, and the filter is moved to match (`steady` is
    false until that's certain). Then everything since the hiccup is done
    again (`again`), or a word somebody said just then would be lost under it."""

    # what one step leaves for the next (a spectrum is F real numbers, then F imaginary)
    F = N + 1
    STATE = {"X": (PARTS, 2 * F),            # what was played lately, newest first
             "W": (PARTS, 2 * F),            # what the room does to it
             "P": (PARTS, F),                # ...and how unsure that is
             "bands": (6, F),                # noise, how much of the echo gets through, what's left of it, how loud
                                             # the microphone and the echo are, how far it's turned down
             "times": (3, 2 * N),            # played, cleaned, and the echo: this step and the one before
             "ola": (N,), "was": (), "level": ()}

    def __init__(self, native: bool = True):
        self._run, self._run_compare = (_native("echo.onnx"), _native("echo_compare.onnx")) if native else (None, None)
        self.reset()

    def reset(self) -> None:
        self._s = {k: np.zeros(shape, np.float32) for k, shape in self.STATE.items()}
        self._s["P"] += 1
        self._s["bands"][[0, 1, 5]] = np.array([1e-4, .3, 1])[:, None]
        self._known: np.ndarray | None = None        # the filter when it last worked well
        self._came = np.zeros(LATELY, np.float32)    # what came back lately...
        self._should = np.zeros(LATELY, np.float32)  # ...and what should have, by that filter
        self._at = 0                                 # (both go round and round: this is where the oldest is)
        self._on = self._quiet = self._unsure = 0
        self._errs = np.zeros(3)                     # how much is left: by this filter, by the known one, by none
        self.steady = True
        self.again: tuple | None = None              # after clean() or moved(), if it did: (the `note` given with the sound
                                                     # where it did, everything since then done right, what was played)
        self.levels = np.zeros(1, np.float32)        # how loud the echo was at each step of the last sums
        self._past: list[tuple] = []                 # lately: (how things were, microphone, played, note, what was left)
        self.off = 0                                 # how far it has been moved
        self.slips = 0

    @property
    def level(self) -> float:
        """How loud the echo is, by its own account."""
        return float(self._s["level"])

    def clean(self, mic: np.ndarray, played: np.ndarray, note=None) -> np.ndarray:
        mic, played = (np.asarray(x, np.float32).reshape(-1, N) for x in (mic, played))
        before, n = self._s, len(mic)
        self.again = None
        out, y, should = self._steps(mic, played)
        self._past.append((before, mic, played, note, _left(mic, should)))
        while sum(len(p[1]) for p in self._past[1:]) >= AGAIN:
            del self._past[0]
        for i in range(n):
            if self._follow(mic[i], y[i], should[i]):
                out, y, should = (x[-n:] for x in self._over_again())
        return out.reshape(-1)

    def _over_again(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The echo has moved. Since when? Whatever leaves the least of it.
        From there, once more, the right way."""
        past = self._past
        mic, played = (np.concatenate([p[k] for p in past]) for k in (1, 2))
        self._s = {**past[0][0], "W": self._known}
        left = _left(mic, self._steps(mic, played)[2])
        was, starts = np.concatenate([p[4] for p in past]), np.cumsum([0] + [len(p[1]) for p in past[:-1]])
        k = int(np.argmin([was[:s].sum() + left[s:].sum() for s in starts]))
        s, (then, *_, note, _) = starts[k], past[k]
        self._s = {**then, "W": self._known}
        out, y, should = self._steps(mic[s:], played[s:])
        self._past = [({**then, "W": self._known}, mic[s:], played[s:], note, left[s:])]
        self.again = note, out.reshape(-1), played[s:].reshape(-1)
        return out, y, should

    def rest(self) -> None:
        """Nothing for it to do for a while: what comes next doesn't follow on from this."""
        self._past.clear()

    def _steps(self, mic: np.ndarray, played: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(cleaned, what should have come back by the filter as it is, ...and by the known one)"""
        s, knows = self._s, self._known is not None
        known = self._known if knows else s["W"]
        if self._run is not None:
            out, y, should, self.levels, *after = self._run(None, {"mic": mic, "played": played, "known": known,
                                                                   "knows": np.array(knows), **s})
            self._s = dict(zip(s, after))
            return out, y, should
        rows, self.levels = [], np.zeros(len(mic), np.float32)
        for i, (m, p) in enumerate(zip(mic, played)):
            rows.append(self._step(m, p, known if knows else None))
            self.levels[i] = self.level
        return tuple(np.stack(r).astype(np.float32) for r in zip(*rows))

    def _step(self, mic: np.ndarray, played: np.ndarray, known: np.ndarray | None) -> tuple:
        """What the native call does (scripts/make_echo_model.py has the same, line for line)."""
        s, w = self._s, np.sqrt(np.hanning(2 * N + 1)[:-1])
        W, P = _complex(s["W"]), s["P"]
        noise, left, R, Eb, Yb, gain0 = s["bands"]
        # 1: what should have come back, and what did
        x = np.concatenate([s["times"][0, N:], played])
        X = np.concatenate([np.fft.rfft(x)[None], _complex(s["X"])[:-1]])
        y = np.fft.irfft((X * W).sum(0))[N:]
        should = y if known is None else np.fft.irfft((X * _complex(known)).sum(0))[N:]
        e = mic - y
        es, ys = np.concatenate([s["times"][1, N:], e]), np.concatenate([s["times"][2, N:], y])
        E, S, Y = np.fft.rfft(np.concatenate([np.zeros(N), e])), np.fft.rfft(es * w), np.fft.rfft(ys * w)
        # 2: learn from the difference, less when somebody else is talking
        tiny = 1e-15
        noise = np.maximum(.7 * noise + .3 * _power(E), tiny)
        PX = P * _power(X)
        mu = 1 / (PX.sum(0) + .2 * noise + 1e-9)
        g = np.fft.irfft(X.conj() * mu * E * P, axis=1)
        g[:, N:] = 0
        G = np.fft.rfft(g, axis=1)
        # 3: turn down what's still explained by the voice (and only that)
        Eb = np.maximum(.55 * Eb + .45 * _power(S), tiny)
        Yb = np.maximum(.55 * Yb + .45 * _power(Y), tiny)
        seen = Eb / (Yb + 1e-9)
        now = np.where(seen < left, .86 * left + .14 * seen, np.minimum(left * 1.016, seen))
        left = np.where(Yb > 1e-5, now, left)
        R = np.maximum(np.maximum(left * Yb, .63 * R), tiny)
        gain = np.maximum(1 - 3 * R / (Eb + 1e-9), .05)
        gain = np.where(gain > gain0, .4 * gain0 + .6 * gain, gain)
        out = np.fft.irfft(S * gain) * w
        peak = np.abs(played).max()
        a = .9984 if max(peak, s["was"]) > 1e-4 else 1.0       # nothing's playing: nothing to unlearn
        W = (W + G) * a
        P = P * a * a * (1 - .5 * PX * mu) + (1 - a * a) * _power(W)
        after = {"X": _split(X), "W": _split(W), "P": P, "bands": np.stack([noise, left, R, Eb, Yb, gain]),
                 "times": np.stack([x, es, ys]), "ola": out[N:], "was": peak,
                 "level": max(np.sqrt(np.mean(y * y)), .8 * s["level"])}
        done = out[:N] + s["ola"]
        self._s = {k: np.asarray(v, np.float32) for k, v in after.items()}
        return done, y, should

    def _follow(self, mic: np.ndarray, y: np.ndarray, should: np.ndarray) -> bool:
        """Has the echo moved? True if the filter was moved with it."""
        known = self._known
        self._came[self._at:self._at + N], self._should[self._at:self._at + N] = mic, should
        self._at = (self._at + N) % LATELY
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
                # as it was half a second ago (it may have hiccuped since), unless it knew nothing yet
                self._known = self._past[-1 if known is None else 0][0]["W"]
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
        little early or late? (If so, `again` is what it should have been.)"""
        if self._known is None or self._quiet > 4 or not self._past:
            return False
        by, sure = self._moved(2048)
        if not (sure and by and self._catch_up(by)):
            return False
        self._over_again()
        return True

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
        w = np.roll(np.fft.irfft(_complex(self._known), axis=1)[:, :N].ravel(), by)
        w[:max(0, by)] = 0
        w[w.size + min(0, by):] = 0
        w = np.concatenate([w.reshape(PARTS, N), np.zeros((PARTS, N))], axis=1)
        self._known = _split(np.fft.rfft(w, axis=1)).astype(np.float32)
        self._s = {**self._s, "W": self._known}
        self.off += by

    def middle(self) -> int:
        """In a silence: move back to where it began. Returns how much further
        back to read what's played instead."""
        by = self.off
        if abs(by) < SLIP // 4:
            return 0
        self._move(-by)
        self.rest()
        return by

    def _moved(self, n: int) -> tuple[int, bool]:
        """(samples later than it should be, whether that's clear), by the last n samples"""
        if self._run_compare is not None:
            best, alike, alike_now = self._run_compare(None, {"came": self._came, "should": self._should,
                                                              "at": np.array([self._at]), "n": np.array([n])})
        else:
            best, alike, alike_now = self._compare(n)
        if alike < .4:
            return 0, False
        return (int(best) - SLIP, True) if alike > alike_now + .02 else (0, True)

    def _compare(self, n: int) -> tuple[int, float, float]:
        """What the other native call does."""
        i = np.arange(self._at - n, self._at)
        a, b = np.diff(self._came[i]), np.diff(self._should[i])
        c = np.fft.irfft(np.fft.rfft(a, LATELY) * np.fft.rfft(b, LATELY).conj())     # (n + SLIP fit in it)
        c = np.concatenate([c[-SLIP:], c[:SLIP + 1]]) / (np.sqrt((a @ a) * (b @ b)) + 1e-12)
        return int(c.argmax()), float(c.max()), float(c[SLIP])


def _complex(x: np.ndarray) -> np.ndarray:
    return x[..., :N + 1] + 1j * x[..., N + 1:]


def _split(x: np.ndarray) -> np.ndarray:
    return np.concatenate([x.real, x.imag], axis=-1)


def join(*parts: np.ndarray) -> np.ndarray:
    """np.concatenate, but keeping its turn (see _native)."""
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


def _left(mic: np.ndarray, should: np.ndarray) -> np.ndarray:
    """How much is left in each step."""
    return np.array([float(np.sum((m - s) ** 2)) for m, s in zip(mic, should)])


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
