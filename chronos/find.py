"""Finding files on this PC: by name, kind, when they last changed, and what's in them.

Names, sizes and dates come from looking through your own folders, as they are
at this moment: Desktop, Documents, Downloads and the like (wherever Windows
says they are, OneDrive included), then the rest of your user folder. Hidden
and system folders, programs' own data and places that hold keys or passwords
are passed over, and it stops after a few seconds and says so.

What's inside files is asked of Windows' own search index, which already reads
Word files, PDFs and the like for the Start menu. If it's off, only names count.
"""
from __future__ import annotations

import collections
import ctypes
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

from chronos import config, risk
from chronos.files import FilesError, _hidden, _is_link, _path, _size
from chronos.log import log

LONGEST_S = 7.0             # of looking through folders
INDEX_S = 7.0               # ...and of waiting for Windows' index
SHOWN = 25
KINDS = {
    "pdf": "pdf", "document": "pdf doc docx odt rtf txt md pages wpd tex", "spreadsheet": "xls xlsx xlsm csv ods numbers tsv",
    "presentation": "ppt pptx odp key", "picture": "jpg jpeg png gif webp heic heif bmp tif tiff svg psd raw cr2 nef dng ai",
    "video": "mp4 mov mkv avi webm m4v wmv", "music": "mp3 wav flac m4a aac ogg opus wma aiff", "archive": "zip rar 7z tar gz iso",
    "program": "exe msi msix bat ps1 appx",
}
_SKIP = {"appdata", "node_modules", "site-packages", "__pycache__", "venv", "env", "$recycle.bin", "windows", "program files",
         "program files (x86)", "programdata", "dist-packages", "miniconda3", "anaconda3"}
_KNOWN = {"Downloads": "374DE290-123F-4565-9164-39C4925E467B", "Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
          "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7", "Pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
          "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC", "Music": "4BD8D571-6D19-48D3-BE97-422220080E43"}


def _known(guid: str) -> Path | None:
    """Where Windows keeps one of your folders: Documents may well be in OneDrive or on D:."""
    try:
        raw = (ctypes.c_ubyte * 16)()
        ole, shell = ctypes.windll.ole32, ctypes.windll.shell32
        ole.CLSIDFromString(ctypes.c_wchar_p("{" + guid + "}"), ctypes.byref(raw))
        out = ctypes.c_wchar_p()
        shell.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)]
        if shell.SHGetKnownFolderPath(ctypes.byref(raw), 0, None, ctypes.byref(out)) != 0:
            return None
        path = Path(out.value)
        ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole.CoTaskMemFree(out)
        return path
    except (OSError, AttributeError, TypeError, ValueError):
        return None


