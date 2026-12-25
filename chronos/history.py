"""Conversation history: one JSON line per turn, a file per day, in
state/conversations/ (private, git-ignored). The full app's Conversation page
reads it; nothing here is sent anywhere. Turns can be taken out again, and put
back (forget.py)."""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from chronos.config import STATE_DIR
from chronos.reminders import _replace, _write_through

HIST_DIR = STATE_DIR / "conversations"
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_lock = threading.Lock()            # a turn being written while another is taken out
_last = 0.0                         # when the last one was written: a turn is known by its time, so no two share one


def record(you: str, said: str, tools: list[str] | None = None, *, interrupted: bool = False,
           source: str = "", cards: list[dict] | None = None, began: float = 0.0, directory: Path | None = None) -> None:
    """`cards`: what was put on screen with it (Bus.cards_of), kept beside the
    words, so a card can still be read when it's long gone from the screen.
    `began`: when this turn started, so a page knows which of the words it's
    showing live belong to it."""
    global _last
    d = directory or HIST_DIR
    with _lock:
        t = time.time()
        _last = t = _last + .001 if t <= _last < t + 1 else t           # (Windows' clock moves every 16 ms)
    try:
        d.mkdir(parents=True, exist_ok=True)
        entry = {"t": t, **({"from": round(began, 3)} if began else {}), "you": you, "chronos": said, "tools": tools or [],
                 "interrupted": interrupted, "source": source, **({"cards": cards} if cards else {})}
        with _lock, open(d / f"{datetime.now():%Y-%m-%d}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def read_lines(path: Path) -> list[str]:
    """One entry a line, as it's on disk. Only a line feed ends an entry:
    splitlines() would also break one at the odd separators that turn up in
    text copied from web pages, and neither half could be read."""
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return [x for x in f.read().split("\n") if x.strip()]


def days(directory: Path | None = None) -> list[str]:
    """The days something was said, oldest first."""
    d = directory or HIST_DIR
    return sorted(f.stem for f in d.glob("*.jsonl") if _DAY.fullmatch(f.stem)) if d.exists() else []


def on(day: str, directory: Path | None = None) -> list[dict]:
    """Every turn of one day, oldest first."""
    if not _DAY.fullmatch(str(day)):
        return []
    out = []
    try:
        for line in read_lines((directory or HIST_DIR) / f"{day}.jsonl"):
            if _t(line) is not None:
                out.append(json.loads(line))
    except OSError:
        pass
    return out


def recent(limit: int = 200, directory: Path | None = None) -> list[dict]:
    """The newest `limit` turns, oldest first."""
    d = directory or HIST_DIR
    out: list[dict] = []
    for f in sorted(d.glob("*.jsonl"), reverse=True) if d.exists() else []:
        for line in reversed(read_lines(f)):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
            if len(out) >= limit:
                return list(reversed(out))
    return list(reversed(out))


def _t(line: str) -> float | None:
    try:
        return float(json.loads(line)["t"])
    except (ValueError, KeyError, TypeError):
        return None


def every(directory: Path | None = None):
    """(day, turn) for every turn there is, oldest first."""
    d = directory or HIST_DIR
    for f in sorted(d.glob("*.jsonl")) if d.exists() else []:
        if not _DAY.fullmatch(f.stem):
            continue
        for line in read_lines(f):
            if _t(line) is not None:
                yield f.stem, json.loads(line)


def lines(day: str, times: set[float], directory: Path | None = None) -> list[str]:
    """These turns, exactly as they're written."""
    try:
        return [x for x in read_lines((directory or HIST_DIR) / f"{day}.jsonl") if _t(x) in times]
    except OSError:
        return []


def _save(day: str, keep: list[str], directory: Path | None) -> None:
    p = (directory or HIST_DIR) / f"{day}.jsonl"
    if not keep:
        p.unlink(missing_ok=True)
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    _write_through(tmp, "\n".join(keep) + "\n")
    _replace(tmp, p)


def remove(day: str, times: set[float], directory: Path | None = None) -> None:
    with _lock:
        _save(day, [x for x in read_lines((directory or HIST_DIR) / f"{day}.jsonl") if _t(x) not in times], directory)


def restore(day: str, back: list[str], directory: Path | None = None) -> None:
    """Put turns back in their place in the day."""
    with _lock:
        try:
            have = read_lines((directory or HIST_DIR) / f"{day}.jsonl")
        except OSError:
            have = []
        _save(day, sorted(have + [x for x in back if x not in have], key=lambda x: _t(x) or 0), directory)
