"""Kyutai Pocket TTS (100M, runs on the CPU): built-in voices, or the timbre
of a reference clip (Kokoro's synthetic British voices)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import load_job, run_voices  # noqa: E402

job = load_job()
REF = Path(job["ref_dir"])


def load():
    from pocket_tts import TTSModel
    return TTSModel.load_model()


def prepare(model, voice):
    ref = REF / f"{voice}.wav"
    return model.get_state_for_audio_prompt(str(ref) if ref.exists() else voice)


def generate(model, state, text):
    for chunk in model.generate_audio_stream(state, text):      # streams: honest first-audio time
        yield chunk.detach().float().cpu().numpy().reshape(-1)


if __name__ == "__main__":
    run_voices("pocket", job, load, prepare, generate)
