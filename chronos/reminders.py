"""Reminders: the part of Chronos that keeps time when you aren't.

A small JSON file (state/reminders.json) shared by two processes: the MCP
tool server writes it when the agent sets a reminder, and the voice engine
reads it every couple of seconds and speaks whatever is due. Every write is
read-modify-replace under a lock file, so the two never clobber each other.

Repeats: daily, hourly, weekdays, weekly:mon,fri, monthly:15 (a month without
that day uses its last), yearly:03-14, every:30m, every:2h, every:3d, every:2w.
Anything counted in days keeps its time on the clock when the clocks change;
hours and minutes are real ones.

A follow-up is a reminder Chronos sets itself, to check in on something you
said you'd do; it waits until you're at the computer. Routines (routines.py)
share the same file locking.
"""
from __future__ import annotations

import calendar
import json
import os
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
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
    if s in ("daily", "hourly", "weekdays", "monthly", "yearly"):
        return s
    if s == "weekends":
        return "weekly:saturday,sunday"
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
    m = re.fullmatch(r"monthly:(\d{1,2}|last)", s)
    if m and (m.group(1) == "last" or 1 <= int(m.group(1)) <= 31):
        return f"monthly:{31 if m.group(1) == 'last' else int(m.group(1))}"
    m = re.fullmatch(r"yearly:(\d{1,2})-(\d{1,2})", s)
    if m and 1 <= int(m.group(1)) <= 12 and 1 <= int(m.group(2)) <= calendar.monthrange(2024, int(m.group(1)))[1]:
        return f"yearly:{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    m = re.fullmatch(r"every:(\d{1,4})(m|h|d|w)", s)
    if m and int(m.group(1)) > 0:
        n, unit = int(m.group(1)), m.group(2)
        if unit == "m" and n < 5:
            raise RecurrenceError("shortest repeat is every 5 minutes")
        if unit in "dw":
            n, unit = n * (7 if unit == "w" else 1), "d"
            if n > MAX_DAYS:
                raise RecurrenceError("that's too long to count in days; use yearly")
            return "daily" if n == 1 else f"every:{n}d"
        return f"every:{n}{unit}"
    raise RecurrenceError(f"unsupported repeat {spec!r}; use daily, hourly, weekdays, weekly:monday,friday, monthly, "
                          f"yearly, every:30m, every:3d or every:2w")


MAX_DAYS = 750


def pinned(recurrence: str | None, due: datetime) -> str | None:
    """"monthly" and "yearly" mean the day it's first due: written into the
    repeat, so the 31st doesn't become the 28th after one February."""
    rec = parse_recurrence(recurrence)
    return (f"monthly:{due.day}" if rec == "monthly" else f"yearly:{due.month:02d}-{due.day:02d}" if rec == "yearly" else rec)


def by_the_clock(recurrence: str | None) -> bool:
    """At one time of day, on certain days, as opposed to every so many hours."""
    rec = parse_recurrence(recurrence)
    return bool(rec) and rec != "hourly" and not (rec.startswith("every:") and rec[-1] in "mh")


def _falls_on(rec: str, day: date, first: date) -> bool:
    if rec == "daily":
        return True
    if rec == "weekdays":
        return day.weekday() < 5
    kind, _, v = rec.partition(":")
    if kind == "weekly":
        return _DAYS[day.weekday()] in v.split(",")
    if kind == "every":
        return (day - first).days % int(v[:-1]) == 0
    month, _, on = v.rpartition("-")
    return (not month or day.month == int(month)) and \
        day.day == min(int(on), calendar.monthrange(day.year, day.month)[1])


def _clock_time(prev: datetime, tz) -> datetime:
    """The date and time on the clock it was set for. It's stored with that
    day's offset, which is an hour out once the clocks have changed, so what's
    written counts, unless you've since moved to another time zone."""
    here, written = prev.astimezone(tz).replace(tzinfo=None), prev.replace(tzinfo=None)
    return written if abs(written - here) <= timedelta(hours=1) else here


