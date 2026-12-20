"""One logger: everything to state/chronos.log, the conversation to the
terminal. Never raises."""
from __future__ import annotations

import sys
import threading
import time

from chronos.config import STATE_DIR

_lock = threading.Lock()
_file = None
QUIET = False   # the MCP server sets this: its stdout is the protocol channel


def _open():
    global _file
    if _file is None:
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            path = STATE_DIR / "chronos.log"
            try:      # keep the log readable: one previous file, 2 MB each
                if path.stat().st_size > 2_000_000:
                    path.replace(STATE_DIR / "chronos.log.1")
            except OSError:
                pass
            _file = open(STATE_DIR / "chronos.log", "a", encoding="utf-8", buffering=1)
        except OSError:
            _file = False
    return _file


def log(msg: str, echo: bool = False) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    with _lock:
        f = _open()
        if f:
            try:
                f.write(line + "\n")
            except OSError:
                pass
        if echo and not QUIET:
            try:
                print(msg, flush=True)
            except (OSError, UnicodeEncodeError):
                print(msg.encode("ascii", "replace").decode(), flush=True)


def say(msg: str) -> None:
    """Conversation lines and important status: terminal and log."""
    log(msg, echo=True)


def err(msg: str) -> None:
    log(msg)
    try:
        print(msg, file=sys.stderr, flush=True)
    except OSError:
        pass
