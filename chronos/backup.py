"""Backups: one file a day with everything Chronos can't make again.

    state/backups/Chronos 2026-12-24 0312.zip
        backup.json     what's in it, when it was made, a checksum for each file
        vault/...       your notes, and what's kept with them
        state/...       reminders, routines, lists, conversations
        chronos.json    your settings; CLAUDE.md and AGENTS.md, who Chronos is

An ordinary zip, so it can be opened without Chronos. Kept: a week of daily
ones, one a week for the four weeks before that, the last few you asked for,
and the last few made just before something was put back. With a folder set
(another drive, say) they're copied there too, and only copies made from here
are ever tidied away there.

What's left out, so that a backup is never a key to anything: paired phones,
remembered approvals, the permission mode, the calendars' private addresses.

Putting back adds and never takes away: a note goes back to how it was (what
it says now stays under Earlier versions), and whatever is missing comes back.
What you've made since stays. It's done by you, on the Health page or with
`chronos.bat restore`; Claude has no tool for it.

What you've had forgotten goes from the backups too (`clean`). A copy on a
drive that isn't plugged in is replaced the next time it is.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import zipfile
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath

from chronos import activity, clock, config, earlier, history, review
from chronos.config import ROOT, STATE_DIR
from chronos.log import log
from chronos.reminders import FOLLOW_UP, _replace, _write_through

FOLDER = STATE_DIR / "backups"
RECORD = STATE_DIR / "backups.json"
LEARNED = STATE_DIR / "learned.jsonl"
WHO = [ROOT / "CLAUDE.md", ROOT / "AGENTS.md"]
NAME = re.compile(r"Chronos \d{4}-\d\d-\d\d \d{4}(?: \d+)?\.zip")
STORES = ("reminders.json", "routines.json", "lists.json")
DAILY, WEEKLY, ASKED, BEFORE = 7, 4, 5, 3               # how many of each are kept
MOST_BYTES = 50 * 2**20                                 # a file bigger than this is left out, and named
MOST_IN_ALL = 4 * 2**30                                 # nothing that unpacks to more than this is opened
TRY_AGAIN_S = 3600
LATE_S = 4 * 86400                                      # this long without one is worth a word
PARTS = {"memory": "Notes", "day": "Reminders, routines and lists", "talk": "Conversations",
         "settings": "Settings, and who Chronos is"}
# Settings that belong to this PC, or that say what's allowed, stay as they are.
_STAYS = {"mic_device", "stt_device", "tts_device", "backup_dir"}
_WORDS = ("name", "greeting", "signoff")                # settings that aren't on the page, but are yours
_ODD = re.compile(r'[<>:"|?*\\\x00-\x1f]')
_RESERVED = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)", re.I)
_TEXT = {".md", ".markdown", ".txt", ".canvas", ".base", ".csv", ".json"}
_lock = threading.RLock()


class BackupError(Exception):
    """Says what's wrong in words that can be read out."""


@dataclass
class Backup:
    path: Path
    made: datetime
    why: str = "daily"                      # daily, asked, before (something was put back)
    counts: dict = field(default_factory=dict)
    files: dict = field(default_factory=dict)       # name -> [sha256, mtime]
    left: list = field(default_factory=list)        # too big, or couldn't be read
    size: int = 0
    mark: str = ""                          # the same for two with the same in them

    @property
    def name(self) -> str:
        return self.path.name


# ---- what goes in --------------------------------------------------------------------------
def _allowed(rel: str) -> bool:
    """A name that can be put back safely, on any PC: inside its folder, and
    nothing that steers Claude Code, git or Obsidian."""
    parts = PurePosixPath(rel).parts
    return bool(parts) and not rel.startswith("/") and "\\" not in rel and all(
        p not in ("", ".", "..") and not p.startswith(".") and p == p.rstrip(" .") and not _ODD.search(p)
        and not _RESERVED.match(p) and p.lower() not in ("claude.md", "claude.local.md", "agents.md") for p in parts)


def _part(name: str) -> str:
    """Which part of a backup a file in it belongs to, or "" if it has no
    place in one."""
    top, _, rest = name.partition("/")
    if top == "vault" and rest and _allowed(rest):
        return "memory"
    if name == "state/learned.jsonl":
        return "memory"
    if top == "state" and rest in STORES:
        return "day"
    if re.fullmatch(r"state/conversations/\d{4}-\d\d-\d\d\.jsonl", name):
        return "talk"
    return "settings" if name in ("chronos.json", "CLAUDE.md", "AGENTS.md") else ""


