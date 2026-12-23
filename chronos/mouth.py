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

import numpy as np

from chronos.log import log
from chronos.speakable import speakable
from chronos.speech import for_speech

RATE = 24000
BLOCK = 960            # 40ms at 24kHz
SYNTH_LOCK = threading.Lock()   # one voice model; the phone's voice takes turns with this one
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

    def synth(self, text: str):
        for piece, pause in clauses(text, split_long=self.device == "cpu"):
            for _, _, audio in self.pipe(piece, voice=self.voice, speed=self.speed):
                if hasattr(audio, "detach"):                     # a torch tensor, maybe on the GPU
                    audio = audio.detach().float().cpu().numpy()
                a = trim_silence(np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0))
                if a.size:
                    yield a
            yield np.zeros(int(pause * RATE), dtype=np.float32)


class SapiEngine:
    """Windows' own voice through PowerShell. Slow to start, but always there."""
    name = "windows"

    def synth(self, text: str):
        import soundfile as sf
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        safe = text.replace("'", "''")
        script = ("Add-Type -AssemblyName System.Speech; "
                  "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                  f"$s.SetOutputToWaveFile('{path}'); $s.Speak('{safe}'); $s.Dispose()")
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", script],
                           capture_output=True, timeout=30,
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
        self._held_until = 0.0
        self._stream = None
        threading.Thread(target=self._synth_loop, name="mouth-synth", daemon=True).start()
        threading.Thread(target=self._play_loop, name="mouth-play", daemon=True).start()

    # ---- engine --------------------------------------------------------------
    def warm(self):
        with self._engine_lock:
            if self.engine is not None:
                return self.engine
            try:
                t = time.time()
                self.engine = KokoroEngine(self.cfg.get("voice"), self.cfg.get("speed", 1.0),
                                           self.cfg.get("tts_device", "auto"))
                list(self.engine.synth("Ready."))          # first call is the slow one
                log(f"[mouth] kokoro ready ({self.engine.voice} on {self.engine.device}) "
                    f"in {time.time() - t:.1f}s")
            except Exception as e:
                log(f"[mouth] kokoro failed ({e!r}); using the Windows voice")
                self.engine = SapiEngine() if sys.platform == "win32" else None
            return self.engine

    # ---- public ----------------------------------------------------------------
    @property
    def speaking(self) -> bool:
        return not self._idle.is_set()

    def say(self, text: str, on_start=None) -> None:
        """Queue text. on_start() runs the moment its audio starts playing
        (captions use it to follow the voice instead of racing ahead)."""
        text = speakable(for_speech(text))       # captions keep the written form
        if not text:
            return
        with self._plock:
            self._pending += 1
            self._idle.clear()
            gen = self._gen
        self.bus.set_voice(True)

        def begin():
            self.saying = text
            self.said.append(text)
            if on_start is not None:
                on_start()
        self._text_q.put((gen, text, begin))

    @property
    def held(self) -> bool:
        return time.monotonic() < self._held_until

    def hold(self, seconds: float) -> None:
        """Somebody's talking: stop where it is, ready to carry on. It wears
        off by itself unless it's renewed, so nothing can leave it holding."""
        self._held_until = max(self._held_until, time.monotonic() + seconds)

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
        if self._stream is not None:
            try:
                self._stream.abort()      # drop what's buffered; we're leaving
                self._stream.close()
            except Exception:
                pass
            self._stream = None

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

    def _open(self):
        if self.mute or self._stream is not None:
            return self._stream
        import sounddevice as sd
        for label, kw in _output_paths(sd):
            try:
                stream = sd.OutputStream(samplerate=RATE, channels=1, dtype="float32",
                                         latency="low", **kw)
                stream.start()
                self._stream = stream
                log(f"[mouth] audio out via {label} (buffer {stream.latency * 1000:.0f} ms)")
                return stream
            except Exception as e:
                log(f"[mouth] audio out via {label} unavailable: {str(e)[:100]}")
        log("[mouth] no audio output at all; running silent")
        self.mute = True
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
            # a device unplugged or the default changed: the next write
            # reopens on whatever the default is now
            log(f"[mouth] output error ({e!r}); reopening")
            try:
                stream.abort()
                stream.close()
            except Exception:
                pass
            self._stream = None
            time.sleep(0.2)

    def _play_loop(self):
        silence = np.zeros(IDLE_BLOCK, dtype=np.float32)
        while not self._stop.is_set():
            try:
                gen, audio, on_start = self._audio_q.get(timeout=0.005)
            except queue.Empty:
                if self._ticking and not self.speaking and not self.held:
                    end = self._tick_pos + IDLE_BLOCK
                    if end > self._tick.size:
                        self._tick_pos, end = 0, IDLE_BLOCK
                    self._write(self._tick[self._tick_pos:end])
                    self._tick_pos = end
                elif self._stream is not None:
                    self._write(silence)          # keep the device warm, no pops
                continue
            while self.held and gen == self._gen and not self._stop.is_set():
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
                if self.held:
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
