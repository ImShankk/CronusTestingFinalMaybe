"""Whose turn is it? Hands-free listening, all the time, while Chronos talks too.

  Listener   sound in, events out: somebody started, paused, finished. No
             devices, no threads, no clock but the samples themselves.
  HandsFree  runs one on the real microphone. Words are worked out beside it,
             so nothing said in the meantime is missed.

You're finished when you go quiet and what you said sounds complete. If it
doesn't ("remind me to..."), you get longer.

While Chronos is talking, its own voice is taken out of the microphone
(echo.py) and whatever's left is somebody else. Its voice holds still at once
and what was said decides: an interruption, or a cough, a "mm-hm" or the
television, after which it carries on. Until it has talked for a second
without hearing itself, it doesn't listen while talking at all.
"""
from __future__ import annotations

import collections
import queue
import re
import threading
import time
from dataclasses import dataclass, field

import numpy as np

from chronos import console, sound
from chronos.echo import RATE, SLIP, Echo, Played, delay, join, loudest, loudness
from chronos.log import log
from chronos.speech import normalize

WINDOW = 512                     # 32 ms: what the speech detector works in
AT_ONCE = 16                     # this many windows in one go when it's behind (it takes little longer than one)


def _windows(seconds: float) -> int:
    return round(seconds * RATE / WINDOW)


BEFORE = _windows(.5)            # kept from before you're noticed, so no first syllable is lost
PAUSE = _windows(.5)             # quiet for this long: see whether that was all
PAUSE_OVER = _windows(.36)       # ...sooner when Chronos is holding its breath
LONGER = _windows(1.7)           # what you said didn't sound finished
PEEK = _windows(1.2)             # still going, over Chronos: see whether it's for Chronos
TAIL = _windows(.5)              # its voice hangs in the room this long after the last sound
HANGS = _windows(.25)            # ...most of it no longer than this
OVERLAP = _windows(.15)
LONGEST = _windows(30)
SURE = _windows(1.0)             # talked this long without hearing itself: it can listen while talking
LOST = _windows(6)               # talked this long and still can't: learn the room again
MEASURE = 40                     # windows of its voice to measure the speakers' delay by
FAINT = .11                      # a scrap of its own voice is quieter than this against the whole of it; you aren't
LONGER_OVER = _windows(1.1)


# ---- what the words say about whose turn it is ------------------------------------------
_HANGING = {"and", "but", "or", "so", "because", "cause", "to", "too", "the", "a", "an", "my", "your", "his", "their",
            "our", "of", "from", "with", "if", "than", "um", "uh", "er", "erm", "hmm", "like", "about", "im", "ill",
            "id", "ive", "lets", "whats"}
_HANGING_PAIRS = re.compile(r"(tell|ask|let|remind|message|text) (him|her|them|me)$")


def unfinished(text: str) -> bool:
    """"Remind me to", "send it to Tom and": there's more coming."""
    t = (text or "").strip()
    n = normalize(t)
    if not n or console.match(n):
        return False
    return (t[-1] not in ".!?\"'" or t.endswith("...") or n.split()[-1] in _HANGING
            or bool(_HANGING_PAIRS.search(n)))


_NODS = {"yes", "yeah", "yep", "yup", "ok", "okay", "right", "sure", "mm", "mhm", "mmhm", "mm hmm", "mm hm", "uh huh",
         "aha", "ah", "oh", "wow", "oh wow", "cool", "nice", "great", "good", "i see", "got it", "true", "really",
         "interesting", "hm", "hmm", "huh", "fair enough", "of course", "exactly", "alright", "all right", "oh okay",
         "oh right", "oh nice", "thats good", "thats great", "perfect", "lovely", "fine", "thats fine", "makes sense"}


def nod(text: str) -> bool:
    """What people say to show they're listening. It isn't an interruption."""
    n = normalize(text)
    words = n.split()
    return n in _NODS or (0 < len(words) <= 3 and all(w in _NODS for w in words))


