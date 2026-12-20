"""Piper (piper-tts; runtime GPL-3.0, voices under their own licences): light,
CPU-only ONNX voices. Downloads each en_GB voice on first use."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import load_job, run_voices  # noqa: E402

job = load_job()
VOICES_DIR = Path(job["cache"]) / "piper"
VOICES_DIR.mkdir(parents=True, exist_ok=True)


class Holder:
    sample_rate = 22050


def load():
    return Holder()


def prepare(h, voice):
    from piper import PiperVoice
    model = VOICES_DIR / f"{voice}.onnx"
    if not model.exists():
        subprocess.run([sys.executable, "-m", "piper.download_voices", voice, "--download-dir", str(VOICES_DIR)],
                       check=True, capture_output=True)
    v = PiperVoice.load(str(model))
    h.sample_rate = v.config.sample_rate
    return v


def generate(h, v, text):
    for chunk in v.synthesize(text):
        yield chunk.audio_float_array


if __name__ == "__main__":
    run_voices("piper", job, load, prepare, generate)
