"""Search by meaning: a small language model that turns a sentence into a list
of numbers, so that sentences about the same thing get similar numbers.
"What can't my sister eat" finds "Allergic to peanuts".

It runs on the processor, on this PC. Nothing is sent anywhere, and the
graphics card is left to the voice. The model (all-MiniLM-L6-v2, Apache 2.0,
an 80 MB download) is fetched once and checked against a fixed fingerprint;
the libraries that run it came with speech recognition. Without it, search
goes by words alone, as it always did.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
import threading
import time
import urllib.request
from pathlib import Path

from chronos.log import log

URL = "https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz"
ARCHIVE = "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3"
FILES = {"model.onnx": "4f148ba8ae9c2c7fbee4af2b132db8d06c6a6545b47fc83bbb98c3d22b8393e6",
         "tokenizer.json": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0"}
FOLDER = Path.home() / ".chronos" / "models" / "all-MiniLM-L6-v2"
SIZE = 384                      # numbers per sentence
TOKENS = 256                    # it reads about this many words; the rest of a long text is ignored
THREADS = 2                     # of the processor: talking comes first
IDLE_S = 10 * 60                # unused for this long, it's put away (about 150 MB)


class MeaningError(Exception):
    """In plain words: why it can't be used right now."""


def _sha(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Meaning:
    def __init__(self, folder: str | Path | None = None):
        self._folder = Path(folder) if folder else None
        self._lock = threading.Lock()
        self._run = None
        self._used = 0.0
        self._bad = ""                          # why this PC can't run it: not tried again until the next launch

    @property
    def folder(self) -> Path:
        return self._folder or FOLDER

    def here(self) -> bool:
        """Whether it's been downloaded, and nothing was wrong with it."""
        return not self._bad and all((self.folder / n).is_file() for n in FILES)

    def fetch(self, timeout: float = 60) -> None:
        """Download it, once. Takes a minute or so; call it from a thread."""
        from chronos.webpush import _tls
        if self._bad:
            raise MeaningError(self._bad)
        if self.here():
            return
        self.folder.parent.mkdir(parents=True, exist_ok=True)
        new = self.folder.with_name(self.folder.name + f".new{os.getpid()}")
        shutil.rmtree(new, ignore_errors=True)
        new.mkdir()
        try:
            archive, h = new / "download", hashlib.sha256()
            req = urllib.request.Request(URL, headers={"User-Agent": "Chronos"})
            with urllib.request.urlopen(req, timeout=timeout, context=_tls()) as r, open(archive, "wb") as f:
                while block := r.read(1 << 20):
                    f.write(block)
                    h.update(block)
                    if f.tell() > 200_000_000:
                        break
            if h.hexdigest() != ARCHIVE:
                raise MeaningError("what came down isn't the model I expected, so I threw it away")
            with tarfile.open(archive) as tar:           # only these two, by name: nothing else is unpacked
                for name in FILES:
                    with tar.extractfile(f"onnx/{name}") as src, open(new / name, "wb") as out:
                        shutil.copyfileobj(src, out)
            archive.unlink()
            shutil.rmtree(self.folder, ignore_errors=True)
            os.replace(new, self.folder)
        except (OSError, KeyError, tarfile.TarError) as e:
            raise MeaningError(f"the search model couldn't be downloaded ({type(getattr(e, 'reason', e)).__name__})") from e
        finally:
            shutil.rmtree(new, ignore_errors=True)

    def _load(self):
        if self._run is not None:
            return self._run
        for name, sha in FILES.items():
            if _sha(self.folder / name) != sha:
                (self.folder / name).unlink()    # so it's fetched again
                raise MeaningError("the search model was damaged; it needs downloading again")
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
            tok = Tokenizer.from_file(str(self.folder / "tokenizer.json"))
            tok.enable_truncation(TOKENS)
            tok.enable_padding(pad_id=0, pad_token="[PAD]")
            opts = ort.SessionOptions()
            opts.intra_op_num_threads, opts.inter_op_num_threads, opts.log_severity_level = THREADS, 1, 3
            net = ort.InferenceSession(str(self.folder / "model.onnx"), opts, providers=["CPUExecutionProvider"])
        except Exception as e:                   # a library this PC can't run, say
            self._bad = str(e)[:200] or type(e).__name__
            log(f"[memory] search by meaning can't start: {self._bad}")
            raise MeaningError(self._bad) from e
        self._run = (tok, net)
        return self._run

    def embed(self, texts: list[str]):
        """One row of numbers per text, each of length 1, so that multiplying
        two rows says how alike they are (1 the same, 0 nothing in common)."""
        import numpy as np
        with self._lock:
            tok, net = self._load()
            out = []
            for i in range(0, len(texts), 16):
                enc = tok.encode_batch([t or " " for t in texts[i:i + 16]])
                ids = np.array([e.ids for e in enc], dtype=np.int64)
                mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
                got = net.run(None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)})[0]
                mean = (got * mask[..., None]).sum(1) / np.maximum(mask.sum(1, keepdims=True), 1)
                out.append(mean / np.maximum(np.linalg.norm(mean, axis=1, keepdims=True), 1e-9))
            self._used = time.monotonic()
            return np.concatenate(out).astype(np.float32) if out else np.zeros((0, SIZE), dtype=np.float32)

    def rest(self) -> None:
        """Put it away if it hasn't been used for a while; the next search
        gets it out again in a fifth of a second."""
        with self._lock:
            if self._run is not None and time.monotonic() - self._used > IDLE_S:
                self._run = None


ENGINE = Meaning()


def on() -> bool:
    from chronos.config import load
    return bool(load().get("search_by_meaning", True))
