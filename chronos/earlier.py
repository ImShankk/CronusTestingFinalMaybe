"""What a note said before it was changed.

Writing to memory never asks, so a careless edit, or one an email talked
Chronos into, could cost you what you'd written. Every time a note is changed,
by Chronos or in the app, what it said until then is kept in state/earlier/ for
a month. The Memory page shows it, and Save puts it back.

Forgetting reaches these too (forget.py): a copy that has what you wanted gone
is deleted with it.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

from chronos.config import STATE_DIR
from chronos.log import log
from chronos.reminders import _replace, _write_through

FOLDER = STATE_DIR / "earlier"
KEEP_S = 30 * 86400
EACH = 30                       # copies kept of one note
MOST_CHARS = 2_000_000
_lock = threading.Lock()


def _key(rel: str) -> str:
    return hashlib.sha256(rel.replace("\\", "/").lower().encode()).hexdigest()[:16]


def _files(rel: str) -> list[Path]:
    """This note's, newest first."""
    return sorted(FOLDER.glob(f"{_key(rel)}-*.json"), reverse=True) if FOLDER.is_dir() else []


def _open(p: Path) -> dict | None:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return {"note": str(d["note"]), "t": float(d["t"]), "by": str(d["by"]), "text": str(d["text"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def text_of(note: Path) -> str:
    """As it is, line endings and all. "" if there's no such note."""
    try:
        with open(note, encoding="utf-8", errors="replace", newline="") as f:
            return f.read()
    except OSError:
        return ""


def keep(vault: str | Path, note: Path, was: str, by: str) -> bool:
    """`note` has just been changed; this is what it said. Never raises: a
    copy that can't be made mustn't get in the way of the change."""
    try:
        if not was.strip() or len(was) > MOST_CHARS or text_of(note) == was:
            return False
        rel = Path(os.path.relpath(note, vault)).as_posix()
        with _lock:
            have = _files(rel)
            last = _open(have[0]) if have else None
            if last and last["text"] == was:
                return False
            t = time.time()
            FOLDER.mkdir(parents=True, exist_ok=True)
            p = FOLDER / f"{_key(rel)}-{time.time_ns() // 1000:017d}.json"
            tmp = p.with_suffix(".tmp")
            _write_through(tmp, json.dumps({"note": rel, "t": round(t, 3), "by": by, "text": was}, ensure_ascii=False))
            _replace(tmp, p)
            for old in have[EACH - 1:]:
                old.unlink(missing_ok=True)
        return True
    except (OSError, ValueError) as e:
        log(f"[memory] couldn't keep a copy of a note before it changed: {e!r}")
        return False


def of(rel: str) -> list[dict]:
    """[{"id", "t", "by"}], newest first: `t` is when it stopped saying that."""
    out = []
    for p in _files(rel):
        d = _open(p)
        if d and time.time() - d["t"] < KEEP_S:
            out.append({"id": p.stem, "t": d["t"], "by": d["by"]})
    return out


def read(rel: str, which: str) -> str | None:
    d = next((_open(p) for p in _files(rel) if p.stem == which), None)
    return d["text"] if d else None


def drop(notes: set[str], hits) -> int:
    """What's being forgotten goes from here as well: every copy of `notes`,
    and any other that hits(text)."""
    keys, n = {_key(rel) for rel in notes}, 0
    with _lock:
        for p in list(FOLDER.glob("*.*")) if FOLDER.is_dir() else []:
            d = _open(p)
            if d is None or p.name.split("-")[0] in keys or hits(f"{d['note']}\n{d['text']}"):
                p.unlink(missing_ok=True)
                n += 1
    return n


def tidy() -> None:
    with _lock:
        for p in list(FOLDER.glob("*.*")) if FOLDER.is_dir() else []:
            try:
                if time.time() - p.stat().st_mtime > KEEP_S:
                    p.unlink(missing_ok=True)
            except OSError as e:
                log(f"[memory] couldn't delete an old copy of a note: {e!r}")
