"""Shared by every engine runner. Each runner is started by voicelab/run.py
with its own engine's Python, as:  python <runner>.py <job.json>
job.json: {"out": dir, "lines": [...], "voices": [...], "ref_dir": dir}
It writes <out>/<engine>__<voice>__<n>.wav and prints one JSON result line."""
import json
import sys
import time
import wave
from pathlib import Path

import numpy as np


def load_job():
    return json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))


def write_wav(path, audio, rate):
    a = np.clip(np.asarray(audio, dtype=np.float32).reshape(-1), -1, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(rate))
        w.writeframes((a * 32767).astype(np.int16).tobytes())
    return a.size / rate


def gpu_peak_mb():
    try:
        import torch
        if torch.cuda.is_available():
            return round(torch.cuda.max_memory_allocated() / 2**20)
    except Exception:
        pass
    return 0


def run_voices(engine, job, load, prepare, generate):
    """load() -> model (timed once); prepare(model, voice) -> state;
    generate(model, state, text) -> iterator of float arrays (streaming
    engines yield several) plus model rate via attribute; returns results."""
    out = Path(job["out"])
    t = time.perf_counter()
    model = load()
    load_s = time.perf_counter() - t
    results = []
    for voice in job["voices"]:
        try:
            state = prepare(model, voice)
            list(generate(model, state, "Warming up."))      # first call compiles kernels
            firsts, rtfs, files = [], [], []
            for i, text in enumerate(job["lines"], 1):
                # Fed one sentence at a time, the way Chronos's voice feeds an
                # engine, so "first audio" means the same thing for every engine.
                t = time.perf_counter()
                first, chunks = None, []
                for sentence in split_sentences(text):
                    for chunk in generate(model, state, sentence):
                        if first is None:
                            first = time.perf_counter() - t
                        chunks.append(np.asarray(chunk, dtype=np.float32).reshape(-1))
                    chunks.append(np.zeros(int(model_rate(model) * 0.17), dtype=np.float32))
                total = time.perf_counter() - t
                name = f"{engine}__{voice.replace('/', '-').replace(',', '+')}__{i}.wav"
                dur = write_wav(out / name, np.concatenate(chunks), model_rate(model))
                firsts.append(first or total)
                rtfs.append(total / max(dur, 1e-6))
                files.append(name)
            results.append({"engine": engine, "voice": voice, "load_s": round(load_s, 1),
                            "first_audio_s": round(float(np.median(firsts)), 3),
                            "realtime_x": round(1 / float(np.median(rtfs)), 1),
                            "gpu_mb": gpu_peak_mb(), "files": files})
        except Exception as e:
            results.append({"engine": engine, "voice": voice, "error": f"{type(e).__name__}: {e}"[:300]})
    print("RESULT " + json.dumps(results), flush=True)


def split_sentences(text):
    import re
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]


def model_rate(model):
    for attr in ("sr", "sample_rate", "rate"):
        v = getattr(model, attr, None)
        if isinstance(v, (int, float)) and v > 0:
            return v
    return getattr(model, "_rate", 24000)
