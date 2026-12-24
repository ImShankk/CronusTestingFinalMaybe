"""The action log: what Chronos was allowed to do, what it did, and who said so.

One JSON line per event, a file per day, in state/activity/ (private,
git-ignored). Two kinds of event:

  permission  every gated call: its risk tier, the reason, and the decision
              (allowed by rule, allowed by mode, approved, denied, timed out)
  tool        every tool that actually ran, read-only ones included, with a
              short summary of what it touched and whether it worked

Secrets are masked before anything is written: keys, tokens, passwords and
bearer headers never reach the log, the app, or the vault.
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from chronos.config import STATE_DIR
from chronos.history import read_lines
from chronos.reminders import _replace, _write_through

ACT_DIR = STATE_DIR / "activity"
_lock = threading.Lock()

_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"\bya29\.[0-9A-Za-z_-]{20,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)"),
]
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/-]{12,}=*")
_ASSIGNED = re.compile(r"(?i)\b([A-Za-z_]*(?:password|passwd|pwd|secret|token|api_?key|apikey|access_?key|"
                       r"private_?key|client_?secret|credential)[A-Za-z_]*)([\"']?\s*[:=]\s*)([\"']?)([^\s\"';&,]{4,})")
_FLAG = re.compile(r"(?i)(--?(?:password|passwd|token|api-?key|secret|auth)[= ])([\"']?)([^\s\"']{4,})")
MASK = "[hidden]"


def redact(text) -> str:
    s = str(text or "")
    for p in _SECRET_PATTERNS:
        s = p.sub(MASK, s)
    s = _BEARER.sub(lambda m: f"{m.group(1)} {MASK}", s)
    s = _ASSIGNED.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{MASK}", s)
    s = _FLAG.sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", s)
    return s


def _clean(v, limit: int = 600):
    if isinstance(v, str):
        v = redact(v)
        return v if len(v) <= limit else v[:limit] + "\u2026"
    if isinstance(v, (bool, int, float)) or v is None:
        return v
    return _clean(str(v), limit)


def record(kind: str, directory: Path | None = None, **fields) -> dict:
    entry = {"t": round(time.time(), 3), "kind": kind}
    entry.update({k: _clean(v) for k, v in fields.items()})
    d = directory or ACT_DIR
    try:
        with _lock:
            d.mkdir(parents=True, exist_ok=True)
            with open(d / f"{datetime.now():%Y-%m-%d}.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return entry


def on(day: str, directory: Path | None = None) -> list[dict]:
    """Everything of one day, oldest first."""
    out = []
    try:
        for line in read_lines((directory or ACT_DIR) / f"{day}.jsonl"):
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict):
                out.append(e)
    except OSError:
        pass
    return out


def recent(limit: int = 300, directory: Path | None = None) -> list[dict]:
    """The newest `limit` events, oldest first."""
    d = directory or ACT_DIR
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


# what an entry keeps when the rest of it has been forgotten
_KEPT = {"t", "kind", "tool", "tier", "decision", "by", "mode", "event", "ok", "ms", "helper", "turns", "n", "id"}


def blank(match, gone: str, directory: Path | None = None) -> int:
    """Take the words out of every entry that `match`es: that something
    happened stays on record, what it was about doesn't."""
    d, n = directory or ACT_DIR, 0
    for p in sorted(d.glob("*.jsonl")) if d.exists() else []:
        with _lock:
            out, changed = [], False
            for line in read_lines(p):
                try:
                    e = json.loads(line)
                    hit = isinstance(e, dict) and match(e)
                except ValueError:
                    out.append(line)
                    continue
                words = [k for k, v in e.items() if isinstance(v, str) and v and v != gone and k not in _KEPT] if hit else []
                if words:
                    line = json.dumps({**e, **{k: gone for k in words}}, ensure_ascii=False)
                    changed, n = True, n + 1
                out.append(line)
            if changed:
                tmp = p.with_suffix(".tmp")
                _write_through(tmp, "\n".join(out) + "\n")
                _replace(tmp, p)
    return n


def summarize(tool: str, ti: dict | None) -> str:
    """One line saying what a tool call touched, for the log."""
    ti = ti or {}
    if tool.endswith(("__find_to_forget", "__forget")):
        return ""                        # what you want forgotten isn't written down once more
    if tool in ("Bash", "PowerShell"):
        return str(ti.get("command", ""))
    for key in ("file_path", "notebook_path", "url", "query", "pattern", "path", "description"):
        if ti.get(key):
            extra = f" in {ti['path']}" if key == "pattern" and ti.get("path") else ""
            return f"{ti[key]}{extra}"
    if tool.startswith("mcp__"):
        try:
            return json.dumps(ti, ensure_ascii=False)[:300]
        except (TypeError, ValueError):
            return str(ti)[:300]
    return ""
