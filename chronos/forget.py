"""Forgetting: find everything about something, show it, take it out everywhere.

find() lists every place something turns up (notes, conversations, finished
tasks) and changes nothing. forget() then takes out exactly what was chosen
from that list. A note or a conversation is never the only place words end up,
so what was chosen also goes from:
  - the search index, including the parts of its file SQLite no longer uses
  - what notes said before they were changed (earlier.py)
  - the logs: what happened stays on record, the words don't
  - Claude Code's own copies of Chronos's conversations (never yours: its
    files say which program each one belongs to)
and the running conversation, which still has it in mind, starts fresh
(app.after_forgetting).

A slip shouldn't cost you your notes, so what was taken out is kept aside in
state/forgotten/ for a week, where Chronos can't look, and can be put back.
Then it's gone. What this can't reach: copies other programs keep (Obsidian's
file recovery, OneDrive, a backup) and what Anthropic keeps for a while under
your account's terms.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from chronos import activity, clock, earlier, history, memory, review
from chronos.config import ROOT, STATE_DIR
from chronos.log import log, rewrite as rewrite_log
from chronos.reminders import _replace

FOLDER = STATE_DIR / "forgotten"
KEEP_S = 7 * 86400
KEEP_FIND_S = 3600
LEAST_DAYS = 30                 # history that expires is kept at least this long
MAX_THINGS = 150
NEAR = 0.35                     # how close in meaning something has to be to be offered as "maybe"
GONE = "[forgotten]"
_ROOTS = {"vault-index", "active priorities"}       # taken apart line by line, never deleted whole
_SHELF = re.compile(r"\d\d - ")        # "03 - People": the vault's own folders, and the note about each
_WORD = re.compile(r"\w+")
_lock = threading.Lock()


class ForgetError(Exception):
    """Something the person should hear about in plain words."""


@dataclass
class Thing:
    kind: str                   # "note" (all of it) | "lines" | "turn" | "task"
    ref: str                    # the note's path in the vault | the day | the task's number
    text: str                   # exactly what's there
    where: str = ""             # in words
    at: int = 0                 # lines: the first one, from 0
    t: float = 0.0              # turn: when it ended...
    since: float = 0.0          # ...and when the one before it did
    sure: bool = True           # it has the words; False: only close in meaning

    def shown(self, n: int = 220) -> str:
        """Its words, without the marks notes are written with."""
        lines = (memory.parse_frontmatter(self.text)[1] if self.kind == "note" else self.text).splitlines()
        lines = [re.sub(r"\*\*|__|\[\[|\]\]|^\s*(#+|[-*+]|>)\s+", "", x).strip() for x in lines]
        s = " \u00b7 ".join(x for x in lines if x)
        return s if len(s) <= n else s[:n - 1].rstrip() + "\u2026"


@dataclass
class Find:
    id: int
    about: str
    things: list[Thing]
    also: list[str]             # where else it's mentioned, that isn't memory (a reminder)
    made: float                 # when, by the clock
    more: int = 0               # how many didn't fit
    used: bool = False


@dataclass
class Done:
    """What was forgotten, for whoever has to finish the job (the app)."""
    id: str
    n: int
    said: str
    look: "Look" = None
    here: bool = False          # asked for in the conversation, which now has it in mind
    turn: int = 0               # ...and in which reply (bus.new_turn)


# ---- does this mention it? ------------------------------------------------------------------

def _plain(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))


def _words(s: str) -> list[str]:
    return _WORD.findall(_plain(s))


def _terms(about: str) -> list[str]:
    words = list(dict.fromkeys(_words(about)))
    return [w for w in words if w not in memory.STOP and (len(w) > 1 or w.isdigit())] or words


def _has(term: str, words: set[str]) -> bool:
    """The word, or another form of it (dentist, dentists)."""
    return term in words or len(term) >= 4 and any(
        w.startswith(term) and len(w) - len(term) <= 3 or len(w) >= 4 and term.startswith(w) and len(term) - len(w) <= 2
        for w in words)


def _all(terms: list[str], text: str) -> bool:
    if not terms:
        return False
    words = set(_words(text))
    return all(_has(t, words) for t in terms)


@dataclass
class Look:
    """What to clear out of the logs and copies."""
    terms: list[str] = field(default_factory=list)              # any line with all of these
    texts: list[str] = field(default_factory=list)              # any line with one of these in it
    times: list[tuple[float, float]] = field(default_factory=list)   # whatever was going on then

    def hits(self, text: str) -> bool:
        flat = " ".join(_plain(text).split())
        if self.terms and all(t[:4] in flat for t in self.terms) and _all(self.terms, flat):
            return True
        return any(x in flat for x in self.texts)

    def during(self, t: float) -> bool:
        return any(a < t <= b for a, b in self.times)


def _look(find: Find, chosen: list[Thing]) -> Look:
    texts = [(x, 25) for c in chosen if c.kind == "turn" for x in c.text.split("\nChronos: ")]
    texts += [(x, 12) for c in chosen if c.kind != "turn" for x in c.text.splitlines()]
    texts = [(" ".join(_plain(re.sub(r"^\s*(You: |#+ |[-*+] |\d+[.)] )", "", x)).split()), n) for x, n in texts]
    everything = all(c in chosen for c in find.things if c.sure)
    return Look(terms=_terms(find.about) if everything else [],     # you kept some of it: the words themselves may stay
                texts=list(dict.fromkeys(x[:80] for x, n in texts if len(x) >= n)),     # the logs cut long ones short
                times=[(c.since, c.t) for c in chosen if c.kind == "turn"])


# ---- finding ----------------------------------------------------------------------------------

_finds: dict[int, Find] = {}
_made = 0


def _notes(vault: Path):
    for p in sorted(vault.rglob("*.md")):
        rel = p.relative_to(vault)
        if any(part.startswith(".") for part in rel.parts) or "template" in p.stem.lower():
            continue
        try:
            yield rel.as_posix(), p, p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue


def _in_note(rel: str, text: str, wanted, whole) -> list[Thing]:
    """What in this note is wanted: all of it, a section with its heading, or
    single bullets and paragraphs."""
    name = Path(rel).stem
    folders = [f for f in Path(rel).parent.parts if not _SHELF.match(f)]
    if (whole(name) or any(whole(f) for f in folders)) and name.lower() not in _ROOTS and not _SHELF.match(name):
        return [Thing("note", rel, text, f"the whole note \u201c{name}\u201d")]
    lines, out, covered = text.splitlines(), [], set()
    heads = [(i, len(m.group(1)), m.group(2)) for i, x in enumerate(lines) if (m := memory._HEADING.match(x))]
    for k, (i, level, title) in enumerate(heads):
        if i in covered or not whole(title):
            continue
        end = next((j for j, lvl, _ in heads[k + 1:] if lvl <= level), len(lines))
        while end > i + 1 and not lines[end - 1].strip():
            end -= 1
        covered.update(range(i, end))
        out.append(Thing("lines", rel, "\n".join(lines[i:end]), f"{name}: the part called \u201c{title}\u201d", at=i))
    for p in memory.pieces(text):
        if p.start not in covered and wanted(name, p):
            covered.update(range(p.start, p.tail))
            out.append(Thing("lines", rel, "\n".join(lines[p.start:p.tail]),
                             name + (f" \u203a {p.head}" if p.head and p.head != name else ""), at=p.start))
    return sorted(out, key=lambda c: c.at)


def _turn(day: str, e: dict, before: float) -> Thing:
    t = float(e.get("t") or 0)
    shown = "".join(f"\nOn screen, {c.get('title') or ''}: {c.get('text') or ''}" for c in e.get("cards") or [] if isinstance(c, dict))
    return Thing("turn", day, f"You: {e.get('you') or ''}\nChronos: {e.get('chronos') or ''}{shown}",
                 datetime.fromtimestamp(t).strftime("%a %d %b, %I:%M %p").replace(" 0", " "), t=t,
                 since=max(before, t - 1800))


def _turns() -> list[Thing]:
    out, before = [], 0.0
    for day, e in history.every():
        c = _turn(day, e, before)
        before = c.t
        out.append(c)
    return out


def _whole_days(since: float, until: float) -> set[str]:
    """The days this covers completely (today counts, up to now)."""
    out, day = set(), datetime.fromtimestamp(since).replace(hour=0, minute=0, second=0, microsecond=0)
    while day.timestamp() <= until and len(out) < 4000:
        after = day + timedelta(days=1)
        if day.timestamp() >= since - 1 and min(after.timestamp() - 1, time.time()) <= until:
            out.add(day.date().isoformat())
        day = after
    return out


def _task_text(d: dict) -> str:
    bits = [d.get("title"), d.get("request"), d.get("said"), d.get("result"), d.get("problem"), *(d.get("did") or [])]
    bits += [f"{s.get('text', '')} {s.get('note', '')}" for s in d.get("steps") or []]
    bits += [f"{c.get('title', '')} {c.get('text', '')}" for c in d.get("cards") or []]
    return "\n".join(str(b) for b in bits if b)


def mentions(reminders, routines, lists=(), pages=()) -> list[tuple[str, str]]:
    """Your plans aren't what Chronos remembers, so forgetting only points
    them out: (what to call it, its words)."""
    from chronos import words
    return ([(f"\u201c{w}\u201d in the list of words I know, in Settings", w) for w, _ in map(words.split, words.lines())]
            + [(f"the reminder \u201c{r.text}\u201d", r.text) for r in reminders]
            + [(f"{p['name']}, a page being watched", " ".join(str(p.get(k) or "") for k in ("name", "says", "gone", "near"))) for p in pages]
            + [(f"the routine \u201c{r.name}\u201d", f"{r.name} {r.instruction}") for r in routines]
            + [(f"\u201c{t['text']}\u201d on your list {x['name']}", f"{x['name']} {t['text']}") for x in lists for t in x["things"]])


def find(index: memory.MemoryIndex, about: str = "", *, since: float = 0, until: float = 0, tasks=None,
         others: list[tuple[str, str]] | None = None) -> Find:
    """Everything about `about` (all its words, or close in meaning), or said
    between `since` and `until`, or both. Changes nothing."""
    global _made
    about = " ".join(str(about or "").split())[:200]
    terms, timed = _terms(about), bool(since or until)
    if not terms and not timed:
        raise ForgetError("Say what to forget: a few words, or a time such as today or the last hour.")
    until = until or time.time() + 60
    then = lambda t: not timed or since <= t <= until
    said = _turns()
    things: list[Thing] = []

    if timed:                                            # what was written down in that time, and that day's own note
        days = _whole_days(since, until)
        written = review.LOG.between(since, until)
        wanted = lambda name, p: ((memory._DATE_NAME.search(name) or [None])[0] in days or
                                  review.fingerprint(p.text) in written) and (not terms or _all(terms, f"{p.head} {p.text}"))
        whole = lambda title: False
    else:
        wanted = lambda name, p: _all(terms, p.text) or (
            _all(terms, f"{name} {p.head} {p.text}") and any(_has(t, set(_words(p.text))) for t in terms))
        whole = lambda title: _all(terms, title)
    for rel, _, text in _notes(index.vault):
        things += _in_note(rel, text, wanted, whole)
    things += [c for c in said if then(c.t) and (not terms or _all(terms, c.text))]
    for d in (tasks._read()["items"] if tasks is not None else []):
        if d.get("finished") and d.get("status") not in ("queued", "working", "checking") \
                and then(float(d["finished"])) and (not terms or _all(terms, _task_text(d))):
            things.append(Thing("task", str(d.get("id")), _task_text(d), f"the task \u201c{d.get('title')}\u201d"))
    if terms and not timed:
        things += _maybe(index, about, things, said)
    also = [label for label, text in others or [] if terms and _all(terms, text)]
    with _lock:
        _made += 1
        got = Find(_made, about, things[:MAX_THINGS], also, time.time(), max(0, len(things) - MAX_THINGS))
        _finds[got.id] = got
        while len(_finds) > 8:
            _finds.pop(next(iter(_finds)))
    return got


def _maybe(index: memory.MemoryIndex, about: str, have: list[Thing], said: list[Thing]) -> list[Thing]:
    """Close in meaning, though the words aren't there. Never chosen by itself."""
    out = []
    for near, r in index._alike(about, None, 12)[0]:
        if near < NEAR:
            break
        if r["source"] == "conversation":
            c = next((c for c in said if c.ref == r["title"].split(" ")[-1] and c.text == r["body"]), None)
        else:
            try:
                text = (index.vault / r["path"]).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            c = next(iter(_in_note(r["path"], text, lambda name, p: p.words == r["body"], lambda title: False)), None)
        if c and not any(h.kind == "note" and h.ref == c.ref or h.ref == c.ref and h.t == c.t and
                         h.at <= c.at < h.at + max(1, len(h.text.splitlines())) for h in have + out):
            c.sure = False
            out.append(c)
    return out