def hush(text: str) -> bool:
    """Said over Chronos: stop talking. The name in front suffers most from
    being said over its voice ("Phrono stop"), so what matters is the end."""
    n = normalize(text)
    words = n.split()
    return console.match(text) == "stop" or (
        0 < len(words) <= 3 and words[-1] == "stop" and "dont" not in words and "?" not in text)


def along(text: str, saying: str) -> bool:
    """Two or three words of the very sentence it's saying: a scrap of its own
    voice, or you murmuring along. As a question, it's you asking."""
    n = normalize(text)
    return "?" not in text and 2 <= len(n.split()) <= 3 and f" {n} " in f" {normalize(saying)} "


def own_words(text: str, said: str) -> bool:
    """Chronos hearing itself: four words or more, nearly all of them in the
    order it just said them. (Fewer could be you repeating a word back.)"""
    heard, spoken = normalize(text).split(), normalize(said).split()
    if len(heard) < 4 or not spoken:
        return False
    best = [0] * (len(spoken) + 1)                # longest run of words in common, gaps allowed
    for w in heard:
        row = [0]
        for j, s in enumerate(spoken):
            row.append(best[j] + 1 if w == s else max(best[j + 1], row[j]))
        best = row
    if best[-1] < .7 * len(heard):
        return False
    # ...and close together: common words turn up in any order somewhere
    first = [i for i, w in enumerate(spoken) if w in heard]
    return any(sum(w in heard for w in spoken[i:i + len(heard) + 2]) >= .7 * len(heard) for i in first)


# ---- is it speech? ------------------------------------------------------------------------
class Voice:
    """How likely each 32 ms is to be somebody talking: the Silero detector that
    comes with faster-whisper, on the processor. If it can't be loaded, the
    simpler WebRTC one."""

    def __init__(self):
        try:
            import os

            import faster_whisper
            import onnxruntime as ort
            folder = os.path.join(os.path.dirname(faster_whisper.__file__), "assets")
            path = next(os.path.join(folder, f) for f in sorted(os.listdir(folder), reverse=True)
                        if f.startswith("silero_vad") and f.endswith(".onnx") and "encoder" not in f and "decoder" not in f)
            o = ort.SessionOptions()
            o.intra_op_num_threads = o.inter_op_num_threads = 1
            o.log_severity_level = 4
            self._run = ort.InferenceSession(path, o, providers=["CPUExecutionProvider"]).run
            self.reset()
            self(np.zeros(WINDOW, np.float32))
            self.kind = "silero"
        except Exception as e:
            log(f"[ears] the speech detector couldn't be loaded ({e!r}); using the simpler one")
            import webrtcvad
            self._run, self.kind = None, "webrtc"
            self._vad = webrtcvad.Vad(2)
        self.reset()

    def reset(self) -> None:
        # what it goes by from what came before (never changed in place, so it can be put back)
        self.mind = np.zeros((1, 1, 128), np.float32), np.zeros((1, 1, 128), np.float32), np.zeros(64, np.float32)

    def __call__(self, x: np.ndarray) -> list[float]:
        """One answer for each window in x."""
        x = x.reshape(-1, WINDOW)
        if self._run is None:
            return [float(self._vad.is_speech((np.clip(w[:480], -1, 1) * 32767).astype(np.int16).tobytes(), RATE)) for w in x]
        h, c, last = self.mind
        before = np.empty((len(x), 64 + WINDOW), np.float32)        # (each goes in with the end of the one before)
        for row, w in zip(before, x):
            row[:64], row[64:320], row[320:] = last, w[:256], w[256:]
            last = w[-64:].copy()
        p, h, c = self._run(None, {"input": before, "h": h, "c": c})
        self.mind = h, c, last
        return [float(v) for v in np.ravel(p)]


