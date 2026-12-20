"""Kokoro-82M (Apache 2.0): the current engine. Runs in Chronos's own venv.
Voices: British presets; "a,b" averages two voices into a blend."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import load_job, run_voices  # noqa: E402

job = load_job()
SPEED = float(job.get("speed", 1.15))


def load():
    from kokoro import KPipeline
    p = KPipeline(lang_code="b", repo_id="hexgrad/Kokoro-82M")
    p.sample_rate = 24000
    return p


def prepare(p, voice):
    return voice


def generate(p, voice, text):
    from chronos.mouth import trim_silence
    for r in p(text, voice=voice, speed=SPEED):
        a = r.audio.detach().float().cpu().numpy() if hasattr(r.audio, "detach") else r.audio
        yield trim_silence(a)


if __name__ == "__main__":
    run_voices("kokoro", job, load, prepare, generate)
