"""The mouth: text in, voice out, interruptible at any moment.

Two threads. The synth thread turns queued text into audio with Kokoro
(local, free); the play thread streams that audio to the speakers in 40ms
blocks, feeding each block to the face as it plays.

No dead air between sentences. Kokoro only returns audio once a whole piece
of text is done, so a long sentence handed over in one go would leave the
line silent while it renders (on this CPU, about 0.4s per second of speech).
So each sentence is cut into clauses and each clause plays the moment it is
ready, while the next renders behind it. Kokoro also pads every piece with
its own silence; that is trimmed and replaced with a pause sized to the
punctuation, so the rhythm sounds like speech rather than a queue.

stop() bumps a generation counter: anything queued or half-played from the
old generation is dropped within one block. While Chronos thinks and has
nothing to say, the play thread writes a soft clock tick instead of silence.

If Kokoro can't load, Windows' built-in voice takes over, so the voice
degrades instead of going mute.
"""
from __future__ import annotations

import collections
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from functools import partial

import numpy as np

from chronos import sound
from chronos.log import log
from chronos import words
from chronos.speakable import speakable
from chronos.speech import for_speech

RATE = 24000
BLOCK = 960            # 40ms at 24kHz
SYNTH_LOCK = threading.Lock()   # one voice model; the phone's voice takes turns with this one
LOOK_S, LOOK_MAX_S = 1, 8       # no speakers: look again after this long, then less often (and only to say something)
GPU_AGAIN_S = 300      # the graphics card was full: use the processor for this long, then try it again
STOOD_STILL = .25      # seconds: the player looks far more often than this
IDLE_BLOCK = 240       # 10ms of silence while idle: new speech waits at most this long


def _tick_loop() -> np.ndarray:
    """One second of tick... tock, quiet enough to sit under a conversation."""
    loop = np.zeros(RATE, dtype=np.float32)
    for at, freq, amp in ((0.0, 2400.0, 0.050), (0.5, 1700.0, 0.038)):
        n = int(0.018 * RATE)
        t = np.arange(n) / RATE
        burst = np.sin(2 * np.pi * freq * t) * np.exp(-t * 260.0)
        burst += 0.25 * np.random.default_rng(7).standard_normal(n) * np.exp(-t * 600.0)
        s = int(at * RATE)
        loop[s:s + n] += (burst * amp).astype(np.float32)
    return loop


# Pause after a piece, by how it ends. Kokoro's own padding is trimmed first,
# so these ARE the gaps you hear between pieces. Measured against the old
# values (0.30 s after a full stop) they read as conversation, not dictation.
_PAUSE = {".": 0.17, "!": 0.17, "?": 0.20, ";": 0.13, ":": 0.13, ",": 0.06}
_SENT = re.compile(r"(?<=[.!?])\s+")
_CLAUSE = re.compile(r"(?<=[,;:])\s+")
MIN_CLAUSE = 28        # never split off a fragment shorter than this
SPLIT_OVER = 70        # only long sentences get split at commas


def clauses(text: str, split_long: bool = True) -> list[tuple[str, float]]:
    """Cut text into pieces: sentences, and (split_long) long sentences at
    their commas so the first part can play while the rest renders. Each cut
    is a seam in the prosody, so on a GPU, where a whole sentence renders in
    a few hundredths of a second, sentences stay whole.
    Returns (piece, pause_after)."""
    out = []
    for sent in (s.strip() for s in _SENT.split(text.strip())):
        if not sent:
            continue
        parts = [sent]
        if split_long and len(sent) > SPLIT_OVER:
            parts, cur = [], ""
            for frag in _CLAUSE.split(sent):
                cur = f"{cur} {frag}".strip()
                if len(cur) >= MIN_CLAUSE:
                    parts.append(cur)
                    cur = ""
            if cur:                       # a short tail joins the piece before it
                if parts:
                    parts[-1] = f"{parts[-1]} {cur}"
                else:
                    parts.append(cur)
        for p in parts:
            out.append((p, _PAUSE.get(p[-1], 0.12)))
    return out