def places() -> list[Path]:
    """Your own folders, the likeliest first, and your user folder last."""
    home = risk._home()
    out = [(_known(g) if sys.platform == "win32" else None) or home / n for n, g in _KNOWN.items()]
    out += [Path(os.environ[k]) for k in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer") if os.environ.get(k)]
    seen, kept = set(), []
    for p in [*out, home]:
        if (k := os.path.normcase(p)) not in seen and p.is_dir():
            seen.add(k)
            kept.append(p)
    return kept


def downloads() -> Path:
    return (_known(_KNOWN["Downloads"]) if sys.platform == "win32" else None) or risk._home() / "Downloads"


def _fold(s: str) -> str:
    s = "".join(c for c in unicodedata.normalize("NFKD", s.casefold()) if not unicodedata.combining(c))
    return " ".join(re.findall(r"[^\W_]+", s))


def _tokens(words: str) -> list[str]:
    """What has to be in the name. "invoices" finds "Invoice March"."""
    out = [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in _fold(words).split()]
    return list(dict.fromkeys(out))


def _endings(kind: str) -> set[str] | None:
    k = kind.strip().lower().lstrip("*.")
    if not k or k in ("any", "file"):
        return None
    k = k[:-1] if len(k) > 4 and k.endswith("s") else k          # photos, pdfs, songs
    k = {"photo": "picture", "image": "picture", "song": "music", "audio": "music", "word": "document", "excel": "spreadsheet",
         "powerpoint": "presentation", "slide": "presentation", "app": "program"}.get(k, k)
    if k in KINDS:
        return {"." + e for e in KINDS[k].split()}
    if re.fullmatch(r"[a-z0-9]{1,8}", k):
        return {"." + k}
    raise FilesError(f"I don't know the kind \u201c{kind}\u201d. Use {', '.join(KINDS)}, folder, or an ending like psd.")


def _day(text: str, what: str) -> date | None:
    if not str(text or "").strip():
        return None
    try:
        return datetime.fromisoformat(str(text).strip()).date()
    except ValueError:
        raise FilesError(f"{what} has to be a date like 2026-10-23.") from None


def _changed(st) -> float:
    """When it changed, or arrived here if that's later: a photo copied over keeps its old date."""
    return max(st.st_mtime, st.st_ctime if sys.platform == "win32" else 0)


def _walk(roots: list[Path], until: float, private: list[str]):
    """(path, name, its folder's names from the root, is a folder, size, changed), nearest first. Ends with None if
    time ran out. Names of files that look like passwords or keys go to `private` instead."""
    no = {f(p) for p in [*risk._private_dirs(), config.ROOT / "state"] for f in (risk._norm, os.path.normcase)}
    seen = set()
    todo = collections.deque((r, r.name) for r in roots)
    first = {os.path.normcase(r) for r in roots}
    while todo:
        folder, inside = todo.popleft()
        k = os.path.normcase(folder)
        if k in seen:
            continue
        seen.add(k)
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            if time.monotonic() > until:
                yield None
                return
            try:
                st = e.stat(follow_symlinks=False)
                if _hidden(Path(e.path), st) or _is_link(st):
                    continue
                is_dir = e.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if e.name.casefold() in _SKIP or os.path.normcase(e.path) in no:
                    continue
                if os.path.normcase(e.path) not in first:
                    todo.append((Path(e.path), f"{inside} {e.name}"))
            elif risk._PRIVATE_NAMES.match(e.name):
                private.append(e.name)
                continue
            yield e.path, e.name, inside, is_dir, st.st_size, _changed(st)


_SCRIPT = (
    "$ErrorActionPreference = 'Stop'; [Console]::OutputEncoding = [Text.Encoding]::UTF8; "
    "$c = New-Object System.Data.OleDb.OleDbConnection \"Provider=Search.CollatorDSO;Extended Properties='Application=Windows';\"; "
    "$c.Open(); $q = $c.CreateCommand(); $q.CommandText = $env:CHRONOS_QUERY; $r = $q.ExecuteReader(); "
    "while ($r.Read()) { [Console]::Out.WriteLine([string]$r.GetValue(0)) }")


def _query(tokens: list[str], endings: set[str] | None, since: date | None, until: date | None, folder: Path | None) -> str:
    """Nothing but letters and digits of the words gets into it (_fold), and a folder only without quotes."""
    where = [f"SCOPE='file:{str(folder).replace(chr(92), '/') if folder else ''}'",
             "CONTAINS(*, '" + " AND ".join(f'"{t}*"' for t in tokens) + "')"]
    if endings:
        where.append("(" + " OR ".join(f"System.FileExtension = '{e}'" for e in sorted(endings)) + ")")
    if since:
        where.append(f"System.DateModified >= '{since}'")
    if until:
        where.append(f"System.DateModified < '{until + timedelta(days=1)}'")
    return f"SELECT TOP 60 System.ItemPathDisplay FROM SystemIndex WHERE {' AND '.join(where)} ORDER BY System.DateModified DESC"


def _indexed(query: str, timeout: float = INDEX_S) -> list[str] | None:
    """What Windows' index says, or None if it can't be asked."""
    if sys.platform != "win32":
        return None
    ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    try:
        r = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command", _SCRIPT], capture_output=True, timeout=timeout,
                           env=dict(os.environ, CHRONOS_QUERY=query), stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as e:
        log(f"[files] Windows' search index didn't answer: {type(e).__name__}")
        return None
    if r.returncode != 0:
        log("[files] Windows' search index can't be asked; is Windows Search running?")
        return None
    return [x for x in r.stdout.decode("utf-8", "replace").splitlines() if x.strip()]


def _may_show(path: Path, roots: list[Path]) -> bool:
    """One that the index found: held to the same rules as the ones found by looking, from the same places."""
    start = max((len(r.parts) for r in roots if risk.inside(path, r)), default=1)
    parts = [p.casefold() for p in path.parts[start:]]
    return not (risk._private(path) or risk.inside(path, config.ROOT / "state") or any(p in _SKIP or p.startswith(".") for p in parts))


def _row(path: str, size: int, changed: float, is_dir: bool = False) -> str:
    return f"{path} | {'folder' if is_dir else _size(size)} | {datetime.fromtimestamp(changed):%d %b %Y}"


def find(words: str = "", kind: str = "", changed_after: str = "", changed_before: str = "", folder: str = "",
         contents: bool = True) -> str:
    tokens, since, until = _tokens(words), _day(changed_after, "changed_after"), _day(changed_before, "changed_before")
    folders_only = kind.strip().lower() in ("folder", "folders")
    endings = None if folders_only else _endings(kind)
    if not (tokens or endings or since or until or folders_only):
        raise FilesError("Say something about it: a word from its name, what kind, or when it changed.")
    here = _path(folder) if folder.strip() else None
    if here is not None and not here.is_dir():
        raise FilesError(f"There's no folder at {here}.")
    inside: list = [[]]
    asker = None
    if contents and tokens and not folders_only and not (here and "'" in str(here)):
        asker = threading.Thread(target=lambda: inside.__setitem__(0, _indexed(_query(tokens, endings, since, until, here))), daemon=True)
        asker.start()
    began, whole, roots = time.monotonic(), True, [here] if here else places()
    full, near, private = [], [], []
    for x in _walk(roots, began + LONGEST_S, private):
        if x is None:
            whole = False
            break
        path, name, folders, is_dir, size, changed = x
        if is_dir != folders_only and (folders_only or not is_dir or endings or since or until):
            continue
        day = date.fromtimestamp(changed)
        if endings and os.path.splitext(name)[1].lower() not in endings or since and day < since or until and day > until:
            continue
        n, f = _fold(name), _fold(folders)
        named = sum(t in n for t in tokens)
        around = sum(t in f and t not in n for t in tokens)
        row = (named, around, changed, path, size, is_dir)
        if named + around == len(tokens) and (named or not tokens):
            full.append(row)
        elif named or around:
            near.append(row)
    full.sort(key=lambda r: (-r[0], -r[2]))
    near.sort(key=lambda r: (-r[0], -r[2]))
    lines, shown = [], full[:SHOWN]
    if full:
        lines.append(f"{len(full)} found, best first" + (f" (the first {SHOWN})" if len(full) > SHOWN else "") + ":")
        lines += [_row(p, s, c, d) for _, _, c, p, s, d in shown]
    if asker:
        asker.join(max(0.1, INDEX_S - (time.monotonic() - began)))
        have, held = {os.path.normcase(r[3]) for r in full}, []
        for p in inside[0] or []:
            try:
                if os.path.normcase(p) not in have and _may_show(Path(p), roots) and (st := os.stat(p)) and not os.path.isdir(p):
                    held.append(_row(p, st.st_size, _changed(st)))
            except OSError:
                continue
        if held:
            lines += ["", "The words are in these:", *held[:15]]
        elif inside[0] is None or asker.is_alive():
            lines += ["", "(Only names were searched: Windows' search index, which knows what's inside files, didn't answer.)"]
    if not any(" | " in x for x in lines):
        lines[:0] = ["No file like that by name" + (" or by what's in it." if asker and inside[0] is not None and not asker.is_alive() else ".")]
        if near:
            lines += ["", "Closest, with some of the words:", *(_row(p, s, c, d) for _, _, c, p, s, d in near[:8])]
    if tokens and any(all(t in _fold(n) for t in tokens) for n in private):
        lines += ["", "There is something by that name, left out on purpose because it looks like it holds passwords or keys. "
                      "Tell them so, and that they can open it themselves."]
    where = [str(here)] if here else ["Desktop, Documents, Downloads, Pictures, Music, Videos, OneDrive and the rest of the user folder"]
    lines += ["", f"Looked in {where[0]}" + ("." if whole else f", but not all of it: it stopped after {LONGEST_S:.0f} seconds. Name a folder to look further there.")]
    return "\n".join(lines)
