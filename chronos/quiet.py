"""Keep library chatter out of the terminal.

PyTorch, Kokoro and the Hugging Face hub print deprecation notes and design
warnings on every launch ("dropout option adds dropout...", "weight_norm is
deprecated", "unauthenticated requests to the HF Hub"). None are errors and
none are ours to fix, but in a conversation window they read like failures.

Once both models are on disk, the hub is also put in offline mode: no network
check on every launch (faster startup) and nothing to warn about. A model
that isn't cached yet (a new voice, a bigger Whisper) keeps online mode so it
can download.

Must run before torch, kokoro or faster_whisper are imported.
"""
from __future__ import annotations

import glob
import logging
import os
import warnings

_NOISY = ("torch", "kokoro", "transformers", "misaki", "spacy", "phonemizer",
          "huggingface_hub", "faster_whisper", "ctranslate2", "thinc")


def _hub_dir() -> str:
    if os.environ.get("HF_HUB_CACHE"):
        return os.environ["HF_HUB_CACHE"]
    home = os.environ.get("HF_HOME") or os.path.join(os.path.expanduser("~"), ".cache", "huggingface")
    return os.path.join(home, "hub")


def models_cached(cfg: dict) -> bool:
    hub = _hub_dir()
    voice = cfg.get("voice") or "bm_george"
    stt = cfg.get("stt_model") or "small.en"
    kokoro = os.path.join(hub, "models--hexgrad--Kokoro-82M", "snapshots", "*")
    needed = [os.path.join(kokoro, "config.json"),
              os.path.join(kokoro, "kokoro-v1_0.pth"),
              os.path.join(kokoro, "voices", f"{voice}.pt"),
              os.path.join(hub, f"models--Systran--faster-whisper-{stt}", "snapshots", "*", "model.bin")]
    return all(glob.glob(p) for p in needed)


def hush(cfg: dict | None = None) -> None:
    for mod in _NOISY:
        warnings.filterwarnings("ignore", module=mod)
    warnings.filterwarnings("ignore", category=FutureWarning)
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_VERBOSITY", "error")
    os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
    if cfg is not None and models_cached(cfg):
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
    for name in ("huggingface_hub", "transformers", "phonemizer", "faster_whisper"):
        logging.getLogger(name).setLevel(logging.ERROR)


def clean_token_env() -> bool:
    """`claude setup-token` prints a token long enough that terminals wrap
    it, and copying it often picks up a line break. Claude Code then rejects
    it, and because that variable overrides the normal sign-in, Chronos stops
    working entirely. A real token never contains whitespace, so remove any
    from this process's copy (the saved setting is left as it is).
    Returns True if something was removed."""
    raw = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")
    if raw is None:
        return False
    clean = "".join(raw.split()).strip("\"'")
    if clean == raw:
        return False
    if clean:
        os.environ["CLAUDE_CODE_OAUTH_TOKEN"] = clean
    else:
        del os.environ["CLAUDE_CODE_OAUTH_TOKEN"]
    return True
