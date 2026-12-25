"""What happened on a day, or in a week.

"What did I do yesterday?" isn't a search: there are no words to look for. This
puts together what's on record for those days: the daily notes, what was said,
what was written to other notes, and what Chronos did (tasks, routines, what
you said yes to). It only reads; nothing is kept of it.

There's a limit to how much is handed over (MOST characters), shared out so
that a long day of talk can't push out the rest. What's left out is counted,
with the file it's in.
"""
from __future__ import annotations

import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from chronos import activity, history, memory, review
from chronos.log import log

NOTES, TALK, REST = 3500, 4000, 1500          # characters: daily notes, what was said, each of the others
SPAN = 92                                      # days at most
_BROUGHT = ("routine", "task", "heads-up", "reminder", "follow-up", "timer", "day")     # Chronos spoke first
_DONE = {"done": "finished", "partly": "partly finished", "failed": "not finished", "cancelled": "cancelled",
         "interrupted": "cut off"}


def span(first: str, last: str, today: date) -> tuple[date, date]:
    """The days meant. Only the first given: that one day. ValueError says
    what's wrong, in words for Claude."""
    try:
        a = date.fromisoformat(str(first or last).strip())
        b = date.fromisoformat(str(last or first).strip())
    except ValueError:
        raise ValueError("Give days like 2026-12-21.") from None
    a, b = min(a, b), max(a, b)
    if a > today:
        raise ValueError("That's still to come. For what's ahead, look at the reminders and calendars.")
    b = min(b, today)
    if (b - a).days >= SPAN:
        raise ValueError(f"That's more than {SPAN} days at once. Search for words instead, or take a shorter stretch.")
    return a, b


def _name(d: date) -> str:
    return f"{d:%A} {d.day} {d:%B %Y}"


def _time(t) -> str:
    try:
        return datetime.fromtimestamp(float(t)).strftime("%I:%M %p").lstrip("0")
    except (TypeError, ValueError, OSError, OverflowError):
        return ""


