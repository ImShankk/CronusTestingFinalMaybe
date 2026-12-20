"""Conversation history: one JSON line per turn, a file per day, in
state/conversations/ (private, git-ignored). The full app's Conversation page
reads it; nothing here is sent anywhere."""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

from chronos.config import STATE_DIR

HIST_DIR = STATE_DIR / "conversations"


def record(you: str, said: str, tools: list[str] | None = None, *, interrupted: bool = False,
           source: str = "", directory: Path | None = None) -> None:
    d = directory or HIST_DIR
    try:
        d.mkdir(parents=True, exist_ok=True)
        entry = {"t": time.time(), "you": you, "chronos": said, "tools": tools or [],
                 "interrupted": interrupted, "source": source}
        with open(d / f"{datetime.now():%Y-%m-%d}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def recent(limit: int = 200, directory: Path | None = None) -> list[dict]:
    """The newest `limit` turns, oldest first."""
    d = directory or HIST_DIR
    out: list[dict] = []
    for f in sorted(d.glob("*.jsonl"), reverse=True) if d.exists() else []:
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        for line in reversed(lines):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
            if len(out) >= limit:
                return list(reversed(out))
    return list(reversed(out))