def pick(index: memory.MemoryIndex, kind: str, ref: str, *, text: str = "", t: float = 0) -> dict:
    """One thing you pointed at in the app, as a list of its own: what
    forget() takes."""
    global _made
    thing = None
    if kind == "turn":
        thing = next((c for c in _turns() if abs(c.t - t) < 0.001), None)
    elif kind in ("note", "lines"):
        said = next((s for rel, _, s in _notes(index.vault) if rel == ref), None)
        if said is not None and kind == "note":
            thing = Thing("note", ref, said, f"the whole note \u201c{Path(ref).stem}\u201d")
        elif said is not None and text.strip():
            c = Thing("lines", ref, text, Path(ref).stem)
            c.at = _still_there(said.splitlines(), c)
            thing = c if c.at >= 0 else None
    if thing is None:
        raise ForgetError("That isn't there any more, or it has changed. Reload the page.")
    with _lock:
        _made += 1
        _finds[_made] = Find(_made, "", [thing], [], time.time())
        return {"find": _made}


def _count(things: list[Thing]) -> str:
    n = {k: sum(c.kind == k for c in things) for k in ("note", "lines", "turn", "task")}
    bits = [f"{n['note']} whole note{'s' * (n['note'] != 1)}" if n["note"] else "",
            f"{n['lines']} thing{'s' * (n['lines'] != 1)} in your notes" if n["lines"] else "",
            f"{n['turn']} thing{'s' * (n['turn'] != 1)} we said" if n["turn"] else "",
            f"{n['task']} finished task{'s' * (n['task'] != 1)}" if n["task"] else ""]
    bits = [b for b in bits if b]
    return bits[0] if len(bits) == 1 else ", ".join(bits[:-1]) + " and " + bits[-1] if bits else "nothing"