def _bytes(p: Path) -> bytes | None:
    """None if it isn't there. Windows says no for a moment while a file is
    being replaced."""
    for attempt in range(10):
        try:
            return p.read_bytes()
        except FileNotFoundError:
            return None
        except OSError:
            if attempt == 9:
                raise
            time.sleep(0.05)
    return None


def _settings() -> bytes | None:
    raw = _bytes(config.CONFIG_PATH)
    try:
        data = json.loads((raw or b"").decode("utf-8-sig"))
        return json.dumps({k: v for k, v in data.items() if k in _yours()}, indent=2, ensure_ascii=False).encode()
    except (ValueError, AttributeError):
        return None                                         # none, or damaged


def _yours() -> set[str]:
    from chronos.api import SETTINGS
    return (set(SETTINGS) | set(_WORDS)) - _STAYS


def _contents(vault: Path):
    """(its name in the backup, the file, or the bytes themselves)."""
    for folder, dirs, names in os.walk(vault):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for n in sorted(names):
            p = Path(folder) / n
            rel = p.relative_to(vault).as_posix()
            if _allowed(rel) and not n.endswith((".tmp", "~")):
                yield f"vault/{rel}", p
    yield "state/learned.jsonl", LEARNED
    for n in STORES:
        yield f"state/{n}", STATE_DIR / n
    for p in sorted(history.HIST_DIR.glob("*.jsonl")) if history.HIST_DIR.is_dir() else []:
        yield f"state/conversations/{p.name}", p
    yield "chronos.json", _settings()
    for p in WHO:
        yield p.name, p


# ---- making one -----------------------------------------------------------------------------
def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _count(files: dict) -> dict:
    out = {k: 0 for k in PARTS}
    for n in files:
        if n != "state/learned.jsonl" and _part(n):
            out[_part(n)] += 1
    return out


