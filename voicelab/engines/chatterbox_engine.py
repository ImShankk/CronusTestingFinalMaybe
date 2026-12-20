"""Chatterbox Turbo (Resemble AI, MIT): expressive, clones the timbre of a
short reference clip. References are synthetic British voices rendered by
Kokoro (no real person's voice is cloned)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import load_job, run_voices  # noqa: E402

job = load_job()
REF = Path(job["ref_dir"])


def load():
    from chatterbox.tts_turbo import ChatterboxTurboTTS
    return ChatterboxTurboTTS.from_pretrained(device="cuda")


def prepare(model, voice):
    return str(REF / f"{voice}.wav")


def generate(model, ref, text):
    wav = model.generate(text, audio_prompt_path=ref)
    yield wav.detach().float().cpu().numpy().reshape(-1)


if __name__ == "__main__":
    run_voices("chatterbox", job, load, prepare, generate)
