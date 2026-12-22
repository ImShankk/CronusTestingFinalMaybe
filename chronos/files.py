"""Organising files: a plan you can see, one yes, and a way back.

plan() works out exactly which file would go where and changes nothing.
move() then does that list and only that list: nothing is overwritten,
nothing is deleted, and a file that has changed since the plan is left alone.
What's about to move is written down first (state/moves.json), so undo() can
put things back, even after a crash halfway through.
"""
from __future__ import annotations

import fnmatch
import os
import stat
import sys
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from chronos import risk
from chronos.config import ROOT, STATE_DIR
from chronos.reminders import LockedJson

MAX_FILES = 1000
KEEP_PLAN_S = 3 * 3600           # each file is checked again before it moves
KEEP_MOVES = 30
PARTIAL = (".crdownload", ".part", ".partial", ".tmp", ".download", ".opdownload")


class FilesError(Exception):
    """Something the person should hear about in plain words."""


# ---- what may be moved, and where ----------------------------------------------------------

def _path(text: str, base: Path | None = None) -> Path:
    s = os.path.expandvars(os.path.expanduser(str(text or "").strip().strip('"')))
    if not s:
        raise FilesError("Say which folder.")
    if risk._elsewhere(s):                          # before anything looks at it
        raise FilesError("I only organise files on this PC, not on another machine.")
    p = Path(s)
    if not p.is_absolute():
        if base is None:
            raise FilesError(f"I need the full path of the folder, not \u201c{text}\u201d.")
        p = base / p
    return Path(os.path.normpath(p))


def _holds(folder: Path) -> str:
    """What this folder has in it that must stay where it is."""
    if risk.inside(ROOT, folder):
        return "Chronos itself is in there"
    if any(risk.inside(d, folder) for d in [risk._home()] + [d for d in risk._system_dirs() if d.is_dir()]):
        return "Windows and your programs need it where it is"
    return ""


OFF_LIMITS = "it's a system, private or settings file, or Chronos's own"


def _guarded(p: Path, vault: str) -> str:
    """Why this folder or file can't be moved, or moved to. "" if it can."""
    if risk.inside(p, vault) or risk.inside(vault, p):
        return "it's part of Chronos's memory"
    return "" if risk.classify_path(str(p), vault).tier == risk.MEDIUM and not risk.inside(p, ROOT) else OFF_LIMITS


def _guarded_file(p: Path, vault: str, places: dict[Path, str]) -> str:
    """The same for a file, quickly: where it is only has to be judged once
    for each folder (`places`), and then its name."""
    if p.parent not in places:
        places[p.parent] = _guarded(p.parent / "a file.dat", vault)
    if places[p.parent]:
        return places[p.parent]
    if p.name.startswith("."):                     # ~/.claude.json is protected by its exact address
        return _guarded(p, vault)
    return OFF_LIMITS if risk._steers(p) or risk._SENSITIVE_NAMES.search(str(p)) or risk._PRIVATE_NAMES.match(p.name) else ""


_LIBRARIES = {"desktop", "documents", "downloads", "pictures", "music", "videos", "onedrive", "appdata", "favorites",
              "contacts", "links", "searches", "saved games"}


def _is_library(p: Path) -> bool:
    """Downloads, Documents and so on: what's inside can move, they can't."""
    return p.name.casefold() in _LIBRARIES and (p.parent == risk._home() or p.parent.name.casefold().startswith("onedrive"))


def _stat(p: Path):
    return os.stat(p, follow_symlinks=False)


def _hidden(p: Path, st) -> bool:
    return p.name.startswith((".", "~$")) or bool(getattr(st, "st_file_attributes", 0) & 0x6)     # hidden, system


def _is_link(st) -> bool:
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) in (0xA000000C, 0xA0000003)


def _folder(text: str, vault: str) -> Path:
    p = _path(text)
    if not p.is_dir():
        raise FilesError(f"There's no folder at {p}.")
    why = _holds(p) or _guarded(p, vault)
    if why:
        raise FilesError(f"I don't organise {p.name or p}: {why}.")
    return p


# ---- looking ------------------------------------------------------------------------------------

