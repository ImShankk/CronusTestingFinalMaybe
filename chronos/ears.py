"""The ears: microphone in, words out. All local (faster-whisper).

Two ways to listen:
  record_held   push to talk: the mic opens when the key goes down and
                closes when it comes up. Closed otherwise, so room audio and
                Chronos's own voice can never trigger a turn.
  hands-free    always listening: turns.py, on the stream opened here.
"""
from __future__ import annotations

import glob
import os
import re
import sys
import threading
import time
from contextlib import contextmanager

import numpy as np

from chronos import sound, words
from chronos.log import log

RATE = 16000
FRAME = 480            # 30ms, a size webrtcvad accepts
GPU_AGAIN_S = 300      # the graphics card was full: use the processor for this long, then try it again
TAIL_FRAMES = 3        # recorded after the talk key comes up
REPEATS = 2.4          # squeezes smaller than this many times: the same scrap over and over
# Whisper's own score for how sure it is. Real words said alone get -0.6 or
# better; what it makes up in noise, -0.7 or worse, and mostly below -1.
UNSURE = -1.0

# What Whisper tends to "hear" in near-silence.
_JUNK = {"thank you", "thanks for watching", "you", "bye", "thank you very much",
         "so", "okay", "uh", "um", "hmm"}


def _add_cuda_dll_dirs() -> None:
    """Let CTranslate2 find cuBLAS and cuDNN on Windows. The CUDA build of
    PyTorch (setup.bat gpu) ships exactly the CUDA 12 / cuDNN 9 libraries it
    needs in torch/lib, so one download serves both the voice and the ears.
    Standalone NVIDIA wheels are honored too."""
    if sys.platform != "win32":
        return
    import importlib.util
    dirs = []
    spec = importlib.util.find_spec("torch")
    if spec and spec.submodule_search_locations:
        dirs.append(os.path.join(list(spec.submodule_search_locations)[0], "lib"))
    dirs += glob.glob(os.path.join(sys.prefix, "Lib", "site-packages", "nvidia", "*", "bin"))
    for d in dirs:
        if os.path.isdir(d):
            try:
                os.add_dll_directory(d)
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            except OSError:
                pass


def mics() -> list[str]:
    """The microphones plugged in, by name, once each (Windows lists every one
    again for each of its sound systems)."""
    try:
        import sounddevice as sd
        api = sd.query_devices(kind="input")["hostapi"]
        return list(dict.fromkeys(d["name"] for d in sd.query_devices() if d["max_input_channels"] > 0 and d["hostapi"] == api))
    except Exception:
        return []


def find_mic(name: str):
    """Input device index by name: exact first, then substring. None = default."""
    if not name:
        return None
    import sounddevice as sd
    try:
        devices = [(i, d["name"]) for i, d in enumerate(sd.query_devices())
                   if d["max_input_channels"] > 0]
    except Exception:
        return None
    for i, n in devices:
        if n == name:
            return i
    for i, n in devices:
        if name.lower() in n.lower():
            return i
    log(f"[ears] no mic matching {name!r}; using the default. Inputs: {[n for _, n in devices]}")
    return None


def _bare(text: str) -> str:
    return " ".join(text.lower().strip(" .,!?").split())


def _made_up(segment, names: set[str] = frozenset()) -> bool:
    """What Whisper writes for a bang or a hum: one scrap over and over, or a
    word or two it isn't sure of at all, often a name it was told to expect.
    `names`: the words of those, which nobody says three times and nothing else."""
    sure, few = getattr(segment, "avg_logprob", 0), len(segment.text.split()) < 4
    words = re.findall(r"[^\W_]+", segment.text.lower())
    only_names = len(words) >= 3 * len(set(words)) > 0 and names.issuperset(words)
    if getattr(segment, "compression_ratio", 0) <= REPEATS and not only_names and not (
            few and (sure < UNSURE or sure < -.65 and _bare(segment.text) in _JUNK)):
        return False
    log("[ears] left out what was only noise")
    return True


