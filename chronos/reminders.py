"""Reminders: the part of Chronos that keeps time when you aren't.

A small JSON file (state/reminders.json) shared by two processes: the MCP
tool server writes it when the agent sets a reminder, and the voice engine
reads it every couple of seconds and speaks whatever is due. Every write is
read-modify-replace under a lock file, so the two never clobber each other.

Recurrence (carried over from Cronus): daily, hourly, weekdays,
weekly:mon,fri, every:30m, every:2h.

A follow-up is a reminder Chronos sets itself, to check in on something you
said you'd do; it waits until you're at the computer. Routines (routines.py)
share the same file locking.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from chronos.log import log

_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class RecurrenceError(ValueError):
    pass


def parse_recurrence(spec: str | None) -> str | None:
    if not spec:
        return None
    s = spec.strip().lower().replace(" ", "")
    if s in ("", "none", "once", "no"):
        return None
    if s in ("daily", "hourly", "weekdays"):
        return s
    if s in ("weekly",):
        raise RecurrenceError("weekly needs days, e.g. weekly:monday,friday")
    if s.startswith("weekly:"):
        days = []
        for d in s.split(":", 1)[1].split(","):
            match = [full for full in _DAYS if full.startswith(d[:3])] if len(d) >= 3 else []
            if not match:
                raise RecurrenceError(f"unknown weekday {d!r}")
            if match[0] not in days:
                days.append(match[0])
        return "weekly:" + ",".join(sorted(days, key=_DAYS.index))
    m = re.fullmatch(r"every:(\d+)(m|h)", s)
    if m and int(m.group(1)) > 0:
        if m.group(2) == "m" and int(m.group(1)) < 5:
            raise RecurrenceError("shortest repeat is every 5 minutes")
        return f"every:{int(m.group(1))}{m.group(2)}"
    raise RecurrenceError(f"unsupported repeat {spec!r}; use daily, hourly, "
                          f"weekdays, weekly:monday,friday, or every:30m")


def next_after(recurrence: str, prev_due: datetime, after: datetime) -> datetime:
    """Next occurrence strictly after `after`, keeping prev_due's clock time."""
    rec = parse_recurrence(recurrence)
    if rec == "hourly":
        step = timedelta(hours=1)
    elif rec and rec.startswith("every:"):
        n, unit = int(rec[6:-1]), rec[-1]
        step = timedelta(minutes=n) if unit == "m" else timedelta(hours=n)
    else:
        step = None
    if step:
        nxt = prev_due
        if nxt <= after:
            k = int((after - nxt) / step) + 1
            nxt = nxt + k * step
        return nxt
    allowed = (set(range(7)) if rec == "daily" else set(range(5)) if rec == "weekdays"
               else {_DAYS.index(d) for d in rec.split(":", 1)[1].split(",")})
    nxt = prev_due
    for _ in range(400):
        nxt = nxt + timedelta(days=1)
        if nxt > after and nxt.weekday() in allowed:
            return nxt
    raise RecurrenceError("no next occurrence")


FOLLOW_UP = "follow_up"


@dataclass
class Reminder:
    id: int
    text: str
    due: str                  # ISO 8601 with offset
    repeat: str | None = None
    created: str = ""
    # "reminder": you asked for it; spoken on time, whatever you're doing.
    # "follow_up": Chronos set it to check in on something you said you'd
    # do; held until you're at the computer.
    kind: str = "reminder"
    # where it was asked for: "phone" (the phone app) or "" (the PC). A
    # reminder set from the phone rings on the phone; device is which one.
    origin: str = ""
    device: int | None = None

    @property
    def due_dt(self) -> datetime:
        return datetime.fromisoformat(self.due)

    @staticmethod
    def load(d: dict) -> "Reminder":
        known = {k: v for k, v in d.items() if k in Reminder.__dataclass_fields__}
        r = Reminder(**known)
        if not isinstance(r.id, int) or not isinstance(r.text, str) or r.due_dt.tzinfo is None:
            raise ValueError("not a reminder")
        parse_recurrence(r.repeat)
        return r


class Unreadable(OSError):
    """The file is there but can't be read just now. Never the same as empty:
    treating it as empty is how a list gets overwritten with nothing."""


