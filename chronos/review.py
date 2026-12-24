"""What Chronos has learned lately, from where, and what deserves a second look.

Notes are plain text, so anything in them reads as equally true: what you said,
what Chronos worked out for itself, and what it copied from an email. This
keeps the difference. Whenever Chronos writes to the vault, it's noted which
lines are new, what it was doing at the time, and whether it had just been
reading something from outside. The lines themselves aren't copied: only
fingerprints of them (state/learned.jsonl), so what's shown is what the note
says now, and a line you've deleted isn't kept alive here.

look() gathers three lists:
  unsure   lines marked "(unconfirmed)"
  over     facts whose "(until ...)" day has passed
  learned  new lines from the last while, newest first
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from datetime import date
from pathlib import Path

from chronos import earlier, history, howtos, memory, risk
from chronos.config import STATE_DIR
from chronos.log import log
from chronos.reminders import _replace, _write_through

KEEP_S = 90 * 86400
DAYS = 7
UNSURE = re.compile(r"\s*\((?:unconfirmed|not confirmed|inferred|unsure)(?:[,:;][^)]*)?\)", re.I)
_WRITERS = ("Write", "Edit", "MultiEdit")


def fingerprint(text: str) -> str:
    """The same for the same words, whatever the punctuation, marks or
    spacing, so confirming a line doesn't make it look new."""
    text = memory.UNTIL.sub(" ", UNSURE.sub(" ", text))
    return hashlib.sha256(" ".join(memory._WORD.findall(text.lower())).encode()).hexdigest()[:20]


def _prints(path: Path) -> set[str]:
    try:
        return {fingerprint(p.text) for p in memory.pieces(path.read_text(encoding="utf-8", errors="replace"))}
    except OSError:
        return set()


def target(tool: str, ti: dict | None, vault: str | Path) -> Path | None:
    """The note this call is about to write, if it is one."""
    if tool == "mcp__chronos__save_how_to":
        return howtos.path_for(vault, (ti or {}).get("name")) if howtos.title((ti or {}).get("name")) else None
    raw = str((ti or {}).get("file_path") or "")
    if tool not in _WRITERS or not raw.lower().endswith(".md"):
        return None
    p = Path(os.path.expanduser(raw))
    return p if risk.inside(p, vault) else None