# ---- sound in, events out -------------------------------------------------------------------
@dataclass
class Said:
    """One go at saying something."""
    n: int
    over: bool                              # began while Chronos could be heard
    start: int                              # when, in windows
    sound: list = field(default_factory=list)
    voiced: int = 0
    quiet: int = 0
    asked: int = 0                          # how many times its words have been asked for
    asked_at: int = 0                       # ...and how much sound there was the last time
    peeked: bool = False
    dropped: bool = False                   # not for Chronos: wait for the end of it


class Listener:
    """feed() it each 32 ms, or several at once if it's behind. It returns
    what happened:

      ("start", said)            somebody began to speak
      ("words", said, sound, n)  work out the words: they've paused
      ("peek", said, sound)      ...they're still going, over Chronos
      ("end", said, text)        finished
      ("gone", said)             it was nothing, or not for Chronos
    """

    def __init__(self, voice, talking=lambda: False):
        self.voice = voice
        self.talking = talking              # Chronos has something left to say
        self.echo = Echo()
        self.sure = False                   # it has talked without hearing itself
        self.shift = 0                      # samples its delay should be corrected by (for Played)
        self.i = 0                          # windows so far
        self.said: Said | None = None
        self._n = 0
        self._words: dict[tuple[int, int], str] = {}
        self._far = -10 ** 6                # when its voice was last being played
        self._recent = collections.deque(maxlen=6)
        self._slips = 0                     # how often its echo has moved
        self._before = collections.deque(maxlen=BEFORE)
        self._clean = self._tried = 0
        self._lined_up = self._measured = False
        self._pairs = collections.deque(maxlen=2 * MEASURE)
        self._heard_far = 0
        self.lost = 0                       # times it has given up learning and begun again
        self._late = np.zeros(SLIP, np.float32)     # it listens 40 ms late, so an echo that comes early is no surprise
        self.good = False                   # just now, what was played and what was heard lined up

    # -- its own voice
    @property
    def playing(self) -> bool:
        return self.i - self._far <= TAIL

    def deaf(self, windows: int = 1) -> None:
        """Hear nothing for now (the talk key's down, or the phone's talking)."""
        self.i += windows
        self.echo.rest()
        self.said = None
        self._recent.clear()
        self._before.clear()

    def forget_room(self, lined_up: bool = False) -> None:
        """Something changed: the speakers, the volume, where the microphone is."""
        self.echo.reset()
        self.sure = False
        self._clean = self._tried = 0
        self._lined_up = self._measured = lined_up
        self._heard_far = 0
        self._pairs.clear()

    def _without_echo(self, mic: np.ndarray, played: np.ndarray, loud: list[bool]) -> np.ndarray:
        late = join(self._late, mic)
        mic, self._late = late[:mic.size], late[mic.size:]
        if not any(loud) and self.i + 1 - self._far > TAIL:
            self.echo.rest()                # nothing of it in the room
            return mic
        for k, on in enumerate(loud):
            if not self._lined_up:
                self._line_up(mic[k * WINDOW:][:WINDOW], played[k * WINDOW:][:WINDOW], on)
        return self.echo.clean(mic, played, self._now())

    def _line_up(self, mic: np.ndarray, played: np.ndarray, loud: bool) -> None:
        self._pairs.append((mic, played))
        self._heard_far += loud
        if self._heard_far < MEASURE:
            return
        self._heard_far, self._measured = 0, True
        d = delay(np.concatenate([m for m, _ in self._pairs]), np.concatenate([p for _, p in self._pairs]))
        if d is not None:                   # None: nothing of it reaches the microphone, so nothing to line up
            self._lined_up = True
            self._pairs.clear()
            if not SLIP + 64 <= d <= SLIP + 960:
                self.shift = d - SLIP - 160
                self.forget_room(lined_up=True)

    def _learn(self, p: float, loud: bool) -> None:
        if self.sure or not loud:
            return
        self._tried += 1
        self._clean = self._clean + 1 if p < .5 else 0
        if self._clean >= SURE and self._measured:
            self.sure = True
        elif self._tried >= LOST:
            self.lost += 1
            self.forget_room()

    # -- you
    def feed(self, mic: np.ndarray, played: np.ndarray) -> list[tuple]:
        loud, out = self._loud(played), []
        x = self._without_echo(mic, played, loud)
        if not self._again(out):
            self._go_through(x, loud, out, self.echo.steady)
            self._again(out)                # (what seemed to be somebody made it look again)
        self.good = loud[-1] and self.sure and self.echo.steady
        return out

    def _again(self, out: list[tuple]) -> bool:
        """Its echo turned out to have moved a moment ago: listen to that
        moment again, now that it can be taken out."""
        again, self.echo.again = self.echo.again, None
        if again is None or not self._back_to(again[0]):
            return False
        self._go_through(again[1], self._loud(again[2]), out, True)
        return True

    def _go_through(self, x: np.ndarray, loud: list[bool], out: list[tuple], steady: bool) -> None:
        levels = self.echo.levels
        for k, p in enumerate(self.voice(x)):
            self.i += 1
            if loud[k]:
                self._far = self.i
            step = levels.size - 2 * (len(loud) - k) + 1
            out += self._window(x[k * WINDOW:][:WINDOW], p, steady, float(levels[step]) if step >= 0 else 0.0)

    @staticmethod
    def _loud(played: np.ndarray) -> list[bool]:
        return [loudest(played[k:k + WINDOW]) > 1e-3 for k in range(0, played.size, WINDOW)]

    def _now(self) -> tuple:
        return self._n, self.i, self._far, tuple(self._recent), tuple(self._before), getattr(self.voice, "mind", None)

    def _back_to(self, then: tuple) -> bool:
        n, i, far, recent, before, mind = then
        if self.said is not None or n != self._n or not self.sure:
            return False                    # somebody has been noticed since
        self.i, self._far = i, far
        self._recent.clear()
        self._recent.extend(recent)
        self._before.clear()
        self._before.extend(before)
        self.voice.mind = mind
        self._slips = self.echo.slips
        return True

    def _window(self, x: np.ndarray, p: float, steady: bool, level: float) -> list[tuple]:
        self._learn(p, self._far == self.i)
        if not self.sure and (self.i - self._far <= HANGS or self.talking()):
            self.said = None                # it can't tell itself from you yet
            self._recent.clear()
            self._before.clear()
            return []
        s = self.said
        moved, self._slips = self._slips != self.echo.slips, self.echo.slips
        if s is None:
            self._before.append(x)
            if moved:
                self._recent.clear()        # what seemed to be you just now was that
            elif not self.playing:
                self._recent.append(p > .5)
            elif steady:                    # (if not, there's no telling yet: neither you nor nothing)
                self._recent.append(p > .6 and loudness(x) > FAINT * level)
            else:
                return []
            if sum(self._recent) < 4:
                return []
            if self.playing and self.echo.moved():
                self._recent.clear()        # that was Chronos, a little late
                return []
            began = self.i - 4
            self._n += 1
            self._recent.clear()
            over = self.talking() or began - self._far < OVERLAP
            self.said = s = Said(self._n, over, began, list(self._before), voiced=4)
            self._before.clear()
            return [("start", s)]
        s.sound.append(x)
        voiced = p > .35
        s.voiced += voiced
        s.quiet = 0 if voiced else s.quiet + 1
        if s.dropped:
            if s.quiet >= PAUSE:
                self.said = None
            return []
        out = []
        if s.over and not s.peeked and s.quiet == 0 and self.i - s.start >= PEEK:
            s.peeked = True
            out.append(("peek", s, np.concatenate(s.sound)))
        if s.quiet == (PAUSE_OVER if s.over else PAUSE) or s.asked_at < LONGEST <= len(s.sound):
            s.asked += 1
            s.asked_at = len(s.sound)
            out.append(("words", s, np.concatenate(s.sound), s.asked))
        text = self._words.get((s.n, s.asked))
        if text is not None and s.asked and (s.quiet >= len(s.sound) - s.asked_at or len(s.sound) >= LONGEST):
            more = unfinished(text)
            if s.over and more and len(text.split()) < 2:
                text = ""                       # "I": half a word isn't an interruption
            if not text or not more or s.quiet >= (LONGER_OVER if s.over else LONGER) or len(s.sound) >= LONGEST:
                self.said = None
                self._words.clear()
                out.append(("end", s, text) if text else ("gone", s))
        return out

    def words(self, s: Said, asked: int, text: str) -> None:
        """The words that were asked for."""
        self._words[(s.n, asked)] = text

    def drop(self, s: Said) -> None:
        """It isn't for Chronos."""
        s.dropped = True


