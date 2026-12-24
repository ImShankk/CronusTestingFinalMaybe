"""Files between this PC and your phone, over your own private connection.

To the phone: Chronos keeps a short list of files it was asked to put there
(state/shared.json: where each one is, not a copy). A paired phone can fetch
those, and nothing else, for a week.

From the phone: a file goes into Downloads under its own name, never over one
that's there, and only once all of it has arrived.
"""
from __future__ import annotations

import mimetypes
import os
import re
import secrets
import shutil
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from chronos.files import FilesError, _path, _size
from chronos.reminders import LockedJson

KEEP_S = 7 * 86400
KEEP_N = 40
LARGEST = 500_000_000              # to the phone, in bytes: its browser holds all of it before you can save it
BIGGEST = 2_000_000_000            # from the phone, in bytes
ROOM = 500_000_000                 # what has to stay free on the disk
# what the phone may show in its own page; anything else only ever comes as a file to save
_SEEN = {"image/jpeg", "image/png", "image/gif", "image/webp", "image/heic", "application/pdf", "video/mp4", "video/quicktime",
         "audio/mpeg", "audio/mp4", "text/plain"}


def kind_of(name: str) -> str:
    if name.lower().endswith((".heic", ".heif")):
        return "image/heic"
    t = mimetypes.guess_type(name)[0] or ""
    return t if t in _SEEN else "application/octet-stream"


@dataclass
class Given:
    file: BinaryIO
    name: str
    size: int
    kind: str


class Shared(LockedJson):
    def put(self, path: str, now: float | None = None) -> dict:
        p, now = _path(path), now or time.time()
        if p.is_dir():
            raise FilesError(f"{p.name} is a folder. I can put files on the phone, one at a time.")
        if not p.is_file():
            raise FilesError(f"There's no file at {p}.")
        if p.stat().st_size > LARGEST:
            raise FilesError(f"{p.name} is {_size(p.stat().st_size)}. Up to {_size(LARGEST)} fits through the phone's app.")
        with self._locked():
            data = self._read()
            data["items"] = [d for d in data["items"] if now - d.get("t", 0) < KEEP_S and d.get("path") != str(p)][-(KEEP_N - 1):]
            item = {"id": data["next_id"], "path": str(p), "name": p.name, "size": p.stat().st_size, "t": now}
            data["next_id"] += 1
            data["items"].append(item)
            self._write(data)
        return self.public(item)

    @staticmethod
    def public(d: dict) -> dict:
        """What the phone hears about it: not where it is."""
        return {"id": d["id"], "name": d["name"], "size": d["size"], "said": _size(d["size"]), "kind": kind_of(d["name"]), "t": d["t"]}

    def _there(self, now: float) -> list[dict]:
        return [d for d in self._read()["items"] if isinstance(d.get("path"), str) and now - d.get("t", 0) < KEEP_S and os.path.isfile(d["path"])]

    def all(self, now: float | None = None) -> list[dict]:
        return [self.public(d) for d in reversed(self._there(now or time.time()))]

    def open(self, fid: int, now: float | None = None) -> Given | None:
        d = next((d for d in self._there(now or time.time()) if d["id"] == fid), None)
        if d is None:
            return None
        try:
            f = open(d["path"], "rb")
        except OSError:
            return None
        return Given(f, d["name"], os.fstat(f.fileno()).st_size, kind_of(d["name"]))


def part_of(header: str, size: int) -> tuple[int, int] | None:
    """"Range: bytes=100-" as (first, last), or None for all of it. Videos ask for pieces."""
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", (header or "").strip())
    if not m or not (m[1] or m[2]) or not size:
        return None
    if not m[1]:
        return max(0, size - int(m[2])), size - 1
    first, last = int(m[1]), min(int(m[2] or size - 1), size - 1)
    return (first, last) if first <= last else (size, size)          # (it doesn't have that piece)


# ---- from the phone ----------------------------------------------------------------------------

def safe_name(name: str) -> str:
    """Its own name, without anything that would put it elsewhere or hide what it is."""
    name = unicodedata.normalize("NFC", str(name or "")).replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c for c in name if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn") and c not in '<>:"|?*')
    stem, ext = os.path.splitext(" ".join(name.split()).strip(" ."))
    if re.fullmatch(r"(?i)con|prn|aux|nul|com\d|lpt\d", stem.split(".")[0].strip()):
        stem = "_" + stem
    return (stem[:120].rstrip(" .") or "From the phone") + ext[:16]


_naming = threading.Lock()          # two called image.jpg may arrive together


def _free_name(folder: Path, name: str) -> Path:
    stem, ext = os.path.splitext(name)
    n, p = 1, folder / name
    while os.path.lexists(p):
        n += 1
        p = folder / f"{stem} ({n}){ext}"
    return p


def receive(source, size: int, name: str, folder: Path) -> Path:
    """Read this many bytes into a file there. FilesError if it can't be."""
    if size <= 0:
        raise FilesError("That file is empty.")
    if size > BIGGEST:
        raise FilesError(f"That's more than {_size(BIGGEST)}, the most the phone can send.")
    if not folder.is_dir():
        raise FilesError(f"There's no {folder.name} folder on the PC to put it in.")
    if shutil.disk_usage(folder).free - size < ROOM:
        raise FilesError("There isn't enough room for it on the PC's disk.")
    for old in folder.glob(".chronos-*.part"):              # one that was cut off by a crash
        try:
            if time.time() - old.stat().st_mtime > 86400:
                old.unlink()
        except OSError:                                     # (another that's just arriving, and got its name)
            pass
    part = folder / f".chronos-{secrets.token_hex(6)}.part"
    try:
        with open(part, "xb") as f:
            left = size
            while left:
                block = source.read(min(left, 1 << 20))
                if not block:
                    raise FilesError("The connection broke off before all of it arrived. Send it again.")
                f.write(block)
                left -= len(block)
        for _ in range(20):
            try:
                with _naming:
                    to = _free_name(folder, safe_name(name))
                    part.rename(to)
                return to
            except FileExistsError:                         # somebody was quicker with that name
                continue
        raise FilesError("I couldn't find a free name for it.")
    except OSError as e:
        raise FilesError(f"The PC couldn't save it ({e.strerror or type(e).__name__}).") from None
    finally:
        part.unlink(missing_ok=True)