def next_after(recurrence: str, prev_due: datetime, after: datetime) -> datetime:
    """Next occurrence strictly after `after` (and after prev_due, for
    anything counted in days), in `after`'s time zone."""
    rec = pinned(recurrence, prev_due)
    if rec is None:
        raise RecurrenceError("it doesn't repeat")
    if not by_the_clock(rec):
        n, unit = (1, "h") if rec == "hourly" else (int(rec[6:-1]), rec[-1])
        step = timedelta(minutes=n) if unit == "m" else timedelta(hours=n)
        nxt = prev_due.astimezone(timezone.utc)
        if nxt <= after:
            nxt += (int((after - nxt) / step) + 1) * step
        return nxt.astimezone(after.tzinfo)
    was = _clock_time(prev_due, after.tzinfo)
    day = max(was.date() + timedelta(days=1), after.date())
    for _ in range(9 * 366):                                # 29 February can be eight years off
        if _falls_on(rec, day, was.date()):
            nxt = datetime.combine(day, was.time(), after.tzinfo)
            if nxt.astimezone(timezone.utc) > after:
                return nxt
        day += timedelta(days=1)
    raise RecurrenceError("no next occurrence")


def soonest(recurrence: str, at: datetime, after: datetime) -> datetime:
    """The first time strictly after `after` that belongs to the same row of
    times as `at`, which may be further on in it."""
    rec = pinned(recurrence, at)
    if rec is None or not by_the_clock(rec):
        return at
    there = _clock_time(at, after.tzinfo)
    day = after.date()
    while day < there.date():
        if _falls_on(rec, day, there.date()):
            t = datetime.combine(day, there.time(), after.tzinfo)
            if t.astimezone(timezone.utc) > after:
                return t
        day += timedelta(days=1)
    return at


def first_time(recurrence: str | None, at: datetime, now: datetime) -> datetime:
    """When something repeating first happens. A time that has passed, or a
    day the repeat skips ("weekdays", set up on a Saturday), moves on to the
    next one that counts."""
    rec = pinned(recurrence, at)
    if not rec:
        return at
    if at <= now - timedelta(seconds=5):
        return next_after(rec, at, now)
    if by_the_clock(rec) and not _falls_on(rec, at.date(), at.date()):
        return next_after(rec, at, at)
    return at


def describe_repeat(repeat: str | None) -> str:
    rec = parse_recurrence(repeat)
    if not rec:
        return "once"
    if rec in ("daily", "hourly", "weekdays", "monthly", "yearly"):
        return {"daily": "every day", "hourly": "every hour", "weekdays": "on weekdays", "monthly": "every month",
                "yearly": "every year"}[rec]
    kind, _, v = rec.partition(":")
    if kind == "weekly":
        days = [d.capitalize() for d in v.split(",")]
        return "every " + (days[0] if len(days) == 1 else ", ".join(days[:-1]) + " and " + days[-1])
    if kind == "monthly":
        n = int(v)
        nth = f"{n}{'th' if 11 <= n <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
        return ("on the last day of every month" if n == 31 else
                f"on the {nth} of every month" + (" (or its last day)" if n > 28 else ""))
    if kind == "yearly":
        return f"every year on {calendar.month_name[int(v[:2])]} {int(v[3:])}"
    n, word = int(v[:-1]), {"m": "minute", "h": "hour", "d": "day"}[v[-1]]
    if word == "day" and n % 7 == 0:
        n, word = n // 7, "week"
    return f"every {word}" if n == 1 else f"every {n} {word}s"


FOLLOW_UP = "follow_up"
TIMER = "timer"
FOCUS = "focus"                 # quiet until then; there's one at most
KINDS = ("reminder", FOLLOW_UP, TIMER, FOCUS)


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
    # "timer": rings to the second, and again if you say nothing.
    # "focus": quiet time; when it's due, it's over.
    kind: str = "reminder"
    # where it was asked for: "phone" (the phone app) or "" (the PC). A
    # reminder set from the phone rings on the phone; device is which one.
    origin: str = ""
    device: int | None = None
    length: int = 0           # a timer or quiet time: how many seconds it was set for
    # waits for something to happen (waiting.py): "back" or "app:NAME"; then
    # due is when it stops waiting. after: it doesn't count before this time.
    # ready: you've left, or that window isn't in front, so it can begin.
    wait_for: str = ""
    after: str = ""
    ready: bool = False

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
        if r.after and datetime.fromisoformat(r.after).tzinfo is None:
            raise ValueError("not a reminder")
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


def _iso(at: datetime, kind: str) -> str:
    """Timers to the thousandth: cut to whole seconds they'd ring early."""
    return at.isoformat(timespec="milliseconds" if kind == TIMER else "seconds")