# ---- on the real microphone ---------------------------------------------------------------------
class HandsFree:
    """One microphone session: runs until abort() is true (or there's a
    different microphone to use), or raises if the microphone fails.

      judge(text, over)  who it's for: "" if it's for Chronos, or why it isn't
      on_start()         somebody's talking to it (or might be)
      on_said(text, started, ended, over)
      deaf()             don't listen now
    """

    STUCK_S = 4.0

    def __init__(self, ears, mouth, *, judge, on_said, on_start=lambda over: None, on_gone=lambda over: None,
                 abort=lambda: False, deaf=lambda: False, talk_over=lambda: True, holds=lambda over: True, voice=None):
        self.ears, self.mouth = ears, mouth
        self.judge, self.on_said, self.on_start, self.on_gone = judge, on_said, on_start, on_gone
        self.abort, self.deaf, self.talk_over, self.holds = abort, deaf, talk_over, holds
        self.played = Played(time.perf_counter())      # (on Windows the other clock only moves every 16 ms)
        self.listener = Listener(voice or Voice(), talking=lambda: self.mouth.speaking)
        self._jobs: queue.Queue = queue.Queue()
        self._done = threading.Event()
        self._peeked: dict[int, str] = {}               # what they'd said so far, by Said.n
        self._false = collections.deque(maxlen=3)       # when it last stopped talking for nothing
        self._echoes = 0
        self._stumbles = 0.0
        self._carried_on, self._why = 0.0, ""           # when it last did, and why
        self.state = "off"

    def run(self) -> None:
        worker = threading.Thread(target=self._work, name="open-mic-words", daemon=True)
        worker.start()
        self.mouth.played = self.played
        try:
            with self.ears.stream(WINDOW) as stream:
                self.played.resync()
                while not self.abort():
                    if sound.let_go():
                        return                  # the speakers or the microphone changed: start again on the new ones
                    heard, lost = self._read(stream)
                    if heard is None:
                        return
                    if lost:
                        self._lost_some()
                    self.hear(heard)
        finally:
            self._done.set()
            if self.mouth.played is self.played:
                self.mouth.played = None
            self.mouth.release()

    def _read(self, stream):
        """The next 32 ms, or all there is if that's more. A microphone that
        goes quiet for good (the PC slept, it was unplugged) is an error, not
        a wait."""
        end = time.monotonic() + self.STUCK_S
        while (there := stream.read_available) < WINDOW:
            if self.abort():
                return None, False
            if time.monotonic() > end:
                raise RuntimeError("the microphone stopped sending sound")
            time.sleep(max(.002, (WINDOW - there) / RATE / 2))
        data, lost = stream.read(min(there // WINDOW, AT_ONCE) * WINDOW)
        return join(data[:, 0]), bool(lost)

    def _lost_some(self) -> None:
        self.played.resync()                 # some sound was lost: the two no longer line up
        self.listener.forget_room(lined_up=True)

    def hear(self, mic: np.ndarray) -> None:
        """32 ms from the microphone, or a few times that."""
        L = self.listener
        played = self.played.take(mic.size, time.perf_counter())
        if self.deaf() or (not self.talk_over() and self.mouth.speaking):
            L.deaf(mic.size // WINDOW)
            return
        for kind, s, *rest in L.feed(mic, played):
            if kind == "start":
                # stopped again as soon as it carried on, and again: that's not a person.
                # ("Right", "yeah", "wait" most likely is, so words count for less than nothing at all.)
                again = s.over and time.monotonic() - self._carried_on < 2.5
                self._stumbles = self._stumbles + (.4 if self._why == "nod" else 1) if again else 0
                if self._stumbles >= 2:
                    self._stumbles = 0
                    L.drop(s)
                    self._not_for_me(s, "echo")
                    L.said = None
                    continue
                self.on_start(s.over)
            elif kind in ("words", "peek"):
                self._jobs.put((kind, s, *rest))
            elif kind == "gone":
                self._not_for_me(s, "nothing")
            elif kind == "end":
                why = self.judge(rest[0], s.over)
                if why:
                    self._not_for_me(s, why)
                    continue
                now = time.monotonic()
                self.mouth.hold(8)            # until the main loop has dealt with it
                ago = WINDOW / RATE
                self.on_said(rest[0], now - (L.i - s.start) * ago - SLIP / RATE, now - s.quiet * ago, s.over)
        if L.shift:
            self.played.shift(L.shift)
            L.shift = 0
        elif L.good:
            self.played.good()
        elif not L.playing:
            self.played.drift()
            L.shift = L.echo.middle()
        s = L.said
        text = self._peeked.pop(s.n, "") if s is not None else ""
        if text and not s.dropped:
            why = self.judge(text, s.over)
            if why in ("echo", "room"):       # a "mm-hm" can still turn into a sentence
                L.drop(s)
                self._not_for_me(s, why)
        if s is not None and not s.dropped and L.i - s.start < _windows(15) and self._may_hold(s):
            self.mouth.hold(1)
        if self.ears.bus is not None and not L.playing:
            self.ears.bus.feed_mic(mic)
        self._tell(L)

    def _tell(self, L: Listener) -> None:
        was, self.state = self.state, "sure" if L.sure else "learning"
        if L.sure and was != "sure":
            log("[ears] I can tell my own voice from yours now; talk over me whenever you like")
        elif L.lost and not L.sure:
            log("[ears] my own voice still gets through after a few seconds of talking, so I can't be "
                "interrupted by voice yet; trying again")
        L.lost = 0

    def _may_hold(self, s: Said) -> bool:
        if not self.holds(s.over):
            return False
        if s.over and len(self._false) == 3 and time.monotonic() - self._false[0] < 90:
            return s.peeked and s.asked > 0   # it has stopped for nothing a lot lately: make sure first
        return True

    def _not_for_me(self, s: Said, why: str) -> None:
        self.mouth.release()
        self._carried_on, self._why = time.monotonic(), why
        if s.over and why != "nod":
            self._false.append(time.monotonic())
        if why == "echo":
            self._echoes += 1
            log(f"[ears] heard my own voice ({self._echoes}); learning the room again")
            self.listener.forget_room()
        elif s.over:
            log(f"[ears] somebody spoke while I was talking; carried on ({why})")
        self.on_gone(s.over)

    def _work(self) -> None:
        while not self._done.is_set():
            try:
                kind, s, heard, *n = self._jobs.get(timeout=.3)
            except queue.Empty:
                continue
            if s.dropped or (kind == "words" and n[0] != s.asked):
                continue                      # they've carried on since: there's a newer one, or will be
            try:
                text = self.ears.transcribe(heard)
            except Exception as e:
                log(f"[ears] couldn't work out the words: {e!r}")
                text = ""
            if kind == "words":
                self.listener.words(s, n[0], text)
            else:
                self._peeked = {s.n: text}