def _size(n: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" or n >= 10 else f"{n:.1f} {unit}"
        n /= 1000
    return ""


def list_folder(folder: str, pattern: str = "", limit: int = 400) -> str:
    """What's in a folder: names, sizes and dates, newest first."""
    p = _path(folder)
    if not p.is_dir():
        raise FilesError(f"There's no folder at {p}.")
    files, folders = [], []
    try:
        for e in os.scandir(p):
            if pattern and not fnmatch.fnmatch(e.name.casefold(), pattern.casefold()):
                continue
            try:
                st = e.stat(follow_symlinks=False)
                if _hidden(Path(e.path), st):
                    continue
                (folders if e.is_dir(follow_symlinks=False) else files).append((e.name, st.st_size, st.st_mtime))
            except OSError:
                continue
    except OSError as e:
        raise FilesError(f"Windows won't let me look in {p.name} ({e.strerror or e}).")
    kinds = Counter(os.path.splitext(n)[1].lower() or "no ending" for n, _, _ in files)
    lines = [f"{p}: {len(files)} files ({_size(sum(s for _, s, _ in files))}), {len(folders)} folders."
             + (f" By kind: {', '.join(f'{k} {c}' for k, c in kinds.most_common(12))}." if kinds else "")]
    lines += [f"[folder] {n}" for n, _, _ in sorted(folders)[:100]]
    files.sort(key=lambda f: -f[2])
    lines += [f"{n} | {_size(s)} | {datetime.fromtimestamp(t):%d %b %Y}" for n, s, t in files[:limit]]
    if len(files) > limit:
        lines.append(f"... and {len(files) - limit} older ones. Use a pattern like *.pdf to see just some.")
    return "\n".join(lines)


# ---- planning --------------------------------------------------------------------------------------

@dataclass
class Plan:
    id: int
    folder: Path
    title: str
    moves: list[tuple[Path, Path, int, int, bool]]           # from, to, size, changed (ns), is a folder
    skipped: list[tuple[str, str]] = field(default_factory=list)
    at: float = 0.0
    used: bool = False


_plans: dict[int, Plan] = {}
_lock = threading.Lock()                            # one plan, move or undo at a time
_made = 0


def _count(moves) -> str:
    dirs = sum(1 for m in moves if m[4])
    n = len(moves) - dirs
    parts = ([f"{n} file{'s' if n != 1 else ''}"] if n else []) + ([f"{dirs} folder{'s' if dirs != 1 else ''}"] if dirs else [])
    return " and ".join(parts) or "nothing"


def plan(folder: str, groups, title: str = "", vault: str = "") -> str:
    """Work out who goes where. Nothing is touched."""
    global _made
    base = _folder(folder, vault)
    if not isinstance(groups, list) or not groups or not all(isinstance(g, dict) for g in groups):
        raise FilesError("Say what goes where: a list of groups, each with files and a folder to put them in.")
    try:
        here = {e.name: Path(e.path) for e in os.scandir(base)}
    except OSError as e:
        raise FilesError(f"Windows won't let me look in {base.name} ({e.strerror or e}).")
    by_fold = {n.casefold(): p for n, p in here.items()}
    moves, skipped, taken, targets, places = [], [], set(), set(), {}

    def skip(name, why):
        skipped.append((name, why))

    for g in groups:
        names = g.get("files") or []
        names = [names] if isinstance(names, str) else [str(x) for x in names]
        rename = str(g.get("rename") or "").strip()
        if not names or not (g.get("to") or rename):
            raise FilesError("Each group needs files, and either a folder to put them in (to) or a new name (rename).")
        if rename and (len(names) != 1 or any(c in names[0] for c in "*?")):
            raise FilesError("A rename is for one file at a time.")
        to = _path(g["to"], base) if g.get("to") else base
        why = _guarded(to, vault) or ("another file has that name" if to.exists() and not to.is_dir() else "")
        if why:
            raise FilesError(f"I can't put anything in {to.name}: {why}.")
        for name in names:
            wild = any(c in name for c in "*?[") and name.casefold() not in by_fold
            if wild:
                found = sorted((p for n, p in here.items() if fnmatch.fnmatch(n.casefold(), name.casefold())),
                               key=lambda p: p.name.casefold())
            else:
                p = by_fold.get(name.casefold())
                if p is None and (not risk.inside(p := _path(name, base), base) or p == base):
                    skip(name, f"it isn't in {base.name}")
                    continue
                found = [p]
            for p in found:
                key = os.path.normcase(p)
                if key in taken:
                    continue
                try:
                    st = _stat(p)
                except OSError:
                    skip(p.name, "it isn't there")
                    continue
                folder_ = stat.S_ISDIR(st.st_mode)
                if wild and (folder_ or _hidden(p, st) or p.suffix.lower() in PARTIAL):
                    continue                        # a pattern means ordinary, finished files
                new = to / (rename or p.name)
                if rename and (os.path.basename(rename) != rename or rename in (".", "..") or
                               any(c in rename for c in '<>:"/\\|?*') or rename != rename.rstrip(" .")):
                    raise FilesError(f"\u201c{rename}\u201d can't be a file name.")
                why = ("it's a shortcut to somewhere else" if _is_link(st)
                       else "it's hidden" if _hidden(p, st)
                       else "it's still downloading" if p.suffix.lower() in PARTIAL
                       else "it's one of Windows' own folders" if folder_ and _is_library(p)
                       else (_holds(p) or _guarded(p, vault) or _guarded(new, vault) if folder_ else "")
                       or _guarded_file(p, vault, places) or _guarded_file(new, vault, places)
                       or ("a new name has to keep the same ending" if rename and new.suffix.lower() != p.suffix.lower() else "")
                       or ("it would go inside itself" if folder_ and risk.inside(new, p) else ""))
                if not why and os.path.normcase(new) == os.path.normcase(p) and new.name == p.name:
                    why = "it's already there"
                elif not why and (os.path.normcase(new) in targets or
                                  os.path.lexists(new) and os.path.normcase(new) != os.path.normcase(p)):
                    why = f"there's already a {new.name} in {new.parent.name}"
                if why:
                    skip(p.name, why)
                    continue
                taken.add(key)
                targets.add(os.path.normcase(new))
                moves.append((p, new, st.st_size, st.st_mtime_ns, folder_))
    if len(moves) > MAX_FILES:
        raise FilesError(f"That's {len(moves)} files, and I do at most {MAX_FILES} at a time. Start with some of them.")
    if not moves:
        why = "; ".join(f"{n}: {w}" for n, w in skipped[:8])
        raise FilesError("There's nothing to move" + (f" ({why})." if why else ": nothing matches."))
    with _lock:
        _made += 1
        got = Plan(_made, base, " ".join(str(title or "").split())[:80] or f"Tidy {base.name}", moves, skipped, time.monotonic())
        _plans[got.id] = got
        while len(_plans) > 10:
            _plans.pop(next(iter(_plans)))
    return (f"Plan {got.id}, \u201c{got.title}\u201d: {_count(moves)} would move. Nothing has been touched.\n{preview(got)}\n"
            f"If that's right, call move_files with plan {got.id}. The person sees this list and is asked once for all "
            f"of it, and it can be undone.")


def _where(p: Path, base: Path) -> str:
    return str(p.relative_to(base)) if p != base and p.is_relative_to(base) else p.name if p == base else str(p)


def preview(p: Plan, each: int = 12, skipped: int = 15) -> str:
    """The list, by where things go."""
    groups: dict[Path, list[str]] = {}
    for a, b, _, _, d in p.moves:
        name = a.name + ("\\" if d else "")
        groups.setdefault(b.parent, []).append(name if a.name == b.name else f"{name} (as {b.name})")
    lines = []
    for to, names in groups.items():
        new = "" if to.is_dir() else ", a new folder"
        lines.append(f"To {_where(to, p.folder)}{new} ({len(names)}): " + ", ".join(names[:each])
                     + (f", and {len(names) - each} more" if len(names) > each else ""))
    if p.skipped:
        lines.append("Staying put: " + "; ".join(f"{n} ({w})" for n, w in p.skipped[:skipped])
                     + (f"; and {len(p.skipped) - skipped} more" if len(p.skipped) > skipped else ""))
    return "\n".join(lines)


def _plan(pid, after: bool = False) -> Plan:
    try:
        p = _plans.get(int(pid))
    except (TypeError, ValueError):
        p = None
    if p is None or p.used and not after or time.monotonic() - p.at > KEEP_PLAN_S:
        raise FilesError("There's no such plan any more. Make it again with plan_files.")
    return p


def one_file(pid) -> bool:
    """Is this plan a single file, and not a whole folder?"""
    try:
        moves = _plan(pid, after=True).moves
        return len(moves) == 1 and not moves[0][4]
    except FilesError:
        return False


def check(ti: dict) -> str:
    """Why this plan can't be carried out, or ""."""
    try:
        _plan(ti.get("plan"))
        return ""
    except FilesError as e:
        return str(e)


def phrase(ti: dict, after: bool = False) -> tuple[str, str]:
    """(what to say, the whole list) for the question. `after`: it's been done."""
    try:
        p = _plan(ti.get("plan"), after)
    except FilesError:
        return "move some files", repr(ti)
    if len(p.moves) == 1:
        a, b, _, _, _ = p.moves[0]
        said = (f"rename {a.name} to {b.name}" if a.parent == b.parent else
                f"move {a.name} to {b.parent.name}" + (f", as {b.name}" if a.name != b.name else ""))
        return said, f"{a}\n-> {b}"
    to = list(dict.fromkeys(b.parent.name for _, b, _, _, _ in p.moves))
    into = to[0] if len(to) == 1 else ", ".join(to[:-1]) + " and " + to[-1] if len(to) <= 4 else f"{len(to)} folders"
    return f"move {_count(p.moves)} in {p.folder.name} into {into}", preview(p, each=60, skipped=40)[:12000]


# ---- moving, and moving back -------------------------------------------------------------------------

class MoveLog(LockedJson):
    """What was moved, newest last. Each entry's moves are
    [from, to, size, changed, how it went]: waiting, moved, back, or why not."""

    def all(self) -> list[dict]:
        return [d for d in self._read()["items"] if isinstance(d.get("moves"), list) and isinstance(d.get("id"), int)]

    def add(self, entry: dict) -> dict:
        with self._locked():
            data = self._read()
            entry["id"] = data["next_id"]
            data["next_id"] += 1
            data["items"] = data["items"][-(KEEP_MOVES - 1):] + [entry]
            self._write(data)
        return entry

    def save(self, entry: dict) -> None:
        with self._locked():
            data = self._read()
            data["items"] = [entry if d.get("id") == entry["id"] else d for d in data["items"]]
            self._write(data)


LOG = MoveLog(STATE_DIR / "moves.json")


def _shift(a: Path, b: Path) -> None:
    """Move one thing, never onto another."""
    if os.path.lexists(b) and os.path.normcase(a) != os.path.normcase(b):
        raise FilesError("something with that name is there now")
    try:
        os.rename(a, b)
        return
    except OSError as e:
        other_drive = getattr(e, "winerror", None) == 17 or e.errno == 18
        if not other_drive:
            raise FilesError("it's open in another program" if isinstance(e, PermissionError) else e.strerror or str(e))
    if a.is_dir():
        raise FilesError("a whole folder can't be moved to another drive")
    size = _stat(a).st_size
    if sys.platform == "win32":
        import ctypes
        move = ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW
        move.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
        # copies it with everything Windows notes about it (such as "this came
        # from the internet"), then removes the first one; never replaces
        if not move(str(a), str(b), 0x2 | 0x8):
            raise FilesError(ctypes.FormatError(ctypes.get_last_error()).strip().rstrip("."))
    else:
        import filecmp
        import shutil
        shutil.copy2(a, b)
        if not filecmp.cmp(a, b, shallow=False):
            os.unlink(b)
            raise FilesError("the copy didn't match")
        os.unlink(a)
    if _stat(b).st_size != size:
        raise FilesError("the moved file is a different size; check it")


def _new_folders(moves) -> list[str]:
    """Folders that will have to be made, outermost first."""
    out: dict[str, None] = {}
    for _, b, _, _, _ in moves:
        need, p = [], b.parent
        while not p.exists() and p != p.parent:
            need.append(str(p))
            p = p.parent
        out.update(dict.fromkeys(reversed(need)))
    return list(out)


def move(pid, stop=lambda: False) -> str:
    with _lock:
        p = _plan(pid)
        entry = LOG.add({"title": p.title, "folder": str(p.folder), "t": time.time(), "state": "moving",
                         "made": _new_folders(p.moves),
                         "moves": [[str(a), str(b), s, m, "waiting"] for a, b, s, m, _ in p.moves]})
        p.used = True                               # done once; a second try needs a fresh plan
        for row in entry["moves"]:
            a, b = Path(row[0]), Path(row[1])
            if stop():
                row[4] = "stopped before this one"
                continue
            try:
                st = _stat(a)
                if (st.st_size, st.st_mtime_ns) != (row[2], row[3]) and not stat.S_ISDIR(st.st_mode):
                    raise FilesError("it changed since the plan")
                b.parent.mkdir(parents=True, exist_ok=True)
                _shift(a, b)
                row[4] = "moved" if os.path.lexists(b) else "it didn't arrive"
            except FileNotFoundError:
                row[4] = "it isn't there any more"
            except (FilesError, OSError) as e:
                row[4] = str(e)
        ok = [r for r in entry["moves"] if r[4] == "moved"]
        entry["state"] = "moved" if ok else "nothing moved"
        if not ok:
            _tidy(entry)
        LOG.save(entry)
    left = [r for r in entry["moves"] if r[4] != "moved"]
    said = f"Moved {len(ok)} of {len(entry['moves'])}." if left else f"Moved all {len(ok)}." if len(ok) > 1 else "Moved it."
    if left:
        said += " Not moved: " + "; ".join(f"{Path(r[0]).name} ({r[4]})" for r in left[:12]) + (
            f"; and {len(left) - 12} more." if len(left) > 12 else ".")
    return said + (f" It's move {entry['id']}: undo_files puts it all back, and so does Undo on the Activity page."
                   if ok else "")


def _tidy(entry: dict) -> None:
    """Remove the folders this made, if they're empty again."""
    left = []
    for d in reversed(entry.get("made") or []):
        try:
            os.rmdir(d)                             # only ever removes an empty folder
        except FileNotFoundError:
            pass
        except OSError:
            left.append(d)
    entry["made"] = left[::-1]


def _can_go_back(row) -> bool:
    if row[4] == "moved" or row[4].startswith("still there: "):
        return True
    if row[4] != "waiting":
        return False
    try:                                            # cut off halfway: is it the same file, in the new place?
        st = _stat(Path(row[1]))
        return not os.path.lexists(row[0]) and (stat.S_ISDIR(st.st_mode) or (st.st_size, st.st_mtime_ns) == (row[2], row[3]))
    except OSError:
        return False


def undoable(entry: dict) -> int:
    return sum(1 for r in entry["moves"] if _can_go_back(r))


def _entry(mid=None) -> dict:
    items = LOG.all()
    if mid:
        got = next((d for d in items if d["id"] == int(mid)), None)
        if got is None:
            raise FilesError(f"I have no record of a move {mid}.")
    else:
        got = next((d for d in reversed(items) if undoable(d)), None)
    if got is None or not undoable(got):
        raise FilesError("There's nothing to put back." if not mid else "That one has already been put back.")
    return got


def undo_check(ti: dict) -> str:
    try:
        _entry(ti.get("move"))
        return ""
    except (FilesError, ValueError) as e:
        return str(e)


def undo_phrase(ti: dict, after: bool = False) -> tuple[str, str]:
    try:
        if after:
            raise FilesError
        d = _entry(ti.get("move"))
    except (FilesError, ValueError):
        return "put files back where they were", repr(ti)
    n = undoable(d)
    return (f"put {n} thing{'s' if n != 1 else ''} back where {'they were' if n != 1 else 'it was'}, from \u201c{d['title']}\u201d",
            "\n".join(f"{r[1]}\n-> {r[0]}" for r in d["moves"] if _can_go_back(r))[:12000])


def undo(mid=None) -> str:
    with _lock:
        d = _entry(mid)
        back, stuck = 0, []
        for r in reversed(d["moves"]):
            if not _can_go_back(r):
                continue
            a, b = Path(r[0]), Path(r[1])
            try:
                if not os.path.lexists(b):
                    raise FilesError(f"it isn't in {b.parent.name} any more")
                a.parent.mkdir(parents=True, exist_ok=True)
                _shift(b, a)
                r[4], back = "back", back + 1
            except (FilesError, OSError) as e:
                r[4] = f"still there: {e}"
                stuck.append((b.name, str(e)))
        _tidy(d)
        d["state"] = "undone" if not stuck else "partly undone"
        LOG.save(d)
    said = f"Put {back} back where {'they were' if back != 1 else 'it was'}."
    if stuck:
        said += " Couldn't: " + "; ".join(f"{n} ({w})" for n, w in stuck[:12]) + "."
    return said


def recent(n: int = 10) -> list[dict]:
    """For the Activity page: newest first."""
    out = []
    for d in reversed(LOG.all()[-n:]):
        can = undoable(d)
        moved = [r for r in d["moves"] if r[4] != "waiting" or _can_go_back(r)]
        out.append({"id": d["id"], "title": str(d.get("title") or ""), "folder": Path(d.get("folder") or ".").name,
                    "t": d.get("t") or 0, "n": sum(1 for r in d["moves"] if r[4] in ("moved", "back") or can and _can_go_back(r)),
                    "can_undo": can, "state": "cut off halfway" if d.get("state") == "moving" else d.get("state") or "",
                    "moves": [[Path(r[0]).name + ("" if Path(r[0]).name == Path(r[1]).name else f" (as {Path(r[1]).name})"),
                               _where(Path(r[1]).parent, Path(d.get("folder") or ".")), r[4]] for r in moved[:500]]})
    return out