class Ears:
    def __init__(self, cfg: dict, bus=None):
        self.cfg = cfg
        self.bus = bus
        self.model = None
        self.device_desc = ""
        self._lock = threading.Lock()
        self._spare = None                  # the same on the processor, for when the graphics card is full
        self._gpu_at = 0.0                  # when to try the graphics card again
        self.know([])

    def know(self, names: list[str]) -> None:
        """Names to expect. Whisper writes the ones it has been shown. Its own
        comes first and last, so a long list never costs it the wake word."""
        own = [n for n in (self.cfg.get("name"), self.cfg.get("user_name")) if n]
        listed = own + [n for n in names if n not in own] + (own[:1] if names else [])
        self.prompt = ", ".join(listed) + "." if listed else None
        # (its own name isn't one of them: you may well call it three times)
        self.names = set(re.findall(r"[^\W_]+", " ".join(listed).lower())) - set(re.findall(r"[^\W_]+", str(self.cfg.get("name") or "").lower()))

    def warm(self):
        with self._lock:
            if self.model is not None:
                return self.model
            from faster_whisper import WhisperModel
            name = self.cfg.get("stt_model") or "small.en"
            want = (self.cfg.get("stt_device") or "auto").lower()
            tries = []
            if want in ("auto", "cuda"):
                tries.append(("cuda", "float16"))
            if want in ("auto", "cpu"):
                tries.append(("cpu", "int8"))
            if want in ("auto", "cuda"):
                _add_cuda_dll_dirs()
            last = None
            for device, compute in tries:
                try:
                    t = time.time()
                    m = WhisperModel(name, device=device, compute_type=compute)
                    # CUDA libraries load lazily, so prove it on real work
                    list(m.transcribe(np.zeros(RATE // 2, dtype=np.float32), language="en")[0])
                    self.model, self.device_desc = m, f"{name} on {device}"
                    log(f"[ears] whisper ready: {self.device_desc} ({time.time() - t:.1f}s)")
                    return m
                except Exception as e:
                    last = e
                    log(f"[ears] whisper on {device} unavailable: {str(e)[:120]}")
            raise RuntimeError(f"speech recognition failed to load: {last}")

    def transcribe(self, audio: np.ndarray) -> str:
        """Words, or "" (with the reason in the log: an empty result must
        never be a mystery)."""
        if audio is None or audio.size < RATE * 0.25:
            log("[ears] too short to be speech")
            return ""
        dur = audio.size / RATE
        rms = float(np.sqrt(np.mean(np.square(audio, dtype=np.float64))))
        if rms < 0.0012:
            log(f"[ears] {dur:.1f}s of near-silence (level {rms:.4f}); is the right mic selected?")
            return ""
        t = time.time()
        self.warm()
        with self._lock:      # one transcription at a time (key and open mic share the model)
            text = self._words(audio)
        if _bare(text) in _JUNK and audio.size < RATE * 1.5:
            log(f"[ears] dropped {text!r} (what Whisper hears in noise)")
            return ""
        log(f"[ears] {dur:.1f}s heard in {time.time() - t:.2f}s (level {rms:.3f})"
            + ("" if text else ", no words"))
        return words.right(text, self.names)

    def _words(self, audio: np.ndarray) -> str:
        # A hum can set it writing names until it's full, six times over. Nobody says more than this in so short a time.
        s = audio.size / RATE
        most = 30 + int(s * 10) if s < 12 else None

        def hear(model) -> str:
            segments, _ = model.transcribe(          # (hotwords: like a prompt, but for all of a long recording)
                audio, language="en", beam_size=1, condition_on_previous_text=False,
                without_timestamps=True, hotwords=self.prompt, vad_filter=False, max_new_tokens=most)
            return " ".join(s.text.strip() for s in segments if not _made_up(s, self.names)).strip()
        on_gpu = self.device_desc.endswith(" on cuda")
        if not on_gpu or time.monotonic() >= self._gpu_at:
            try:
                return hear(self.model)
            except RuntimeError as e:
                if not on_gpu:
                    raise
                # a game has the graphics card's memory: a second slower is better than not heard
                self._gpu_at = time.monotonic() + GPU_AGAIN_S
                log(f"[ears] whisper failed on the graphics card ({str(e)[:100]}); using the processor for now")
        if self._spare is None:
            from faster_whisper import WhisperModel
            self._spare = WhisperModel(self.cfg.get("stt_model") or "small.en", device="cpu", compute_type="int8")
        return hear(self._spare)

    # ---- capture ---------------------------------------------------------------
    @contextmanager
    def stream(self, block: int = FRAME):
        """The microphone, open and listening."""
        import sounddevice as sd

        def make():
            return sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=block,
                                  device=find_mic(self.cfg.get("mic_device", "")))
        sound.watch()
        if sound.stale():
            sound.look_again()
        try:
            stream = sound.opened(make)
        except Exception as e:                  # what's plugged in may have changed
            log(f"[ears] the microphone didn't open ({str(e)[:100]}); looking at what's plugged in")
            if not sound.look_again():
                raise
            stream = sound.opened(make)
        try:
            yield stream
        finally:
            sound.closed(stream)

    def record_held(self, is_held, max_s: float = 90.0, min_s: float = 0.3):
        """Record while is_held() is true. Returns float32 audio or None."""
        chunks = []
        t0 = time.time()
        with self.stream() as stream:
            while is_held() and time.time() - t0 < max_s:
                data, _ = stream.read(FRAME)
                block = data[:, 0].copy()
                chunks.append(block)
                if self.bus:
                    self.bus.feed_mic(block)
            # the last syllable often lands just after the key comes up:
            # 90 ms of tail catches it without making every turn wait 150
            for _ in range(TAIL_FRAMES):
                data, _ = stream.read(FRAME)
                chunks.append(data[:, 0].copy())
        audio = np.concatenate(chunks) if chunks else np.zeros(0, np.float32)
        if audio.size < RATE * min_s:
            return None
        return audio