def trim_silence(a: np.ndarray, thr: float = 0.004, keep: float = 0.025) -> np.ndarray:
    """Kokoro pads each piece with ~0.25s of silence before and ~0.45s after.
    Cut it back to the sound, keeping a margin for soft endings (s, f, th)."""
    loud = np.flatnonzero(np.abs(a) > thr)
    if loud.size == 0:
        return a[:0]
    pad = int(keep * RATE)
    return a[max(0, loud[0] - pad): loud[-1] + pad + 1]


class KokoroEngine:
    name = "kokoro"

    def __init__(self, voice: str, speed: float, device: str = "auto"):
        from kokoro import KPipeline
        self.voice = voice or "bm_george"
        self.speed = float(speed or 1.0)
        dev = None if (device or "auto") == "auto" else device     # None = GPU if there is one
        self.pipe = KPipeline(lang_code=self.voice[0], repo_id="hexgrad/Kokoro-82M", device=dev)
        try:
            self.device = str(self.pipe.model.device)
        except Exception:
            self.device = "cpu"

        self._gpu, self._back_at = "" if self.device == "cpu" else self.device, 0.0

    def _move(self, device: str) -> None:
        self.pipe.model.to(device)
        self.device = device

    def _say(self, piece: str) -> list[np.ndarray]:
        out = []
        for _, _, audio in self.pipe(piece, voice=self.voice, speed=self.speed):
            if hasattr(audio, "detach"):                     # a torch tensor, maybe on the GPU
                audio = audio.detach().float().cpu().numpy()
            a = trim_silence(np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0))
            if a.size:
                out.append(a)
        return out

    def synth(self, text: str):
        if self._gpu and self.device == "cpu" and time.monotonic() >= self._back_at:
            self._try_gpu()
        for piece, pause in clauses(text, split_long=self.device == "cpu"):
            try:
                parts = self._say(piece)
            except RuntimeError as e:
                if self.device == "cpu":
                    raise
                # a game has the graphics card's memory: slower is better than silent
                log(f"[mouth] the voice failed on the graphics card ({str(e)[:100]}); using the processor for now")
                self._back_at = time.monotonic() + GPU_AGAIN_S
                self._move("cpu")
                parts = self._say(piece)
            yield from parts
            yield np.zeros(int(pause * RATE), dtype=np.float32)

    def _try_gpu(self) -> None:
        self._back_at = time.monotonic() + GPU_AGAIN_S
        try:
            self._move(self._gpu)
            self._say("Ready.")
            log("[mouth] the voice is back on the graphics card")
        except RuntimeError:
            self._move("cpu")