def listed(f: Find) -> str:
    """The list, numbered, for Claude to read."""
    what = f" about \u201c{f.about}\u201d" if f.about else ""
    also = ("\nAlso mentioned in: " + "; ".join(f.also) + ". Those aren't memory, so they stay unless you're asked to "
            "cancel them.") if f.also else ""
    if not f.things:
        return f"There's nothing{what} in memory.{also}"
    lines = [f"Find {f.id}{what}. Nothing has been deleted."]
    for title, group in (("", [c for c in f.things if c.sure]),
                         ("Close in meaning, but without the words. Leave these out unless they're clearly meant:",
                          [c for c in f.things if not c.sure])):
        if group:
            lines += [title] if title else []
            lines += [f"[{f.things.index(c) + 1}] {c.where}: {c.shown()}" for c in group]
    if f.more:
        lines.append(f"...and {f.more} more that don't fit. Forget these first, then look again, or be more exact.")
    return "\n".join(lines) + also + (
        f"\nTo forget what's meant, call forget with find {f.id}, and items if it isn't all of the ones with the words. "
        f"The person is shown exactly what would go and asked once.")


# ---- choosing, and asking -----------------------------------------------------------------------

def _chosen(ti: dict, after: bool = False) -> tuple[Find, list[Thing]]:
    try:
        f = _finds.get(int(ti.get("find")))
        items = [int(i) for i in ti.get("items") or []]
    except (TypeError, ValueError):
        raise ForgetError("Give the find's number, and the items as numbers from its list.")
    if f is None or f.used and not after or time.time() - f.made > KEEP_FIND_S:
        raise ForgetError("There's no such list any more. Look again with find_to_forget.")
    if any(not 1 <= i <= len(f.things) for i in items):
        raise ForgetError(f"That list only has items 1 to {len(f.things)}.")
    chosen = [f.things[i - 1] for i in dict.fromkeys(items)] if items else [c for c in f.things if c.sure]
    if not chosen:
        raise ForgetError("Nothing on that list has those words. Say which items are meant.")
    return f, chosen


