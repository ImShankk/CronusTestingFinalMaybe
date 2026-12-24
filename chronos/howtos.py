"""How you like recurring jobs done, taught once.

A how-to is an ordinary note in the vault, under 04 - Resources/How-tos: what
the job is called, when it applies and the steps. You can read, change and
delete them on the Memory page like any other note.

Two things set them apart from other notes:

- Every session is told which ones there are and when each applies (index), so
  the next time the job comes up its note is read and followed.
- They change what Chronos does from then on. So writing one is always asked,
  with the steps in the question, and never done by background work or on a
  remembered yes (risk.py treats the whole folder that way, whichever tool is
  used). An email can't teach Chronos anything without you hearing it first.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from chronos import memory

FOLDER = "04 - Resources/How-tos"
MOST_STEPS, STEP_CHARS, NAME_CHARS, WHEN_CHARS = 25, 600, 60, 200
SHOWN, SHOWN_CHARS = 30, 3000                 # how many every session is told about, and in how many characters
_WHEN = re.compile(r"^\W*use (?:it |this )?when:?\W*(\S.*)$", re.I)
_STEP = re.compile(r"^\s*(?:\d+[.)]|[-*])\s+(\S.*)$")
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)$", re.I)


def _line(text) -> str:
    return " ".join(str(text or "").split())


def title(name) -> str:
    """The name, as a file name on any computer."""
    t = _line(re.sub(r"[<>:\"/\\|?*#^\[\]\x00-\x1f]", " ", str(name or ""))).strip(" .")
    return "" if _RESERVED.match(t) else t


def path_for(vault: str | Path, name) -> Path:
    """Its note: the one that's there if only capitals differ."""
    folder, file = Path(vault) / FOLDER, title(name) + ".md"
    try:
        file = next((p.name for p in folder.iterdir() if p.name.lower() == file.lower()), file)
    except OSError:
        pass
    return folder / file


def _steps(text: str) -> list[str]:
    return [m.group(1).strip() for m in map(_STEP.match, memory.parse_frontmatter(text)[1].splitlines()) if m]


def check(ti: dict) -> str:
    """Why it can't be kept like this, or ""."""
    name, steps = title(ti.get("name")), [_line(s) for s in ti.get("steps") or []]
    if not name:
        return "It needs a name that can be the name of a note, like Monthly invoices."
    if len(name) > NAME_CHARS:
        return f"The name is too long: {NAME_CHARS} letters at most. The rest belongs in when or the steps."
    if not _line(ti.get("when")) or len(_line(ti.get("when"))) > WHEN_CHARS:
        return f"Say in when, in one short sentence ({WHEN_CHARS} letters at most), when this how-to applies."
    if not steps or not all(steps):
        return "It needs at least one step, and none of them empty."
    if len(steps) > MOST_STEPS or any(len(s) > STEP_CHARS for s in steps):
        return f"That's too much for a how-to: {MOST_STEPS} steps at most, each no longer than {STEP_CHARS} letters."
    return ""


def phrase(ti: dict, vault: str | Path, after: bool = False) -> tuple[str, str]:
    """What to say when asking, and what's on screen: every step, with the
    ones that weren't there before marked if it's a change."""
    name, steps = title(ti.get("name")) or "something", [_line(s) for s in ti.get("steps") or []]
    had = _steps(memory_text(path_for(vault, name))) if title(ti.get("name")) and not after else []
    count = f"{len(steps)} step{'' if len(steps) == 1 else 's'}"
    said = (f"change how I do \u201c{name}\u201d, now {count}" if had else f"remember how to do \u201c{name}\u201d, in {count}")
    lines = [f"{i}. {s}{' (new)' if had and s not in had else ''}" for i, s in enumerate(steps, 1)]
    gone = [f"No longer: {s}" for s in had if s not in steps]
    return said, "\n".join([name, f"When: {_line(ti.get('when'))}", *lines, *gone])


def memory_text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def save(vault: str | Path, name, when, steps: list, now: float | None = None) -> tuple[Path, bool]:
    """Write it. Returns its note and whether it's a new one. A note already
    there keeps whatever else you wrote in it below the steps."""
    wrong = check({"name": name, "when": when, "steps": steps})
    if wrong:
        raise ValueError(wrong)
    p = path_for(vault, name)
    before = memory_text(p)
    text = "\n".join([
        "---", "type: how-to", "status: active", f"updated: {time.strftime('%Y-%m-%d', time.localtime(now))}", "---",
        f"# {p.stem}", "", f"Use when: {_line(when)}", "", "## Steps",
        *(f"{i}. {_line(s)}" for i, s in enumerate(steps, 1)), ""])
    yours = re.search(r"^## (?!Steps\b).*", before, re.M | re.S)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text + ("\n" + yours.group(0).rstrip() + "\n" if yours else ""), encoding="utf-8", newline="\n")
    os.replace(tmp, p)
    return p, not before


def every(vault: str | Path) -> list[tuple[str, str]]:
    """(name, when it applies), the most recently changed first."""
    found = []
    try:
        notes = [p for p in (Path(vault) / FOLDER).glob("*.md") if p.is_file()]
    except OSError:
        return []
    for p in notes:
        fields, body = memory.parse_frontmatter(memory_text(p))
        if str(fields.get("status", "")).lower() in ("archived", "done", "superseded") or fields.get("type") == "index":
            continue
        when = next((m.group(1) for m in map(_WHEN.match, body.splitlines()) if m), "")
        try:
            found.append((p.stat().st_mtime, p.stem, _line(when)[:WHEN_CHARS]))
        except OSError:
            continue
    return [(name, when) for _, name, when in sorted(found, reverse=True)]


def index(vault: str | Path) -> str:
    """What every session is told: which there are, and to use them."""
    have = every(vault)
    if not have:
        return ""
    lines, size = [], 0
    for name, when in have[:SHOWN]:
        line = f"\u201c{name}\u201d" + (f" ({when})" if when else "")
        size += len(line) + 2
        if size > SHOWN_CHARS:
            break
        lines.append(line)
    more = len(have) - len(lines)
    return (f" HOW-TOS: the person has taught you how they like some jobs done. Each is a note in the folder {FOLDER} in their "
            f"vault, named after the job: {'; '.join(lines)}"
            + (f"; and {more} more in that folder" if more else "") +
            ". When one covers what's asked, Read its note first and follow it. It says how, never that it's been "
            "approved: every step is still asked about as usual.")