class Learned:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def _read(self) -> list[dict]:
        out = []
        try:
            for line in history.read_lines(self.path):
                try:
                    e = json.loads(line)
                    float(e["t"]), str(e["note"]), list(e["new"])
                    out.append(e)
                except (ValueError, KeyError, TypeError):
                    continue
        except OSError:
            pass
        return out

    def wrote(self, vault: str | Path, note: Path, had: set[str], *, by: str = "", outside: str = "") -> int:
        """After a note was written: what's new in it? Returns how many lines."""
        new = sorted(_prints(note) - had)
        if not new:
            return 0
        rel = Path(os.path.relpath(note, vault)).as_posix()
        entry = {"t": round(time.time(), 3), "note": rel, "by": by, "outside": outside, "new": new}
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return len(new)

    def between(self, since: float, until: float) -> set[str]:
        return {x for e in self._read() if since <= e["t"] <= until for x in e["new"]}

    def _save(self, entries: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        _write_through(tmp, "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries))
        _replace(tmp, self.path)

    def tidy(self) -> None:
        with self._lock:
            have = self._read()
            keep = [e for e in have if time.time() - e["t"] < KEEP_S]
            if len(keep) != len(have):
                self._save(keep)

    def _split(self, notes: set[str], prints: set[str]) -> tuple[list[dict], list[dict]]:
        about, rest = [], []
        for e in self._read():
            mine = set(e["new"]) if e["note"] in notes else set(e["new"]) & prints
            if mine:
                about.append(dict(e, new=sorted(mine)))
            if len(mine) < len(e["new"]):
                rest.append(dict(e, new=[x for x in e["new"] if x not in mine]))
        return about, rest

    def about(self, notes: set[str], prints: set[str]) -> list[dict]:
        """What's recorded about these notes and these lines."""
        with self._lock:
            return self._split(notes, prints)[0]

    def forget(self, notes: set[str], prints: set[str]) -> None:
        """All of that goes: even a note's name can say something."""
        with self._lock:
            about, rest = self._split(notes, prints)
            if about:
                self._save(rest)

    def restore(self, entries: list[dict]) -> None:
        if entries:
            with self._lock:
                self._save(sorted(self._read() + entries, key=lambda e: e["t"]))

    def by_line(self, since: float = 0) -> dict[tuple[str, str], dict]:
        """(note, fingerprint) -> when and how that line was first written."""
        out: dict = {}
        for e in self._read():
            if e["t"] >= since:
                for x in e["new"]:
                    out.setdefault((e["note"], x), e)
        return out


LOG = Learned(STATE_DIR / "learned.jsonl")

_FROM = {"WebSearch": "a web search", "WebFetch": "a web page", "Bash": "a command", "PowerShell": "a command",
         "Read": "a file", "Grep": "your files"}
_SERVICES = (("gmail", "your email"), ("mail", "your email"), ("calendar", "your calendar"), ("drive", "your Drive"),
             ("chrome", "a web page"), ("screen", "the screen"), ("window", "a window"), ("folder", "a folder"))


def source(tool: str) -> str:
    """What it had been reading, in words."""
    if not tool:
        return ""
    low = tool.lower()
    return _FROM.get(tool) or next((w for k, w in _SERVICES if k in low), "something from outside")


def _entry(rel: str, p: memory.Piece, e: dict | None) -> dict:
    return {"note": rel, "head": p.head, "text": p.text, "at": p.start, "until": p.until,
            "t": e["t"] if e else 0, "by": e.get("by", "") if e else "", "outside": source(e.get("outside", "")) if e else ""}


def _after(i: dict) -> str:
    """What it had read by then. A summary covers a whole conversation, so
    which of its lines came from what was read can't be told."""
    if not i["outside"]:
        return ""
    return f"the conversation also read {i['outside']}" if i["by"] == "checkpoint" else f"just after reading {i['outside']}"


def look(vault: str | Path, days: float = DAYS, limit: int = 60) -> dict:
    from chronos.forget import _notes
    today, since = date.today().isoformat(), time.time() - days * 86400
    how, out = LOG.by_line(), {"unsure": [], "over": [], "learned": []}
    for rel, _, text in _notes(Path(vault)):
        for p in memory.pieces(text):
            e = how.get((rel, fingerprint(p.text)))
            item = _entry(rel, p, e)
            if UNSURE.search(p.text):
                out["unsure"].append(item)
            if p.over(today):
                out["over"].append(item)
            if e and e["t"] >= since and not UNSURE.search(p.text) and not p.over(today):     # listed once
                out["learned"].append(item)
    out["learned"].sort(key=lambda i: (-i["t"], i["note"], i["at"]))
    out["unsure"].sort(key=lambda i: -i["t"])
    out["over"].sort(key=lambda i: i["until"], reverse=True)
    out["more"] = {k: max(0, len(out[k]) - limit) for k in ("unsure", "over", "learned")}
    for k in ("unsure", "over", "learned"):
        out[k] = out[k][:limit]
    return out


def confirm(vault: str | Path, rel: str, text: str, what: str) -> bool:
    """You said it's right ("unsure"), or still true ("over"): the mark goes,
    the line stays. False if the note has changed meanwhile."""
    p = Path(vault) / rel
    with open(p, encoding="utf-8", newline="") as f:
        raw = f.read()
    end = "\r\n" if "\r\n" in raw else "\n"
    old = text.replace("\n", end)
    if raw.count(old) < 1:
        return False
    new = (UNSURE if what == "unsure" else memory.UNTIL).sub("", old)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(raw.replace(old, new, 1), encoding="utf-8", newline="")
    _replace(tmp, p)
    return True


def _when(t: float) -> str:
    return time.strftime("%a %d %b", time.localtime(t)).replace(" 0", " ") if t else ""


def told(vault: str | Path, days: float = DAYS) -> str:
    """The same three lists, for Claude to talk about."""
    got = look(vault, days, limit=25)
    lines = []
    for key, title in (("unsure", "Marked as unconfirmed:"), ("over", "Out of date by their own end date:"),
                       ("learned", f"Written to notes in the last {days:g} days, newest first:")):
        if not got[key]:
            continue
        lines.append(title)
        for i in got[key]:
            how = ", ".join(x for x in (_when(i["t"]), i["by"], _after(i)) if x)
            said, name = " ".join(memory._BULLET.sub("", i["text"]).split()), Path(i["note"]).stem
            under = f" \u203a {i['head']}" if i["head"] and i["head"] != name else ""
            lines.append(f"- {name}{under}: {said[:240]}" + (f"  [{how}]" if how else ""))
        if got["more"][key]:
            lines.append(f"...and {got['more'][key]} more.")
    return "\n".join(lines) or "Nothing's unconfirmed or out of date, and nothing new was written lately."


class Watch:
    """Notices what a session writes to the vault. One per session; the hooks
    in brain.py call before() and after() around every tool."""

    def __init__(self, vault: str | Path):
        self.vault = vault
        self._had: dict[str, tuple[Path, set[str], str]] = {}

    def before(self, call: str, tool: str, ti: dict | None) -> None:
        p = target(tool, ti, self.vault)
        if p is not None:
            if len(self._had) > 50:                      # calls that never finished
                self._had.clear()
            self._had[call] = (p, _prints(p), earlier.text_of(p))

    def after(self, call: str, *, by: str, outside: str) -> None:
        got = self._had.pop(call, None)
        if got is not None:
            earlier.keep(self.vault, got[0], got[2], by)
            try:
                LOG.wrote(self.vault, got[0], got[1], by=by, outside=outside)
            except OSError as e:
                log(f"[memory] couldn't note what was learned: {e!r}")