class ReminderStore(LockedJson):
    def all(self) -> list[Reminder]:
        items = [self._good(Reminder.load, r) for r in self._read()["items"]]
        return sorted((r for r in items if r), key=lambda r: r.due_dt)

    def add(self, text: str, due: datetime, repeat: str | None = None,
            now: datetime | None = None, kind: str = "reminder",
            origin: str = "", device: int | None = None, length: int = 0,
            wait_for: str = "", after: datetime | None = None) -> tuple[Reminder, bool]:
        """Returns (reminder, created). Asking twice for the same thing updates
        nothing and creates nothing: a model that wrongly thinks a call failed
        can't double-book you."""
        text = " ".join((text or "").split())
        if not text:
            raise ValueError("a reminder needs some text")
        if due.tzinfo is None:
            raise ValueError("due time must be timezone-aware")
        now = now or datetime.now(due.tzinfo)
        repeat = pinned(repeat, due)
        due = first_time(repeat, due, now)
        if due <= now - timedelta(seconds=5):
            raise ValueError("that time has already passed")
        with self._locked():
            data = self._read()
            if kind == FOCUS:
                data["items"] = [d for d in data["items"] if d.get("kind") != FOCUS]
            for r in (self._good(Reminder.load, d) for d in data["items"]):
                if r and r.text.lower() == text.lower() and r.repeat == repeat and (r.kind == TIMER) == (kind == TIMER) \
                        and r.wait_for.lower() == wait_for.lower() \
                        and (wait_for or abs((r.due_dt - due).total_seconds()) < (5 if kind == TIMER else 60)):
                    return r, False
            rem = Reminder(id=data["next_id"], text=text,
                           due=_iso(due, kind), repeat=repeat,
                           created=now.isoformat(timespec="seconds"),
                           kind=kind if kind in KINDS else "reminder", length=int(length),
                           origin="phone" if origin == "phone" else "",
                           device=device if origin == "phone" else None,
                           wait_for=wait_for, after=after.isoformat(timespec="seconds") if after else "")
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

    def mark(self, ready: set[int], happened: set[int], now: datetime) -> None:
        """What some were waiting for can begin now, or has happened: those are due."""
        with self._locked():
            data = self._read()
            for d in data["items"]:
                if d.get("id") in happened and d.get("wait_for"):
                    d.update(due=now.isoformat(timespec="seconds"), wait_for="", after="", ready=False)
                elif d.get("id") in ready:
                    d["ready"] = True
            self._write(data)

    def change(self, rid: int, *, now: datetime, text: str | None = None, due: datetime | None = None,
               repeat: str | None = None, skip: bool = False, later: int = 0) -> Reminder | None:
        """Change one in place. `repeat`: None leaves it, "once" stops it
        repeating. `skip`: leave out the next time of a repeating one.
        `later`: this many seconds after what it was (or before, if less than 0)."""
        with self._locked():
            data = self._read()
            for i, d in enumerate(data["items"]):
                r = self._good(Reminder.load, d) if d.get("id") == rid else None
                if r is None:
                    continue
                if text is not None:
                    r.text = " ".join(text.split())
                    if not r.text:
                        raise ValueError("a reminder needs some text")
                if r.wait_for:
                    if later or repeat is not None:
                        raise ValueError("it waits for something to happen, once; give it a time first")
                    if due is not None:
                        r.wait_for, r.after, r.ready = "", "", False
                if later:
                    due = (r.due_dt.astimezone(timezone.utc) + timedelta(seconds=later)).astimezone(now.tzinfo)
                    r.length += later if r.length else 0
                if due is not None or repeat is not None:
                    at = due or _clock_time(r.due_dt, now.tzinfo).replace(tzinfo=now.tzinfo)
                    kept = r.repeat
                    if kept and due is not None and kept.partition(":")[0] in ("monthly", "yearly"):
                        kept = kept.partition(":")[0]        # moved to another day: that's its day now
                    r.repeat = pinned(kept if repeat is None else repeat, at)
                    at = first_time(r.repeat, at, now)
                    if at <= now - timedelta(seconds=5):
                        raise ValueError("that time has already passed")
                    r.due = _iso(at, r.kind)
                if skip:
                    if not r.repeat:
                        raise ValueError("it only happens once, so there's no next time to skip to; cancel it instead")
                    r.due = next_after(r.repeat, r.due_dt, max(now, r.due_dt.astimezone(now.tzinfo))).isoformat(
                        timespec="seconds")
                data["items"][i] = asdict(r)
                self._write(data)
                return r
        return None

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
