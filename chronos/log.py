"""One logger: everything to state/chronos.log, the conversation to the
terminal. Never raises."""
from __future__ import annotations

import re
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


_LINE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (\[[^\]]*\])?(.*)", re.S)


def rewrite(match, gone: str) -> int:
    """Take the words out of every line that match(when, words) picks, here
    and in what a windowless Chronos prints (chronos.out). The time and the
    line's label stay. Changed in place: other programs have these open."""
    n, seen = 0, set()
    with _lock:
        for name in ("chronos.log", "chronos.log.1", "chronos.out"):
            try:
                with open(STATE_DIR / name, "r+", encoding="utf-8", errors="replace", newline="") as f:
                    out, stamp, blanked = [], "", False
                    for line in f.read().splitlines():
                        m = _LINE.fullmatch(line)
                        if m:
                            stamp, words = m.group(1), (m.group(2) or "") + m.group(3)
                            blanked = gone not in words and match(stamp, words)
                            if blanked:
                                seen.add(words.strip())
                                line = f"{stamp} {m.group(2) or ''} {gone}"
                                n += 1
                            out.append(line)
                        elif blanked and name != "chronos.out":
                            seen.add(line.strip())      # the rest of the same entry
                        elif line.strip() and (line.strip() in seen or gone not in line and match(stamp, line)):
                            out.append(gone)
                            n += 1
                        else:
                            out.append(line)
                    f.seek(0)
                    f.write("".join(x + "\n" for x in out))
                    f.truncate()
            except FileNotFoundError:
                continue
            except OSError as e:
                print(f"[log] couldn't rewrite {name}: {e!r}", file=sys.stderr)
    return n


def say(msg: str) -> None:
    """Conversation lines and important status: terminal and log."""
    log(msg, echo=True)


def err(msg: str) -> None:
    log(msg)
    try:
        print(msg, file=sys.stderr, flush=True)
    except OSError:
        pass