class SapiEngine:
    """Windows' own voice through PowerShell. Slow to start, but always there."""
    name = "windows"

    def synth(self, text: str):
        import soundfile as sf
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        # The words never become part of the command: PowerShell takes several
        # kinds of quote mark for the end of a string, and would run the rest.
        script = ("Add-Type -AssemblyName System.Speech; "
                  "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                  "$s.SetOutputToWaveFile($env:CHRONOS_SAY_TO); $s.Speak($env:CHRONOS_SAY); $s.Dispose()")
        try:
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           env=dict(os.environ, CHRONOS_SAY=text.replace("\0", " ")[:8000], CHRONOS_SAY_TO=path),
                           capture_output=True, timeout=30, check=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            data, sr = sf.read(path, dtype="float32", always_2d=False)
            if data.ndim > 1:
                data = data.mean(axis=1)
            if sr != RATE and data.size:
                x = np.linspace(0, data.size - 1, int(data.size * RATE / sr))
                data = np.interp(x, np.arange(data.size), data).astype(np.float32)
            yield data
        finally:
            try:
                os.remove(path)
            except OSError:
                pass


def _step_back(audio: np.ndarray, i: int) -> int:
    """Where to carry on after being held at sample i: the quietest moment
    from a second before that to a fifth of a second before."""
    spots = range(max(0, i - RATE), max(1, i - RATE // 5), BLOCK // 2)
    return min(spots, key=lambda j: float(np.square(audio[j:j + BLOCK]).sum()), default=0)


def _output_paths(sd):
    """Windows' WASAPI path buffers about 25 ms of audio where the default
    MME path buffers about 95 ms: that difference is heard on every reply and
    every interruption. WASAPI is tried first (resampling 24 kHz to the
    device's rate itself), MME stays as the fallback."""
    paths = []
    try:
        for api in sd.query_hostapis():
            if api["name"] == "Windows WASAPI" and api["default_output_device"] >= 0:
                paths.append(("WASAPI", {"device": api["default_output_device"],
                                         "extra_settings": sd.WasapiSettings(auto_convert=True)}))
    except Exception:
        pass
    paths.append(("default (MME)", {}))
    return paths


def bell() -> np.ndarray:
    t = np.arange(int(RATE * 0.62)) / RATE
    def note(hz):
        return sum(a * np.sin(2 * np.pi * hz * k * t) * np.exp(-t * d) for k, a, d in ((1, 1.0, 6), (2, .35, 9), (3.01, .15, 14)))
    pair = note(784.0)
    later = int(RATE * 0.16)
    pair[later:] += note(1046.5)[:-later]
    pair *= np.minimum(1, t / 0.004) * np.minimum(1, (t[-1] - t) / 0.05)          # no clicks at either end
    return np.concatenate([pair, np.zeros(int(RATE * 0.1))] * 3).astype(np.float32) * 0.16


class Mouth:
    def __init__(self, cfg: dict, bus, mute: bool = False):
        self.cfg = cfg
        self.bus = bus
        self.mute = mute
        self.engine = None
        self._engine_lock = threading.Lock()
        self._gen = 0
        self._text_q: queue.Queue = queue.Queue()
        self._audio_q: queue.Queue = queue.Queue(maxsize=64)
        self._pending = 0                 # utterances queued or playing
        self._plock = threading.Lock()
        self._idle = threading.Event()
        self._idle.set()
        self._ticking = False
        self._tick = _tick_loop()
        self._tick_pos = 0
        self._stop = threading.Event()
        self.on_drained = None            # called when the last utterance ends
        self.played = None                # echo.Played, while the microphone is always on
        self.saying = ""                  # the sentence you're hearing now...
        self.said: collections.deque = collections.deque(maxlen=6)   # ...and the last few
        self._held_until = self._looked = 0.0     # ...and when the player last looked at it
        self._stream = None
        self._waits, self._again_at = 0, 0.0      # times there was no output, and when to look again
        threading.Thread(target=self._synth_loop, name="mouth-synth", daemon=True).start()
        self._player = threading.Thread(target=self._play_loop, name="mouth-play", daemon=True)
        self._player.start()

    # ---- engine --------------------------------------------------------------
    def warm(self):
        with self._engine_lock:
            if self.engine is not None:
                return self.engine
            device = self.cfg.get("tts_device") or "auto"
            for dev in dict.fromkeys((device, "cpu")):     # (a full graphics card is no reason to lose the voice)
                try:
                    t = time.time()
                    engine = KokoroEngine(self.cfg.get("voice"), self.cfg.get("speed", 1.0), dev)
                    list(engine.synth("Ready."))           # first call is the slow one
                    log(f"[mouth] kokoro ready ({engine.voice} on {engine.device}) in {time.time() - t:.1f}s")
                    self.engine = engine
                    return engine
                except Exception as e:
                    log(f"[mouth] kokoro failed on {dev} ({e!r})")
            if sys.platform == "win32":
                log("[mouth] using the Windows voice")
                self.engine = SapiEngine()
            return self.engine

    # ---- public ----------------------------------------------------------------
    @property
    def speaking(self) -> bool:
        return not self._idle.is_set()

    def say(self, text: str, on_start=None, exact: bool = False) -> None:
        """Queue text. on_start() runs the moment its audio starts playing
        (captions use it to follow the voice instead of racing ahead).
        `exact`: a question you'll answer; taught words don't change it."""
        plain = for_speech(text)                 # captions keep the written form
        text = written = speakable(plain)
        if not text:
            return
        if not exact and (said := words.spoken(plain)) != plain:
            text = speakable(said)

        def begin():
            self.saying = written
            self.said.append(written)
            if on_start is not None:
                on_start()
        # all of it at once: something finishing or being stopped on another
        # thread at this moment must not count this as finished too
        with self._plock:
            self._pending += 1
            self._idle.clear()
            self.bus.set_voice(True)
            self._text_q.put((self._gen, text, begin))

    def tail(self) -> float:
        """How long after it has finished the last of it can still be heard:
        what's in the sound card, and the room."""
        return float(getattr(self._stream, "latency", 0) or 0) + .1

    def ring(self) -> None:
        """Two soft bell notes, three times, in turn with what's being said. For a timer."""
        with self._plock:
            self._pending += 1
            self._idle.clear()
            self.bus.set_voice(True)
            self._text_q.put((self._gen, bell(), None))

    @property
    def held(self) -> bool:
        return time.monotonic() < self._held_until

    def hold(self, seconds: float) -> None:
        """Somebody's talking: stop where it is, ready to carry on. It wears
        off by itself unless it's renewed, so nothing can leave it holding."""
        self._held_until = max(self._held_until, time.monotonic() + seconds)

    def _still(self) -> bool:
        """The player asks, every few hundredths of a second. If the whole PC
        stood still for a moment, nobody could renew it: that time doesn't
        count, or half a word would slip out on top of you."""
        now = time.monotonic()
        gap, self._looked = now - self._looked, now
        if gap > STOOD_STILL and self._held_until > now - gap:
            self._held_until += gap
        return now < self._held_until

    def release(self) -> None:
        self._held_until = 0.0

    def stop(self) -> None:
        """Cut off mid-word and forget everything queued."""
        self.release()
        with self._plock:
            self._gen += 1
            self._pending = 0
            for q in (self._text_q, self._audio_q):
                try:
                    while True:
                        q.get_nowait()
                except queue.Empty:
                    pass
            self.bus.set_voice(False)
            self._idle.set()

    def set_ticking(self, on: bool) -> None:
        self._ticking = bool(on) and bool(self.cfg.get("thinking_tick", True))
        if on:
            self._tick_pos = 0

    def wait_done(self, timeout: float | None = None) -> bool:
        return self._idle.wait(timeout)

    def shutdown(self) -> None:
        self.stop()
        self._stop.set()
        if threading.current_thread() is not self._player:
            self._player.join(1)          # it lets go of the speakers itself

    # ---- threads -------------------------------------------------------------
    def _finish_one(self, gen: int) -> None:
        with self._plock:
            if gen != self._gen:
                return
            self._pending = max(0, self._pending - 1)
            done = self._pending == 0
            if done:
                self.bus.set_voice(False)
                self._idle.set()
        if done:
            cb = self.on_drained
            if cb:
                try:
                    cb()
                except Exception:
                    pass

    def _synth_loop(self):
        while not self._stop.is_set():
            try:
                gen, text, on_start = self._text_q.get(timeout=0.2)
            except queue.Empty:
                continue
            if gen != self._gen:
                continue
            if isinstance(text, np.ndarray):           # a sound, not words: it needs no voice
                self._audio_q.put((gen, text, on_start))
                self._audio_q.put((gen, None, None))
                continue
            engine = self.warm()
            try:
                if engine is not None:
                    with SYNTH_LOCK:
                        for audio in engine.synth(text):
                            if gen != self._gen:
                                break
                            self._audio_q.put((gen, audio, on_start))
                            on_start = None
            except Exception as e:
                log(f"[mouth] synth failed for {text[:60]!r}: {e!r}")
            self._audio_q.put((gen, None, on_start))   # end of this utterance

    def _let_go(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            sound.closed(stream)

    def _open(self):
        """The speakers, opened if they aren't. None (for now) if there are
        none: they may be asleep, or come back when something's plugged in."""
        if self.mute:
            return None
        if self._stream is not None:
            if not sound.let_go():
                return self._stream
            self._let_go()                   # somebody wants a fresh look, or there's a new default
        if sound.stale() and sound.look_again():
            self._waits, self._again_at = 0, 0.0
        if time.monotonic() < self._again_at:
            return None
        try:
            sound.watch()
            import sounddevice as sd
            for again in (False, True):
                for label, kw in _output_paths(sd):
                    try:
                        self._stream = sound.opened(partial(sd.OutputStream, samplerate=RATE, channels=1,
                                                            dtype="float32", latency="low", **kw))
                        log(f"[mouth] audio out via {label} (buffer {self._stream.latency * 1000:.0f} ms)")
                        self._waits = 0
                        return self._stream
                    except Exception as e:
                        if not self._waits:
                            log(f"[mouth] audio out via {label} unavailable: {str(e)[:100]}")
                if again or not sound.look_again():      # it may only be the list that's out of date
                    break
            if not self._waits:
                log("[mouth] no audio output for now; I'll keep looking")
        except (ImportError, OSError) as e:  # no sound system on this computer at all
            log(f"[mouth] no sound here ({e!r}); running silent")
            self.mute = True
            return None
        self._waits += 1
        self._again_at = time.monotonic() + min(LOOK_S * 2 ** (self._waits - 1), LOOK_MAX_S)
        return None

    def _write(self, block: np.ndarray) -> None:
        stream = self._open()
        played = self.played
        if played is not None and stream is not None:
            played.put(block, time.perf_counter())       # so the microphone can tell this voice from yours
        if stream is None:
            time.sleep(block.size / RATE)
            return
        try:
            stream.write(block.reshape(-1, 1))
        except Exception as e:
            if self._stop.is_set():
                return
            log(f"[mouth] output error ({e!r}); reopening on whatever there is now")
            self._let_go()
            sound.look_again()

    def _play_loop(self):
        try:
            self._play()
        finally:
            self._let_go()                # drop what's buffered; we're leaving

    def _play(self):
        silence = np.zeros(IDLE_BLOCK, dtype=np.float32)
        while not self._stop.is_set():
            still = self._still()
            try:
                gen, audio, on_start = self._audio_q.get(timeout=0.005)
            except queue.Empty:
                if self._ticking and not self.speaking and not still:
                    end = self._tick_pos + IDLE_BLOCK
                    if end > self._tick.size:
                        self._tick_pos, end = 0, IDLE_BLOCK
                    self._write(self._tick[self._tick_pos:end])
                    self._tick_pos = end
                elif self._stream is not None:
                    self._write(silence)          # keep the device warm, no pops
                continue
            while self._still() and gen == self._gen and not self._stop.is_set():
                self._write(silence)              # you're talking: don't start on top of you
            if gen != self._gen:
                continue
            if on_start is not None:
                try:
                    on_start()
                except Exception as e:
                    log(f"[mouth] on_start failed: {e!r}")
            if audio is None:
                self._finish_one(gen)
                continue
            i, paused = 0, False
            while i < audio.size and gen == self._gen and not self._stop.is_set():
                block = audio[i:i + BLOCK]       # the last one may be short; no padding
                if self._still():
                    self._write(silence if paused else block * np.linspace(1, 0, block.size, dtype=np.float32))
                    paused = True
                    continue
                if paused:                       # carry on from just before, between two words if there's a gap
                    i, paused = _step_back(audio, i), False
                    block = audio[i:i + BLOCK]
                    block = block * np.linspace(0, 1, block.size, dtype=np.float32)
                self.bus.feed_audio(block)
                self._write(block)
                i += BLOCK