def _cut(text, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + "\u2026"


def _within(t, a: date, b: date) -> bool:
    try:
        return a <= date.fromtimestamp(float(t)) <= b
    except (TypeError, ValueError, OSError, OverflowError):
        return False


def _daily(notes: list[tuple[str, Path, str]], a: date, b: date) -> list[str]:
    """Notes named after one of these days."""
    mine = []
    for rel, path, text in notes:
        m = memory._DATE_NAME.search(path.stem)
        if m and a.isoformat() <= m.group(1) <= b.isoformat():
            body = memory.parse_frontmatter(text)[1].strip()
            if body:
                mine.append((m.group(1), rel, path, body))
    out = []
    for _, rel, path, body in sorted(mine):
        room = NOTES // len(mine)
        out.append(f"[{Path(rel).stem}]\n" + (body if len(body) <= room else
                                              body[:room].rsplit("\n", 1)[0] + f"\n\u2026 the rest is in {path}"))
    return out


def _said(day: str) -> tuple[list[str], int]:
    """(lines, how many of them were turns of talk), for one day."""
    lines, talk = [], 0
    for t in history.on(day):
        at, you, me = _time(t.get("t")), str(t.get("you") or "").strip(), str(t.get("chronos") or "").strip()
        if t.get("source") == "checkpoint" or not (you or me):
            continue
        shown = "".join(f"; on screen: {_cut(str(c.get('title') or ''), 60)}" for c in t.get("cards") or [] if isinstance(c, dict))
        if t.get("source") in _BROUGHT and you.startswith("("):
            lines.append((at, f"you brought up {you}: {_cut(me, 160)}{shown}", 60))
        else:
            talk += 1
            lines.append((at, f"they said \u201c{_cut(you, 220)}\u201d" + (f"; you: {_cut(me, 140)}" if me else "") + shown, len(you)))
    return lines, talk


def _talk(a: date, b: date) -> list[str]:
    days = [d for d in history.days() if a.isoformat() <= d <= b.isoformat()]
    out = []
    for d in days:
        lines, talk = _said(d)
        if not lines:
            continue
        room, keep = max(TALK // len(days), 160), set(range(len(lines)))
        size = sum(len(x[1]) + len(x[0]) + 4 for x in lines)
        for i in sorted(keep, key=lambda i: lines[i][2]):         # "yes" and "stop" say the least: they go first
            if size <= room or len(keep) == 1:
                break
            keep.discard(i)
            size -= len(lines[i][1]) + len(lines[i][0]) + 4
        left = len(lines) - len(keep)
        out.append(f"{_name(date.fromisoformat(d))}, {talk} turn{'s' * (talk != 1)}:")
        out += [f"- {lines[i][0]} {lines[i][1]}" for i in sorted(keep)]
        if left:
            out.append(f"  ({left} more, mostly shorter: {history.HIST_DIR / (d + '.jsonl')})")
    return out


def _few(lines: list[str], more: str = "more") -> list[str]:
    out, size = [], 0
    for i, x in enumerate(lines):
        size += len(x) + 1
        if size > REST:
            return out + [f"\u2026and {len(lines) - i} {more}."]
        out.append(x)
    return out


def _written(notes: list[tuple[str, Path, str]], a: date, b: date) -> list[str]:
    """New lines in other notes, then the notes that were changed some other way."""
    how, lines, names = review.LOG.by_line(), [], []
    for rel, path, text in notes:
        if memory._DATE_NAME.search(path.stem):
            continue
        new = [p for p in memory.pieces(text)
               if (e := how.get((rel, review.fingerprint(p.text)))) and _within(e["t"], a, b)]
        lines += [f"- {path.stem}: {_cut(memory._BULLET.sub('', p.text), 200)}" for p in new]
        try:
            if not new and _within(os.stat(path).st_mtime, a, b):
                names.append(path.stem)
        except OSError:
            continue
    return _few(lines) + ([f"- Also changed: {_cut(', '.join(names), 400)}"] if names else [])


def _done(a: date, b: date) -> list[str]:
    """What Chronos did beside talking."""
    out: dict[str, None] = {}
    d = a
    while d <= b:
        for e in activity.on(d.isoformat()):
            kind, event, what = e.get("kind"), e.get("event"), ""
            if kind == "task" and event in _DONE:
                what = f"Task {_DONE[event]}: {_cut(e.get('name'), 80)}"
            elif kind == "routine" and event in ("ran", "failed"):
                what = f"Routine {'ran' if event == 'ran' and e.get('ok', True) else 'failed'}: {_cut(e.get('name'), 80)}"
            elif kind == "permission" and e.get("decision") in ("approved", "allowed") and e.get("tier") != "low":
                what = _cut(e.get("what"), 100)
                what = f"Did: {what}" if what else ""
            if what:
                out.setdefault(what + ("" if a == b else f" ({date.fromisoformat(d.isoformat()):%a} {d.day})"))
        d += timedelta(days=1)
    return _few([f"- {x}" for x in out])


def told(vault: str | Path, a: date, b: date) -> str:
    """All of it, for Claude to answer from."""
    from chronos.forget import _notes
    started, notes = time.monotonic(), list(_notes(Path(vault)))
    parts = []
    for title, lines in (("DAILY NOTES", _daily(notes, a, b)), ("WHAT WAS SAID", _talk(a, b)),
                         ("WRITTEN TO OTHER NOTES", _written(notes, a, b)), ("WHAT YOU DID", _done(a, b))):
        if lines:
            parts.append(title + "\n" + "\n".join(lines))
    when = _name(a) if a == b else f"{_name(a)} to {_name(b)}"
    if time.monotonic() - started > 2:
        log(f"[memory] looking back over {(b - a).days + 1} days took {time.monotonic() - started:.1f}s")
    if not parts:
        return f"{when}: nothing on record. No conversation, no daily note, nothing written or done."
    return (f"{when}, from what's on record (it only knows what they told you or had you do):\n\n" + "\n\n".join(parts) +
            "\n\nAnswer what they asked in a sentence or two, what mattered first; more on a card if they want it.")