def _write(path: Path, items, head: dict) -> dict:
    """The zip, whole or not at all: written beside it, read back, then put in
    its place. items: (name, bytes, mtime). Returns what's in it."""
    files: dict[str, list] = {}
    tmp = path.with_name(f"making-{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        with open(tmp, "wb") as f:
            with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
                for name, raw, mtime in items:
                    when = time.localtime(max(mtime, 315619200))[:6]            # a zip can't say earlier than 1980
                    z.writestr(zipfile.ZipInfo(name, when), raw, zipfile.ZIP_DEFLATED)
                    files[name] = [_sha(raw), round(mtime, 3)]
                info = {"format": 1, **head, "counts": _count(files), "files": files,
                        "mark": _sha("".join(f"{n} {s}\n" for n, (s, _) in sorted(files.items())).encode())}
                z.writestr("backup.json", json.dumps(info, indent=1, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())
        with zipfile.ZipFile(tmp) as z:
            bad = z.testzip()
        if bad:
            raise OSError(f"{bad} couldn't be read back")
        _replace(tmp, path)
        return info
    finally:
        tmp.unlink(missing_ok=True)


def _free_name(now: datetime) -> Path:
    for n in ("", *(f" {k}" for k in range(2, 60))):
        p = FOLDER / f"Chronos {now:%Y-%m-%d %H%M}{n}.zip"
        if not p.exists():
            return p
    raise BackupError("There are too many backups from this minute.")


def make(vault: str | Path, why: str = "asked", now: datetime | None = None) -> Backup | None:
    """Everything as it is now. None if it's a daily one and nothing has
    changed since the newest."""
    now, vault = now or datetime.now().astimezone(), Path(vault)
    left: list[str] = []

    def items():
        for name, what in _contents(vault):
            mtime = now.timestamp()
            if isinstance(what, Path):
                try:
                    st = what.stat()
                    if st.st_size > MOST_BYTES:
                        left.append(name)
                        continue
                    mtime, what = st.st_mtime, _bytes(what)
                except FileNotFoundError:
                    continue
                except OSError as e:
                    log(f"[backup] couldn't read a file to back up: {type(e).__name__}")
                    left.append(name)
                    continue
            if what is not None:
                yield name, what, mtime
    with _lock:
        FOLDER.mkdir(parents=True, exist_ok=True)
        before = here()
        path = _free_name(now)
        try:
            _write(path, items(), {"made": now.isoformat(timespec="seconds"), "why": why, "left": left})
        except OSError as e:
            full = shutil.disk_usage(FOLDER).free < 100 * 2**20
            raise BackupError("I couldn't make a backup: " + ("the disk is full." if full else f"{type(e).__name__}.")) from e
        new = look_in(path)
        if new is None:
            path.unlink(missing_ok=True)
            raise BackupError("I couldn't make a backup: it couldn't be read back.")
        if why == "daily" and before and before[0].mark == new.mark:
            path.unlink(missing_ok=True)
            return None
        had = next((b for b in before if b.why != "before"), None)
        if had and had.counts.get("memory", 0) >= 10 and new.counts.get("memory", 0) < had.counts["memory"] / 2:
            _note(shrunk={"t": now.timestamp(), "name": had.name, "had": had.counts["memory"], "has": new.counts.get("memory", 0)})
        log(f"[backup] made one ({why}): {sum(new.counts.values())} files, {_size(new.size)}"
            + (f"; {len(left)} left out" if left else ""))
        return new


def _size(n: int) -> str:
    return f"{n / 2**20:.1f} MB" if n >= 2**20 else f"{max(1, round(n / 1024))} KB"


# ---- the ones there are ---------------------------------------------------------------------
_known: dict[str, tuple] = {}


def look_in(path: Path) -> Backup | None:
    """What a backup says about itself, or None if it isn't one that can be
    read."""
    try:
        st = path.stat()
        key = (st.st_mtime_ns, st.st_size)
        if _known.get(str(path), (None,))[0] == key:
            return _known[str(path)][1]
        b = None
        try:
            with zipfile.ZipFile(path) as z:
                d = json.loads(z.read("backup.json"))
                sizes = {i.filename: i.file_size for i in z.infolist()}
            if d.get("format") == 1 and sum(sizes.values()) <= MOST_IN_ALL:
                files = {str(n): [str(v[0]), float(v[1])] for n, v in d["files"].items() if _part(str(n)) and n in sizes}
                made = datetime.fromisoformat(d["made"])
                b = Backup(path, made if made.tzinfo else made.astimezone(), str(d.get("why")), _count(files), files,
                           [str(x) for x in d.get("left") or []], st.st_size, str(d.get("mark") or ""))
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, zipfile.BadZipFile, EOFError, RuntimeError, NotImplementedError):
            pass
        _known[str(path)] = (key, b)
        return b
    except OSError:
        return None


def _order(b: Backup):
    return b.made, len(b.name), b.name                  # "... 0900 2.zip" is after "... 0900.zip"


def _in(folder: Path) -> list[Backup]:
    try:
        found = [look_in(p) for p in folder.glob("Chronos *.zip")]
    except OSError:
        return []
    return sorted((b for b in found if b), key=_order, reverse=True)


def here() -> list[Backup]:
    return _in(FOLDER)


def every(folder: str = "") -> list[tuple[Backup, str]]:
    """(backup, "here" or "there") newest first. One that's in both places is
    listed once."""
    mine = here()
    have = {b.mark for b in mine}
    there = [b for b in _in(Path(folder)) if b.mark not in have] if folder else []
    return sorted([(b, "here") for b in mine] + [(b, "there") for b in there], key=lambda x: _order(x[0]), reverse=True)


def find(name: str, folder: str = "") -> Backup:
    for b, _ in every(folder):
        if b.name == name:
            return b
    raise BackupError("That backup isn't there any more.")


# ---- keeping them, here and in your folder ---------------------------------------------------
def record() -> dict:
    try:
        d = json.loads(RECORD.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _note(**changes) -> dict:
    with _lock:
        d = {**record(), **changes}
        RECORD.parent.mkdir(parents=True, exist_ok=True)
        tmp = RECORD.with_suffix(".tmp")
        _write_through(tmp, json.dumps(d, indent=1))
        _replace(tmp, RECORD)
        return d


def tidy(now: datetime | None = None) -> None:
    """The ones past their time go. The newest always stays, and so does the
    last one from before most of your notes went (`shrunk`)."""
    now = now or datetime.now().astimezone()
    with _lock:
        have = here()
        keep = {b.name for b in have[:1]}
        shrunk = record().get("shrunk") or {}
        if now.timestamp() - float(shrunk.get("t") or 0) < 90 * 86400:
            keep.add(shrunk.get("name"))
        for why, n in (("asked", ASKED), ("before", BEFORE)):
            keep |= {b.name for b in [b for b in have if b.why == why][:n]}
        days: dict = {}
        for b in have:
            if b.why == "daily":
                days.setdefault(b.made.astimezone(now.tzinfo).date(), b.name)
        keep |= {days[d] for d in sorted(days, reverse=True)[:DAILY]}
        weeks: dict = {}
        for d in sorted(days, reverse=True)[DAILY:]:
            weeks.setdefault(d.isocalendar()[:2], days[d])
        keep |= {weeks[w] for w in sorted(weeks, reverse=True)[:WEEKLY]}
        for b in have:
            if b.name not in keep:
                b.path.unlink(missing_ok=True)
        for p in FOLDER.glob("making-*.tmp"):                   # left by one that was cut short
            if time.time() - p.stat().st_mtime > 3600:
                p.unlink(missing_ok=True)


def copy(folder: str) -> str:
    """The same ones in `folder`, and what's wrong if that can't be done.
    Only copies made from here are replaced or tidied away there: on a new PC
    this folder may hold the only ones you have."""
    with _lock:
        rec = record()
        copied: dict = deepcopy(rec.get("copied")) if isinstance(rec.get("copied"), dict) else {}
        mine = {b.name: b for b in here()}
        trouble = ""
        for where in dict.fromkeys([*([folder] if folder else []), *copied]):
            done, there = copied.setdefault(where, {}), Path(where)
            if not there.is_dir():
                if where == folder:
                    trouble = f"{where} isn't there. If it's on another drive, is that plugged in?"
                continue
            try:
                for name, was in list(done.items()):
                    if name in mine and was.get("mark") != mine[name].mark or name not in mine and (where == folder or was.get("dirty")):
                        (there / name).unlink(missing_ok=True)
                        del done[name]
                        if name in mine and where != folder:             # a folder you've left: only put right
                            _copy_one(mine[name], there, done)
                for name, b in mine.items() if where == folder else []:
                    if name not in done or not (there / name).exists():
                        _copy_one(b, there, done)
            except OSError as e:
                if where == folder:
                    trouble = f"I couldn't write to {where} ({type(e).__name__}). Is it full, or write-protected?"
        copied = {k: v for k, v in copied.items() if v or k == folder}
        if copied != rec.get("copied"):
            _note(copied=copied)
        return trouble


def _copy_one(b: Backup, there: Path, done: dict) -> None:
    to = there / b.name
    if b.name not in done and to.exists():                      # another PC's, with the same name
        return
    tmp = there / f"{b.name}.part"
    try:
        shutil.copyfile(b.path, tmp)
        os.replace(tmp, to)
    finally:
        tmp.unlink(missing_ok=True)
    done[b.name] = {"mark": b.mark}


def tick(vault: str | Path, folder: str = "", now: datetime | None = None) -> None:
    """At a quiet moment: today's, if it isn't made yet, and the copies."""
    now = now or datetime.now().astimezone()
    with _lock:
        rec, t = record(), now.timestamp()
        if str(rec.get("day")) != now.date().isoformat():
            if 0 <= t - float(rec.get("tried") or 0) < TRY_AGAIN_S:
                return
            try:
                make(vault, "daily", now)
                rec = _note(day=now.date().isoformat(), ok=t, tried=t, why="")
            except BackupError as e:
                log(f"[backup] {e}")
                _note(tried=t, why=str(e))
                return
            tidy(now)
        trouble = copy(folder)
        if trouble != (rec.get("trouble") or ""):
            _note(trouble=trouble, since=t)
            if trouble:
                log("[backup] couldn't copy to the backup folder")


def now_please(vault: str | Path, folder: str = "", now: datetime | None = None) -> str:
    """You asked for one."""
    b = make(vault, "asked", now)
    tidy(now)
    trouble = copy(folder)
    _note(trouble=trouble, ok=b.made.timestamp(), why="")
    return (f"Backed up: {_said(b)}." + (f" But not in your folder: {trouble}" if trouble else f" There's a copy in {folder} too." if folder else "")
            + (f" Left out, too big or in use: {len(b.left)}." if b.left else ""))


def _said(b: Backup) -> str:
    c = b.counts
    return f"{c['memory']} note{'s' * (c['memory'] != 1)} and what goes with them, {_size(b.size)}"


def waiting(now: float) -> list:
    """For the heads-ups: no backup for days, your folder can't be reached for
    two weeks, or most of the notes gone since the last one."""
    from chronos.health import Trouble
    rec, out, week = record(), [], int(now // (7 * 86400))
    s = rec.get("shrunk") or {}
    if s and now - float(s["t"]) < 7 * 86400 and look_in(FOLDER / str(s["name"])):
        out.append(Trouble(f"backup:shrunk:{s['name']}", "updates",
                           f"Your notes went from {s['had']} to {s['has']} since the last backup. If that wasn't you, the one from before is "
                           "kept: Health, Backup, Put something back.", f"Notes went from {s['had']} to {s['has']}", until=now + 7 * 86400))
    if rec.get("why") and now - float(rec.get("ok") or 0) > LATE_S:
        out.append(Trouble(f"backup:late:{week}", "updates", f"There hasn't been a backup for days. {rec['why']}", "No backup for days",
                           until=now + 7 * 86400))
    elif rec.get("trouble") and now - float(rec.get("since") or now) > 14 * 86400:
        out.append(Trouble(f"backup:folder:{week}", "updates", f"Backups haven't been copied to your folder for two weeks. {rec['trouble']}",
                           "Backups aren't being copied", until=now + 7 * 86400))
    return out


# ---- putting back ---------------------------------------------------------------------------
@dataclass
class Plan:
    """What would come back: notes [(name, "missing" or "different")], things
    [(store, entry, how to say it)], days [(day, lines)], settings {key: value},
    who [names]."""
    notes: list = field(default_factory=list)
    things: list = field(default_factory=list)
    days: list = field(default_factory=list)
    settings: dict = field(default_factory=dict)
    who: list = field(default_factory=list)


def _entries(raw: bytes) -> list[dict]:
    try:
        return [d for d in json.loads(raw.decode("utf-8-sig"))["items"] if isinstance(d, dict)]
    except (ValueError, KeyError, TypeError):
        return []


def compare(b: Backup, vault: str | Path, stores: tuple, now: datetime, cfg: dict) -> Plan:
    """stores: the reminder, routine and list stores."""
    from chronos import lists as L
    from chronos.reminders import Reminder
    from chronos.routines import Routine, describe_trigger
    vault, plan = Path(vault), Plan()
    try:
        with zipfile.ZipFile(b.path) as z:
            read = lambda n: z.read(n) if n in b.files else b""
            for name, (sha, _) in b.files.items():
                if name.startswith("vault/"):
                    raw = _bytes(vault / name[6:])
                    if raw is None or _sha(raw) != sha:
                        plan.notes.append((name[6:], "missing" if raw is None else "different"))
            reminders, routines, lists = stores
            same = lambda r: (r.kind, r.text.lower(), r.repeat or r.wait_for.lower() or r.due_dt.timestamp())
            have = {same(r) for r in reminders.all()}
            for d in _entries(read("state/reminders.json")):
                try:
                    r = Reminder.load(d)
                    if r.kind in ("reminder", FOLLOW_UP) and (r.repeat or r.due_dt > now) \
                            and same(r) not in have:
                        plan.things.append(("reminder", r, f"the reminder \u201c{r.text}\u201d"))
                except (TypeError, ValueError, KeyError, AttributeError):
                    continue
            have = {r.name.lower() for r in routines.all()}
            for d in _entries(read("state/routines.json")):
                try:
                    r = Routine.load(d)
                    if r.name.lower() not in have and (r.trigger == "folder" or r.repeat or r.at_dt and r.at_dt > now):
                        plan.things.append(("routine", r, f"the routine \u201c{r.name}\u201d, {describe_trigger(r, now.tzinfo, now)}"
                                            + ("" if r.enabled else " (paused)")))
                except (TypeError, ValueError, KeyError, AttributeError):
                    continue
            have = {x["name"].lower(): {t["text"].lower() for t in x["things"]} for x in lists.all()}
            for d in _entries(read("state/lists.json")):
                try:
                    x = L.Lists._load_one(d)
                    gone = [t for t in x["things"] if t["text"].lower() not in have.get(x["name"].lower(), ())]
                    if gone or x["name"].lower() not in have:
                        plan.things.append(("list", dict(x, things=gone), f"{len(gone)} thing{'s' * (len(gone) != 1)} on the list \u201c{x['name']}\u201d"))
                except (TypeError, ValueError, KeyError, AttributeError):
                    continue
            for name in b.files:
                if _part(name) == "talk":
                    day = Path(name).stem
                    p = history.HIST_DIR / f"{day}.jsonl"
                    now_there = set(history.read_lines(p)) if p.exists() else set()
                    back = [x for x in read(name).decode("utf-8", "replace").split("\n") if x.strip() and x.strip() not in now_there
                            and x not in now_there and history._t(x) is not None]
                    if back:
                        plan.days.append((day, back))
            plan.settings = _changed(read("chronos.json"), cfg)
            for p in WHO:
                if p.name in b.files and (_bytes(p) or b"") != read(p.name):
                    plan.who.append(p.name)
    except (OSError, zipfile.BadZipFile, EOFError, RuntimeError) as e:
        raise BackupError("That backup is damaged, so nothing was put back.") from e
    return plan


def _changed(raw: bytes, cfg: dict) -> dict:
    from chronos import api, words
    try:
        data = json.loads(raw.decode("utf-8")) if raw else {}
    except ValueError:
        return {}
    out = {}
    for k, v in data.items() if isinstance(data, dict) else []:
        if k not in _yours():
            continue
        try:
            v = v[:200] if k in _WORDS and isinstance(v, str) else api.coerce(k, v)
        except api.ApiError:
            continue
        if v != (words.lines() if k == "words" else cfg.get(k)):
            out[k] = v
    return out


def put_back(b: Backup, parts, *, vault: str | Path, stores: tuple, now: datetime, cfg: dict, only=None, by: str = "app") -> dict:
    """What's chosen comes back. only: just these notes. Returns {"said",
    "settings": {key: value}, "did", "who"}: the caller applies the settings,
    since some take effect at once in the running app; "who": CLAUDE.md came
    back, which is read when Claude starts."""
    parts, vault = set(parts) & set(PARTS), Path(vault)
    if not parts:
        raise BackupError("Choose something to put back.")
    with _lock:
        plan = compare(b, vault, stores, now, cfg)
        with zipfile.ZipFile(b.path) as z:                  # all of it can be read, before anything is changed
            for name, (sha, _) in b.files.items():
                try:
                    fine = _sha(z.read(name)) == sha
                except (zipfile.BadZipFile, OSError, EOFError, RuntimeError, ValueError):
                    fine = False
                if not fine:
                    raise BackupError("That backup is damaged, so nothing was put back.")
            try:
                make(vault, "before", now)
            except BackupError as e:
                raise BackupError(f"Nothing was put back, because what's there now couldn't be kept first. {e}") from e
            did, trouble = [], []
            if "memory" in parts:
                did += _notes_back(z, b, [n for n, _ in plan.notes if only is None or n in only], vault, by, trouble)
                have = {json.dumps(e, sort_keys=True) for e in review.LOG._read()}
                try:
                    old = [json.loads(x) for x in z.read("state/learned.jsonl").decode("utf-8", "replace").split("\n") if x.strip()] \
                        if "state/learned.jsonl" in b.files and only is None else []
                    review.LOG.restore([e for e in old if isinstance(e, dict) and {"t", "note", "new"} <= set(e)
                                        and json.dumps(e, sort_keys=True) not in have])
                except (ValueError, OSError) as e:
                    log(f"[backup] couldn't put back how the notes were learned: {type(e).__name__}")
            if "day" in parts:
                did += _things_back(plan.things, stores, now, trouble, vault)
            if "talk" in parts and plan.days:
                for day, lines in plan.days:
                    history.restore(day, lines)
                did.append(f"{len(plan.days)} day{'s' * (len(plan.days) != 1)} of conversation")
            settings = {}
            if "settings" in parts:
                settings = plan.settings
                if settings:
                    did.append(f"{len(settings)} setting{'s' * (len(settings) != 1)}")
                for p in WHO:
                    if p.name in plan.who:
                        _save(p, z.read(p.name))
                        did.append(p.name)
        tidy(now)
        said = (f"Put back: {', '.join(did)}." if did else "There was nothing to put back: it's all as it was then.") \
            + (f" These couldn't be: {', '.join(trouble[:8])}{' and more' if len(trouble) > 8 else ''}." if trouble else "")
        activity.record("backup", event="put back", what=", ".join(did), made=b.made.isoformat(timespec="seconds"), by=by)
        log(f"[backup] put back {len(did)} kinds of things, {len(trouble)} couldn't be")
        return {"said": said, "settings": settings, "did": bool(did), "who": bool("settings" in parts and plan.who)}


def _save(p: Path, raw: bytes) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        _replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


def _notes_back(z, b: Backup, names: list[str], vault: Path, by: str, trouble: list) -> list[str]:
    n, root = 0, vault.resolve()
    for rel in names:
        p = vault / rel
        try:
            if root not in p.resolve().parents:                 # through a link that leads out of the vault
                raise OSError("outside")
            was = earlier.text_of(p) if p.suffix.lower() == ".md" else ""
            _save(p, z.read(f"vault/{rel}"))
            when = b.files[f"vault/{rel}"][1]
            os.utime(p, (when, when))
            if was:
                earlier.keep(vault, p, was, by="backup")
            n += 1
        except OSError as e:
            trouble.append(PurePosixPath(rel).name)
            log(f"[backup] couldn't put a note back: {type(e).__name__}")
    return [f"{n} note{'s' * (n != 1)}"] if n else []


def _things_back(things: list, stores: tuple, now: datetime, trouble: list, vault: Path) -> list[str]:
    reminders, routines, lists = stores
    n = {"reminder": 0, "routine": 0, "list": 0}
    for kind, x, said in things:
        try:
            if kind == "reminder":
                reminders.add(x.text, x.due_dt, x.repeat, now=now, kind=x.kind, origin=x.origin,
                              wait_for=x.wait_for, after=datetime.fromisoformat(x.after) if x.after else None)
            elif kind == "routine":
                r, _ = routines.add(name=x.name, instruction=x.instruction, template=x.template, when=x.at_dt, repeat=x.repeat,
                                    folder=x.folder, pattern=x.pattern, attended=x.attended, read_accounts=x.read_accounts,
                                    now=now, forbidden=[str(vault), str(STATE_DIR)])
                if not x.enabled:
                    routines.set_enabled(r.id, False, now)
            else:
                there = next((y for y in lists.all() if y["name"].lower() == x["name"].lower()), None)
                add = [t["text"] for t in x["things"]]
                y, _ = lists.change(x["name"], add=add, only=there["id"] if there else None, now=now, by="backup")
                done = {t["text"].lower() for t in x["things"] if t.get("done")}
                tick = [t["id"] for t in y["things"] if t["text"].lower() in done and not t["done"]]
                if tick:
                    lists.change("", tick=tick, only=y["id"], now=now, by="backup")
            n[kind] += 1
        except (ValueError, LookupError, OSError) as e:
            trouble.append(said + (f" ({e})" if isinstance(e, ValueError) else ""))
    return [f"{c} {k}{'s' * (c != 1)}" for k, c in n.items() if c]


# ---- forgetting ------------------------------------------------------------------------------
def clean(look, vault: str | Path) -> int:
    """What you've had forgotten goes from the backups as well (look: a
    forget.Look). A file that holds any of it is replaced by how it is now.
    Returns how many backups were changed; raises if one couldn't be."""
    vault, n = Path(vault), 0
    with _lock:
        now = {"state/learned.jsonl": _bytes(LEARNED)}

        def holds(name: str, raw: bytes) -> bool:
            if name.startswith("vault/") and look.hits(PurePosixPath(name).stem):
                return True
            if _part(name) == "memory" and PurePosixPath(name).suffix.lower() not in _TEXT:
                return False
            return any(_hit(name, x, look) for x in raw.decode("utf-8", "replace").split("\n") if x.strip())
        dirty = set()
        for b in here():
            new, changed = [], False
            with zipfile.ZipFile(b.path) as z:
                for name, (_, mtime) in b.files.items():
                    raw = z.read(name)
                    if name == "state/learned.jsonl" or _part(name) == "settings":
                        new.append((name, raw, mtime))
                        continue
                    if _part(name) == "day":
                        less = _without(raw, look)
                        changed |= less != raw
                        new.append((name, less, mtime))
                        continue
                    if holds(name, raw):
                        changed = True
                        if name not in now:
                            p = vault / name[6:] if name.startswith("vault/") else history.HIST_DIR / PurePosixPath(name).name
                            raw = _bytes(p)
                            now[name] = None if raw is None or name.startswith("vault/") and look.hits(PurePosixPath(name).stem) else \
                                "\n".join(x for x in raw.decode("utf-8", "replace").split("\n") if not _hit(name, x, look)).encode()
                        raw = now[name]
                        if raw is None:
                            continue
                    new.append((name, raw, mtime))
            if changed:
                new = [(k, now[k] or b"" if k == "state/learned.jsonl" else raw, m) for k, raw, m in new]
                _write(b.path, new, {"made": b.made.isoformat(timespec="seconds"), "why": b.why, "left": b.left})
                dirty.add(b.name)
                n += 1
        copied = record().get("copied") or {}
        if dirty and copied:
            for done in copied.values():
                for name in dirty & set(done):
                    done[name]["dirty"] = True
            _note(copied=copied)
            copy("")                                            # the copies that can be reached, now
        if n:
            log(f"[backup] took what was forgotten out of {n} backup{'s' * (n != 1)}")
        return n


def _hit(name: str, line: str, look) -> bool:
    if _part(name) == "talk":
        try:
            e = json.loads(line)
            return look.during(float(e.get("t") or 0)) or look.hits(f"{e.get('you')} {e.get('chronos')}") \
                or look.hits(str(e.get("you"))) or look.hits(str(e.get("chronos")))
        except (ValueError, AttributeError, TypeError):
            return True                                         # can't be read, so can't be vouched for
    return look.hits(line)


def _without(raw: bytes, look) -> bytes:
    """Reminders, routines or lists, less the ones that say it."""
    try:
        d = json.loads(raw.decode("utf-8-sig"))
        keep = [x for x in d["items"] if not look.hits(json.dumps(x, ensure_ascii=False))]
        for x in d["items"]:                                    # a list keeps its other things
            if x not in keep and isinstance(x.get("things"), list) and not look.hits(str(x.get("name"))):
                keep.append(dict(x, things=[t for t in x["things"] if not look.hits(str(t.get("text")))]))
        less = {**d, "items": keep, **({"gone": [x for x in d["gone"] if not look.hits(json.dumps(x, ensure_ascii=False))]} if d.get("gone") else {})}
        return raw if less == d else json.dumps(less, indent=2).encode()
    except (ValueError, KeyError, TypeError, AttributeError):
        return raw


# ---- for the pages -----------------------------------------------------------------------------
def shown(b: Backup, where: str, now: datetime) -> dict:
    return {"name": b.name, "made": b.made.timestamp(), "when": clock.spoken_when(b.made.astimezone(now.tzinfo), now), "why": b.why,
            "counts": b.counts, "size": _size(b.size), "where": where, "left": b.left[:20]}


def page(folder: str, now: datetime) -> dict:
    rec = record()
    return {"backups": [shown(b, w, now) for b, w in every(folder)], "folder": folder, "ok": rec.get("ok"),
            "trouble": rec.get("why") or rec.get("trouble") or ""}


def in_words(folder: str, now: datetime) -> str:
    """For Claude, when you ask."""
    have, rec = every(folder), record()
    if not have:
        return "No backup yet: the first is made at the next quiet moment." + (f" {rec['why']}" if rec.get("why") else "")
    b = have[0][0]
    checked = f" Nothing had changed when I last looked, {clock.spoken_when(datetime.fromtimestamp(float(rec['ok']), now.tzinfo), now)}." \
        if rec.get("ok") and float(rec["ok"]) - b.made.timestamp() > 86400 / 2 else ""
    return (f"The newest is from {clock.spoken_when(b.made.astimezone(now.tzinfo), now)}: {_said(b)}.{checked}"
            + (f" There are {len(have)}, back to {have[-1][0].made.day} {have[-1][0].made:%B}." if len(have) > 1 else "") + (f" They're also copied to {folder}." if folder and not rec.get("trouble") else "")
            + (f" {rec.get('why') or rec.get('trouble')}" if rec.get("why") or rec.get("trouble") else "")
            + " Putting something back is for them to do: Health page, Backup, Put something back.")


def check_folder(value: str) -> str:
    """A folder of yours to copy to: "" for none. Made if it isn't there yet."""
    from chronos.risk import inside
    v = str(value or "").strip().strip('"')
    if not v:
        return ""
    p = Path(os.path.expandvars(os.path.expanduser(v)))
    if not p.is_absolute():
        raise ValueError("the whole address of a folder, like E:\\Chronos backups")
    if inside(p, ROOT) or inside(p, STATE_DIR):
        raise ValueError("a folder outside my own, so it's still there if this one goes")
    try:
        p.mkdir(parents=True, exist_ok=True)
        test = p / f".chronos-{os.getpid()}"
        test.write_text("x")
        test.unlink()
    except OSError:
        raise ValueError("I can't write there; is the drive plugged in, and not write-protected?") from None
    return str(p)
