"""The ears: microphone in, words out. All local (faster-whisper).

Two ways to listen:
  record_held   push to talk: the mic opens when the key goes down and
                closes when it comes up. Closed otherwise, so room audio and
                Chronos's own voice can never trigger a turn.
  listen_once   hands-free: always listening, voice activity detection
                decides where an utterance starts and ends.
"""
from __future__ import annotations

import collections
import glob
import os
import sys
import threading
import time

import numpy as np

from chronos.log import log

RATE = 16000
FRAME = 480            # 30ms, a size webrtcvad accepts
TAIL_FRAMES = 3        # recorded after the talk key comes up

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


class Ears:
    def __init__(self, cfg: dict, bus=None):
        self.cfg = cfg
        self.bus = bus
        self.model = None
        self.device_desc = ""
        self._lock = threading.Lock()
        self.mic = find_mic(cfg.get("mic_device", ""))
        prompt_names = ", ".join(n for n in (cfg.get("name"), cfg.get("user_name")) if n)
        self.prompt = f"{prompt_names}." if prompt_names else None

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
        model = self.warm()
        with self._lock:      # one transcription at a time (key and open mic share the model)
            segments, _ = model.transcribe(
                audio, language="en", beam_size=1, condition_on_previous_text=False,
                without_timestamps=True, initial_prompt=self.prompt, vad_filter=False)
            text = " ".join(s.text.strip() for s in segments).strip()
        n = " ".join(text.lower().strip(" .,!?").split())
        if n in _JUNK and audio.size < RATE * 1.5:
            log(f"[ears] dropped {text!r} (what Whisper hears in noise)")
            return ""
        log(f"[ears] {dur:.1f}s heard in {time.time() - t:.2f}s (level {rms:.3f})"
            + ("" if text else ", no words"))
        return text

    # ---- capture ---------------------------------------------------------------
    def _stream(self):
        import sounddevice as sd
        return sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                              blocksize=FRAME, device=self.mic)

    def record_held(self, is_held, max_s: float = 90.0, min_s: float = 0.3):
        """Record while is_held() is true. Returns float32 audio or None."""
        chunks = []
        t0 = time.time()
        with self._stream() as stream:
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

    def listen_once(self, gate=lambda: False, abort=lambda: False,
                    max_s: float = 30.0, end_silence_ms: int = 750):
        """Hands-free: block until one utterance is heard, return its audio.
        gate() true = deaf for now (Chronos is talking). abort() true = give
        up and return None (mode switched, shutting down)."""
        import webrtcvad
        vad = webrtcvad.Vad(2)
        preroll = collections.deque(maxlen=10)
        voiced_window = collections.deque(maxlen=10)
        recording: list[np.ndarray] = []
        silent = 0
        end_frames = max(1, end_silence_ms // 30)
        started = 0.0
        with self._stream() as stream:
            while True:
                if abort():
                    return None
                data, _ = stream.read(FRAME)
                block = data[:, 0].copy()
                if gate():
                    preroll.clear(); voiced_window.clear(); recording = []; silent = 0
                    continue
                if self.bus:
                    self.bus.feed_mic(block)
                pcm16 = (np.clip(block, -1, 1) * 32767).astype(np.int16).tobytes()
                try:
                    voiced = vad.is_speech(pcm16, RATE)
                except Exception:
                    voiced = False
                if not recording:
                    preroll.append(block)
                    voiced_window.append(voiced)
                    if sum(voiced_window) >= 7:
                        recording = list(preroll)
                        started = time.time()
                        silent = 0
                    continue
                recording.append(block)
                silent = 0 if voiced else silent + 1
                if silent >= end_frames or time.time() - started > max_s:
                    return np.concatenate(recording)