def check(ti: dict) -> str:
    try:
        _chosen(ti)
        return ""
    except ForgetError as e:
        return str(e)


def phrase(ti: dict, after: bool = False) -> tuple[str, str]:
    """(what to say, the whole list) for the question."""
    try:
        f, chosen = _chosen(ti, after)
    except ForgetError:
        return "forget some things", ""
    about = f" about \u201c{f.about}\u201d" if f.about else ""
    return f"forget {_count(chosen)}{about}", "\n".join(f"{c.where}: {c.shown(160)}" for c in chosen)


# ---- taking it out -------------------------------------------------------------------------------

def _save(p: Path, text: str) -> None:
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:      # line endings as they were
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    _replace(tmp, p)


def _raw(p: Path) -> str:
    """As it is, line endings and all."""
    with open(p, encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


def _bare(line: str) -> str:
    """Without whatever ends it."""
    return (line.splitlines() or [""])[0]


def _still_there(lines: list[str], c: Thing) -> int:
    """Where these lines are now, or -1 if they've changed."""
    want = c.text.split("\n")
    here = lambda i: [_bare(x) for x in lines[i:i + len(want)]] == want
    if here(c.at):
        return c.at
    return next((i for i in range(len(lines) - len(want) + 1) if here(i)), -1)


def forget(index: memory.MemoryIndex, ti: dict, *, tasks=None, by: str = "") -> Done:
    f, chosen = _chosen(ti)
    with _lock:
        f.used = True
        return _forget(index, f, chosen, tasks, by)


def _forget(index, f: Find, chosen: list[Thing], tasks, by: str) -> Done:
    now = time.time()
    kept: dict = {"id": f"{int(now * 1000)}", "t": now, "n": 0, "notes": [], "lines": [], "turns": [], "tasks": []}
    out: list[Thing] = []                                # what's really going
    notes: dict[str, tuple[Path, list[str], list[tuple[int, int]]]] = {}
    for c in chosen:
        if c.kind in ("note", "lines"):
            p = index.vault / c.ref
            try:
                raw = _raw(p)
            except OSError:
                continue
            if c.kind == "note":
                if raw.splitlines() == c.text.splitlines():
                    kept["notes"].append({"path": c.ref, "text": raw})
                    out.append(c)
                continue
            _, lines, cuts = notes.setdefault(c.ref, (p, raw.splitlines(keepends=True), []))
            at = _still_there(lines, c)
            if at >= 0:
                n = len(c.text.split("\n"))
                cuts.append((at, at + n))
                out.append(c)
    turns: dict[str, set[float]] = {}
    for c in chosen:
        if c.kind == "turn":
            turns.setdefault(c.ref, set()).add(c.t)
            out.append(c)
    gone = {c.ref for c in chosen if c.kind == "task"}
    if gone and tasks is not None:
        kept["tasks"] = [d for d in tasks._read()["items"] if str(d.get("id")) in gone]
        out += [c for c in chosen if c.kind == "task"]
    for rel, (p, lines, cuts) in notes.items():
        cuts[:] = sorted(set(cuts))
        kept["lines"].append({"path": rel, "cuts": [{"at": a, "text": "".join(lines[a:b]),
                                                     "after": lines[a - 1] if a else ""} for a, b in cuts]})
    for day, ts in turns.items():
        kept["turns"].append({"day": day, "lines": history.lines(day, ts)})
    if not out:
        raise ForgetError("Those have all changed since I looked, so I left them. Look again with find_to_forget.")
    kept["n"] = len(out)
    learned = ({n["path"] for n in kept["notes"]},
               {review.fingerprint(p.text) for c in out if c.kind == "lines" for p in memory.pieces(c.text)})
    kept["learned"] = review.LOG.about(*learned)
    look = _look(f, chosen)
    FOLDER.mkdir(parents=True, exist_ok=True)            # written down before anything goes
    record = FOLDER / f"{kept['id']}.json"
    _save(record, json.dumps(kept, ensure_ascii=False))

    trouble = []
    for n in kept["notes"]:
        try:
            p = index.vault / n["path"]
            p.unlink()
            for d in p.relative_to(index.vault).parents:      # a folder named after it goes too, once it's empty
                if d.name and look.hits(d.name) and not any((index.vault / d).iterdir()):
                    (index.vault / d).rmdir()
        except OSError as e:
            trouble.append(f"{Path(n['path']).name} ({type(e).__name__})")
    for rel, (p, lines, cuts) in notes.items():
        drop = {i for a, b in cuts for i in range(a, b)}
        try:
            _save(p, "".join(x for i, x in enumerate(lines) if i not in drop))
        except OSError as e:
            trouble.append(f"{p.name} ({type(e).__name__})")
    for day, ts in turns.items():
        history.remove(day, ts)
    if kept["tasks"]:
        tasks.remove({d.get("id") for d in kept["tasks"]})
    try:
        review.LOG.forget(*learned)
    except OSError as e:
        trouble.append(f"the record of how it was learned ({type(e).__name__})")
    try:
        earlier.drop({n["path"] for n in kept["notes"]} | set(notes), look.hits)
    except OSError as e:
        trouble.append(f"an earlier copy of a note ({type(e).__name__})")
    try:
        from chronos import backup
        backup.clean(look, index.vault)
    except Exception as e:                               # (a damaged one, or a full disk)
        log(f"[backup] couldn't clean a backup after forgetting: {type(e).__name__}")
        trouble.append(f"a backup ({type(e).__name__})")
    scrub(look)
    try:
        index.scrub()
    except Exception as e:                               # it's only a cache: without it, everything's read afresh
        log(f"[memory] rebuilding the search index after forgetting: {e!r}")
        index.rebuild()
    activity.record("memory", event="forgot", n=len(out), what=_count(out), by=by)
    log(f"[memory] forgot {_count(out)}")
    left = len(chosen) - len(out)
    said = (f"Forgotten: {_count(out)}."
            + (f" {left} had changed since I looked, so {'it was' if left == 1 else 'they were'} left alone." if left else "")
            + (f" These couldn't be changed: {', '.join(trouble)}." if trouble else ""))
    return Done(kept["id"], len(out), said, look)


def scrub(look: Look) -> None:
    """The words go from the logs. That something happened stays."""
    activity.blank(lambda e: look.during(float(e.get("t") or 0)) and e.get("kind") in ("tool", "permission", "checkpoint")
                   or look.hits(" ".join(str(v) for v in e.values() if isinstance(v, str)))
                   or str(e.get("tool", "")).endswith(("__find_to_forget", "__forget")), GONE)

    def line(stamp: str, words: str) -> bool:
        try:
            t = time.mktime(time.strptime(stamp, "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            t = 0.0
        return look.during(t) and words.startswith("[") or look.hits(words)
    rewrite_log(line, GONE)


# ---- Claude Code's own copies ---------------------------------------------------------------------

def _claude_home() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def _temp_folders(copy: Path) -> set[Path]:
    """Where Claude Code puts this session's loose files (pictures you showed
    it among them): a folder with the session's id for a name. The record says
    where; and it's looked for where they usually are."""
    import tempfile
    sid, out = copy.stem, set()
    for base in filter(None, (os.environ.get("CLAUDE_CODE_TMPDIR"), tempfile.gettempdir())):
        for d in (Path(base), *Path(base).glob("claude*")):
            out.add(d / copy.parent.name / sid)
    try:
        with open(copy, encoding="utf-8", errors="replace") as f:
            for line in f:
                if "[Image: source: " in line:
                    for m in re.finditer(r"\[Image: source: ([^\]\"]+)\]", line):
                        p = Path(m.group(1).replace("\\\\", "\\"))
                        if p.parent.name == "images" and p.parent.parent.name == sid:      # (anyone's words could look like this)
                            out.add(p.parent.parent)
    except OSError:
        pass
    return {d for d in out if len(sid) >= 32 and d.is_dir() and not d.is_symlink()}


def _copies() -> list[Path]:
    """Claude Code's record of each session it ran in this folder."""
    folder = _claude_home() / "projects" / re.sub(r"[^a-zA-Z0-9]", "-", str(ROOT))
    return sorted(folder.glob("*.jsonl")) if folder.is_dir() else []


def _when(raw: str) -> float:
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def copies_of(look: Look) -> list[Path]:
    """Which of Chronos's own sessions hold it. A session you ran yourself in
    this folder (Claude Code says which program each belongs to) is yours,
    and is never touched."""
    out = []
    for p in _copies():
        ours = hit = False
        first = last = 0.0
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                for line in f:
                    ours = ours or '"entrypoint":"sdk-py"' in line
                    if not ours and ('"entrypoint":"' in line):
                        break
                    m = re.search(r'"timestamp":"([^"]+)"', line)
                    if m:
                        last = _when(m.group(1))
                        first = first or last
                    hit = hit or look.hits(line.replace("\\n", " ").replace('\\"', '"'))
        except OSError:
            continue
        if ours and (hit or first and any(first - 120 <= t <= last + 120 for _, t in look.times)):
            out.append(p)
    return out


def remove_copies(look: Look, record: str = "") -> int:
    """Delete them. Chronos has its own history, so nothing else is lost."""
    import shutil
    n, stuck = 0, []
    for p in copies_of(look):
        try:
            loose = _temp_folders(p)
            p.unlink()
            for d in (p.with_suffix(""), *loose):            # what its helpers did, and pictures
                shutil.rmtree(d, ignore_errors=True)
            n += 1
        except OSError:
            stuck.append(str(p))
    if stuck:                                            # in use: tried again at the next launch (tidy)
        log(f"[memory] {len(stuck)} of Claude Code's copies couldn't be deleted yet")
        try:
            path = FOLDER / f"{record}.json"
            d = json.loads(path.read_text(encoding="utf-8"))
            _save(path, json.dumps(dict(d, stuck=stuck), ensure_ascii=False))
        except (OSError, ValueError):
            pass
    return n


PICTURE_S = 15 * 60             # a picture stays in Claude Code's record this long, for what you ask next
NO_PICTURE = "[There was a picture here. Chronos doesn't keep them; look again if you need to.]"
_looked: dict[Path, tuple] = {}                          # copies without pictures: (size, when it was changed)


def _without_pictures(x, n: list):
    """The same record, with a line of words where each picture was."""
    if isinstance(x, list):
        return [_without_pictures(v, n) for v in x]
    if not isinstance(x, dict):
        return x
    if x.get("type") == "image" and (isinstance(x.get("source"), dict) or isinstance(x.get("data"), str)):
        n.append(1)
        return {"type": "text", "text": NO_PICTURE}
    if isinstance(x.get("base64"), str) and x["base64"]:
        n.append(1)
        x = dict(x, base64="")
    return {k: _without_pictures(v, n) for k, v in x.items()}


def drop_pictures(older_than: float = PICTURE_S) -> int:
    """Claude Code writes every picture it's shown into its own record of the
    session, and what you showed it into a file as well. They go when they're this old: until then, a
    follow-up question still works if the session has to reconnect. Returns
    how many went. Sessions you ran yourself aren't touched."""
    gone = 0
    for top in _copies():
        for p in [top, *(top.with_suffix("").rglob("*.jsonl") if top.with_suffix("").is_dir() else ())]:
            try:
                st = p.stat()
                if _looked.get(p) == (st.st_size, st.st_mtime_ns):
                    continue
                if p == top and not _ours(p):
                    _looked[p] = (st.st_size, st.st_mtime_ns)
                    break
                before = time.time() - older_than
                n, waiting = _drop(p, st, before)
                gone += n
                for d in _temp_folders(p) if p == top else ():
                    for f in (d / "images").glob("*"):
                        if f.stat().st_mtime > before:
                            waiting = True
                        else:
                            f.unlink()
                if not n and not waiting:                    # (changed ones are looked at once more)
                    _looked[p] = (st.st_size, st.st_mtime_ns)
            except OSError as e:                             # in use: next time
                log(f"[memory] couldn't take the pictures out of one of Claude Code's copies yet: {type(e).__name__}")
    return gone


def _ours(p: Path) -> bool:
    with open(p, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"entrypoint":"' in line:
                return '"entrypoint":"sdk-py"' in line
    return False


def _drop(p: Path, st: os.stat_result, before: float) -> tuple[int, bool]:
    """(how many pictures went from this file, whether some have to stay for now)."""
    out, n, waiting = p.with_suffix(".chronos-tmp"), 0, False
    try:
        with open(p, encoding="utf-8", errors="surrogateescape", newline="") as f, \
                open(out, "w", encoding="utf-8", errors="surrogateescape", newline="") as to:
            for line in f:
                if len(line) > 400 and ('"image"' in line or '"base64"' in line):
                    try:
                        d = json.loads(line)
                    except ValueError:
                        d = None
                    if isinstance(d, dict):
                        mine: list = []
                        new = _without_pictures(d, mine)
                        if mine and _when(str(d.get("timestamp") or "")) > before:
                            waiting = True
                        elif mine:
                            n += len(mine)
                            line = json.dumps(new, ensure_ascii=False, separators=(",", ":")) + "\n"
                to.write(line)
        if n and p.stat().st_size == st.st_size:             # (it has grown meanwhile: next time)
            os.replace(out, p)
            return n, waiting
        return 0, waiting or n > 0
    finally:
        out.unlink(missing_ok=True)


# ---- putting it back, and letting it go -------------------------------------------------------------

def _records() -> list[tuple[Path, dict]]:
    out = []
    for p in sorted(FOLDER.glob("*.json"), reverse=True) if FOLDER.is_dir() else []:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            float(d["t"]), int(d["n"])
            out.append((p, d))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def recent() -> list[dict]:
    """What can still be put back. Only you are shown this, in the app."""
    out = []
    for _, d in _records():
        first = next(iter([n["path"].rsplit("/", 1)[-1] for n in d["notes"]] + [c["text"] for x in d["lines"] for c in x["cuts"]]
                          + [json.loads(x).get("you") or "" for t in d["turns"] for x in t["lines"]]
                          + [t.get("title", "") for t in d["tasks"]]), "")
        out.append({"id": d["id"], "t": d["t"], "n": d["n"], "first": Thing("lines", "", first).shown(120),
                    "days": max(0, round((d["t"] + KEEP_S - time.time()) / 86400))})
    return out


def _find_record(rid: str) -> tuple[Path, dict]:
    got = next(((p, d) for p, d in _records() if d["id"] == str(rid)), None)
    if got is None:
        raise ForgetError("That's gone for good, or was already put back.")
    return got


def put_back(index: memory.MemoryIndex, rid: str, *, tasks=None) -> str:
    """Everything from one forgetting, where it was. The logs stay as they are."""
    with _lock:
        path, d = _find_record(rid)
        for n in d["notes"]:
            p = index.vault / n["path"]
            if p.exists():                               # there's a new one by that name: both stay
                p = p.with_name(f"{p.stem} (put back).md")
            p.parent.mkdir(parents=True, exist_ok=True)
            _save(p, n["text"])
        for x in d["lines"]:
            p = index.vault / x["path"]
            lines = _raw(p).splitlines(keepends=True) if p.exists() else []
            end = "\n" if lines and not any(y.endswith("\r\n") for y in lines) else ""     # its endings were changed since
            for c in x["cuts"]:                          # first to last, so each lands on its old line number
                at, same = min(c["at"], len(lines)), _bare(c["after"])
                here = [i for i, y in enumerate(lines) if _bare(y) == same]
                if at and here and at - 1 not in here:   # the note's changed: after the same line as before
                    at = min(here, key=lambda i: abs(i + 1 - c["at"])) + 1
                back = [_bare(y) + end if end and y.endswith("\n") else y for y in c["text"].splitlines(keepends=True)]
                if at and lines[at - 1] == _bare(lines[at - 1]):          # the last line, with nothing to end it
                    lines[at - 1] += end or "\r\n"
                if at < len(lines) and back[-1] == _bare(back[-1]):
                    back[-1] += end or "\r\n"
                lines[at:at] = back
            p.parent.mkdir(parents=True, exist_ok=True)
            _save(p, "".join(lines))
        for t in d["turns"]:
            history.restore(t["day"], t["lines"])
        if d["tasks"] and tasks is not None:
            tasks.restore(d["tasks"])
        review.LOG.restore(d.get("learned") or [])
        path.unlink()
        index._fresh_at = 0.0
    activity.record("memory", event="put back", n=d["n"], by="app")
    return f"Put back: {d['n']} thing{'s' * (d['n'] != 1)}."


def _last() -> dict:
    got = _records()
    if not got:
        raise ForgetError("There's nothing to put back: nothing was forgotten in the last week.")
    return got[0][1]


def back_check(ti: dict | None = None) -> str:
    try:
        _last()
        return ""
    except ForgetError as e:
        return str(e)


def back_phrase() -> tuple[str, str]:
    """The question doesn't say what it was: it isn't there to be read out."""
    try:
        d = _last()
    except ForgetError:
        return "put back what was forgotten", ""
    many = f"{d['n']} things" if d["n"] != 1 else "one thing"
    return f"put back what I last forgot ({many})", f"{many}, forgotten {clock.spoken_when(datetime.fromtimestamp(d['t']).astimezone(), datetime.now().astimezone())}"


def put_back_last(index: memory.MemoryIndex, *, tasks=None) -> str:
    return put_back(index, _last()["id"], tasks=tasks)


def erase(rid: str) -> str:
    """Gone for good, now rather than at the end of the week."""
    path, d = _find_record(rid)
    path.unlink()
    activity.record("memory", event="erased", n=d["n"], by="app")
    return "Gone for good."


def tidy(keep_days: int = 0) -> None:
    """Once a day: what was forgotten a week ago goes, and so does history
    older than you want kept (0: all of it is kept)."""
    for p, d in _records():
        for s in d.get("stuck") or []:
            try:
                Path(s).unlink(missing_ok=True)
            except OSError:
                pass
        if time.time() - d["t"] > KEEP_S:
            p.unlink(missing_ok=True)
    if keep_days >= 1:
        last = (datetime.now() - timedelta(days=keep_days)).strftime("%Y-%m-%d")
        old = [p for folder in (history.HIST_DIR, activity.ACT_DIR) if folder.is_dir() for p in folder.glob("*.jsonl")
               if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.stem) and p.stem < last]
        for p in old:
            try:
                p.unlink()
            except OSError as e:
                log(f"[memory] couldn't delete {p.name}: {e!r}")
        if old:
            log(f"[memory] deleted {len(old)} day files older than {keep_days} days")
            activity.record("memory", event="expired", n=len(old), by="settings")