def _write_through(path: Path, text: str) -> None:
    """Write a file and wait until it's really on the disk, so a power cut
    leaves either the old file or the new one."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())


def _replace(tmp: Path, path: Path) -> None:
    for attempt in range(25):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            # Windows refuses to replace a file another process is
            # reading at this instant (the voice line polls it)
            if attempt == 24:
                raise
            time.sleep(0.02)


class LockedJson:
    """A small JSON file shared by two processes (the voice engine and the
    MCP tool server): every change is read-modify-replace under a lock file.

    Every write also keeps a second copy (reminders.bak). If the file is ever
    damaged, it's put aside (reminders.damaged.json) and the copy takes its
    place; restored() then says so, once."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lockfile = self.path.with_suffix(".lock")
        self._backup = self.path.with_suffix(".bak")
        self._holding = threading.local()

    def _empty(self) -> dict:
        return {"next_id": 1, "items": []}

    @contextmanager
    def _locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.time() + 5
        while True:
            try:
                fd = os.open(self._lockfile, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                break
            except (FileExistsError, PermissionError):
                # Windows says "access denied", not "exists", while the
                # previous holder's delete is still pending: also just busy
                try:   # a lock older than 30s belongs to a dead process
                    if time.time() - self._lockfile.stat().st_mtime > 30:
                        os.remove(self._lockfile)
                        continue
                except OSError:
                    pass
                if time.time() > deadline:
                    raise TimeoutError(f"{self.path.stem} store is busy")
                time.sleep(0.02)
        self._holding.yes = True
        try:
            yield
        finally:
            self._holding.yes = False
            try:
                os.remove(self._lockfile)
            except OSError:
                pass

    def _load(self, path: Path) -> dict | None:
        """The file's contents, or None if they're damaged. A file that isn't
        there is an empty list; one that can't be read raises."""
        for attempt in range(20):
            try:
                raw = path.read_bytes()
                break
            except FileNotFoundError:
                return self._empty()
            except OSError as e:              # mid-replace on Windows, or a virus scan
                if attempt == 19:
                    raise Unreadable(f"can't read {path.name}: {e}") from e
                time.sleep(0.05)
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except ValueError:
            return None
        if not isinstance(data, dict) or not isinstance(data.get("items"), list) \
                or not all(isinstance(r, dict) for r in data["items"]):
            return None
        if not isinstance(data.get("next_id"), int):
            data["next_id"] = max([r["id"] for r in data["items"] if isinstance(r.get("id"), int)], default=0) + 1
        return data

    def _read(self) -> dict:
        data = self._load(self.path)
        if data is not None:
            return data
        if getattr(self._holding, "yes", False):
            return self._mend()
        with self._locked():
            return self._mend()

    def _mend(self) -> dict:
        """Called with the lock held, on a damaged file."""
        time.sleep(0.2)                       # someone may be saving it by hand, halfway through
        data = self._load(self.path)
        if data is not None:
            return data
        aside = self.path.with_name(self.path.stem + ".damaged.json")
        aside.write_bytes(self.path.read_bytes())      # if this fails, nothing is overwritten
        saved = self._load(self._backup) if self._backup.exists() else None
        data = saved if saved is not None else self._empty()
        data["restored"] = {"t": time.time(), "from_backup": saved is not None}
        self._write(data)
        log(f"[store] {self.path.name} was damaged; " + ("restored it from its backup copy" if saved is not None
            else "there was no backup copy, so it starts empty") + f" (the damaged file is {aside.name})")
        return data

    def restored(self) -> dict | None:
        """If the file was damaged and mended since anyone last asked:
        {"t", "from_backup"}. Tells once."""
        if "restored" not in self._read():
            return None
        with self._locked():
            data = self._read()
            note = data.pop("restored", None)
            if note is not None:
                self._write(data)
            return note

    def back_up(self) -> None:
        """Make the second copy if there isn't one yet (a file from before
        Chronos kept them)."""
        try:
            if self.path.exists() and not self._backup.exists():
                with self._locked():
                    self._write(self._read())
        except OSError as e:
            log(f"[store] couldn't back up {self.path.name}: {e!r}")

    def _write(self, data: dict) -> None:
        text = json.dumps(data, indent=2)
        tmp = self.path.with_suffix(".tmp")
        _write_through(tmp, text)
        _replace(tmp, self.path)
        try:
            _write_through(tmp, text)
            _replace(tmp, self._backup)
        except OSError as e:                  # the real one is saved; the copy can wait
            log(f"[store] couldn't back up {self.path.name}: {e!r}")

    def _good(self, load, r: dict):
        """One entry, or None if it makes no sense (edited by hand, say). It's
        skipped, not deleted, and never stops the others."""
        try:
            return load(r)
        except (TypeError, ValueError, KeyError, AttributeError) as e:
            key = (self.path.name, repr(r)[:200])
            if key not in _GRUMBLED:
                _GRUMBLED.add(key)
                log(f"[store] skipping an entry in {self.path.name} that makes no sense: {e!r}")
            return None


_GRUMBLED: set = set()


class ReminderStore(LockedJson):
    def all(self) -> list[Reminder]:
        items = [self._good(Reminder.load, r) for r in self._read()["items"]]
        return sorted((r for r in items if r), key=lambda r: r.due_dt)

    def add(self, text: str, due: datetime, repeat: str | None = None,
            now: datetime | None = None, kind: str = "reminder",
            origin: str = "", device: int | None = None) -> tuple[Reminder, bool]:
        """Returns (reminder, created). Asking twice for the same thing updates
        nothing and creates nothing: a model that wrongly thinks a call failed
        can't double-book you."""
        text = " ".join((text or "").split())
        if not text:
            raise ValueError("a reminder needs some text")
        if due.tzinfo is None:
            raise ValueError("due time must be timezone-aware")
        repeat = parse_recurrence(repeat)
        now = now or datetime.now(due.tzinfo)
        if due <= now - timedelta(seconds=5) and not repeat:
            raise ValueError("that time has already passed")
        with self._locked():
            data = self._read()
            for r in (self._good(Reminder.load, d) for d in data["items"]):
                if r and r.text.lower() == text.lower() and r.repeat == repeat \
                        and abs((r.due_dt - due).total_seconds()) < 60:
                    return r, False
            rem = Reminder(id=data["next_id"], text=text,
                           due=due.isoformat(timespec="seconds"), repeat=repeat,
                           created=now.isoformat(timespec="seconds"),
                           kind=FOLLOW_UP if kind == FOLLOW_UP else "reminder",
                           origin="phone" if origin == "phone" else "",
                           device=device if origin == "phone" else None)
            data["next_id"] += 1
            data["items"].append(asdict(rem))
            self._write(data)
            return rem, True

    def cancel(self, rid: int) -> Reminder | None:
        with self._locked():
            data = self._read()
            keep, gone = [], None
            for r in data["items"]:
                if r.get("id") == rid and gone is None and self._good(Reminder.load, r):
                    gone = Reminder.load(r)
                else:
                    keep.append(r)
            if gone:
                data["items"] = keep
                self._write(data)
            return gone

    def pop_due(self, now: datetime, hold_follow_ups: bool = False) -> list[tuple[Reminder, datetime]]:
        """Take everything due by `now`. One-shots are removed; repeating ones
        roll forward to their next future time (missed repeats fire once, not
        once per missed occurrence). Returns (reminder, when_it_was_due).
        hold_follow_ups leaves due follow-ups in place (you're away)."""
        def ready(d: dict) -> bool:
            r = self._good(Reminder.load, d)
            return bool(r and r.due_dt <= now and not (hold_follow_ups and r.kind == FOLLOW_UP))
        try:
            data = self._read()
            if not any(ready(r) for r in data["items"]):
                return []
            with self._locked():
                data = self._read()
                fired, keep = [], []
                for r in data["items"]:
                    if not ready(r):
                        keep.append(r)
                        continue
                    due = datetime.fromisoformat(r["due"])
                    fired.append((Reminder.load(r), due))
                    if r.get("repeat"):
                        r = dict(r, due=next_after(r["repeat"], due, now).isoformat(timespec="seconds"))
                        keep.append(r)
                data["items"] = keep
                self._write(data)
                return fired
        except TimeoutError:                 # the other process is busy with it: next time round
            return []
