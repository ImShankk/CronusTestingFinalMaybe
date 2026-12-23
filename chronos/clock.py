"""Time, the one thing Chronos must never get wrong.

Windows ships no timezone database, so zoneinfo needs the tzdata package.
If the configured zone can't load (or none is set) we go by the machine's
own clock rather than guessing a city.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone, tzinfo

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None


class _ThisPC(tzinfo):
    """The machine's own zone, as it is on the day in question: a shift after
    the clocks change is an hour off if today's offset is used for it."""

    def _at(self, dt: datetime) -> time.struct_time:
        try:
            return time.localtime(time.mktime((dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second, 0, 0, -1)))
        except (OverflowError, ValueError, OSError):         # before 1970, or absurdly far off
            return time.localtime()

    def utcoffset(self, dt):
        return timedelta(seconds=self._at(dt or datetime.now()).tm_gmtoff)

    def dst(self, dt):
        return timedelta(hours=1 if self._at(dt or datetime.now()).tm_isdst > 0 else 0)

    def tzname(self, dt):
        return self._at(dt or datetime.now()).tm_zone

    def fromutc(self, dt):
        utc = dt.replace(tzinfo=timezone.utc)
        try:
            off = time.localtime(utc.timestamp()).tm_gmtoff
        except (OverflowError, ValueError, OSError):
            off = time.localtime().tm_gmtoff
        return (utc.replace(tzinfo=None) + timedelta(seconds=off)).replace(tzinfo=self)


def zone(name: str | None) -> tzinfo:
    if name and ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return _ThisPC()


def known(name: str) -> bool:
    """Is this the name of a time zone? (Blank is: this PC's own.)"""
    if not name or ZoneInfo is None:
        return True
    try:
        ZoneInfo(name)
        return True
    except Exception:
        return False


def now(tz: tzinfo) -> datetime:
    return datetime.now(tz)


def part_of_day(dt: datetime) -> str:
    h = dt.hour
    if 5 <= h < 12:
        return "morning"
    if 12 <= h < 17:
        return "afternoon"
    return "evening"


def spoken_time(dt: datetime) -> str:
    """'4:05 PM' -> what a person would say: 'five past four in the afternoon'
    is charming but slow; TTS reads '4:05 PM' well, so keep it compact."""
    h = dt.hour % 12 or 12
    suffix = "AM" if dt.hour < 12 else "PM"
    return f"{h}:{dt.minute:02d} {suffix}" if dt.minute else f"{h} {suffix}"


def spoken_when(dt: datetime, ref: datetime) -> str:
    """'today at 5:30 PM', 'tomorrow at 9 AM', 'Friday at 9 AM', 'Nov 3 at 9 AM'."""
    day = (dt.date() - ref.date()).days
    t = spoken_time(dt)
    if day == 0:
        return f"today at {t}"
    if day == 1:
        return f"tomorrow at {t}"
    if 1 < day < 7:
        return f"{dt.strftime('%A')} at {t}"
    return f"{dt.strftime('%B')} {dt.day} at {t}"


def stamp(dt: datetime) -> str:
    """The bracketed prefix put on every voice turn so the model always knows
    the real local time without a tool call."""
    return f"[{dt.strftime('%a %b')} {dt.day} {dt.year}, {spoken_time(dt)} {dt.strftime('%Z') or ''}]".replace(" ]", "]")


_REL = re.compile(r"^\+?\s*(?:in\s+)?((?:\d+(?:\.\d+)?\s*(?:d|day|days|h|hr|hrs|hour|hours|m|min|mins|minute|minutes|s|sec|secs|second|seconds)\s*(?:and\s*)?)+)$", re.I)
_PART = re.compile(r"(\d+(?:\.\d+)?)\s*(d|day|days|h|hr|hrs|hour|hours|m|min|mins|minute|minutes|s|sec|secs|second|seconds)", re.I)


def parse_when(text: str, ref: datetime) -> datetime:
    """Accept what a model naturally produces: ISO 8601 ('2026-10-23T17:30',
    with or without offset) or a relative span ('in 20 minutes', '+1h30m',
    '2h'). Naive times are taken as local. Raises ValueError otherwise."""
    s = (text or "").strip()
    if not s:
        raise ValueError("empty time")
    m = _REL.match(s)
    if m:
        days = rest = timedelta()
        for amount, unit in _PART.findall(m.group(1)):
            a = float(amount)
            u = unit.lower()[0]
            if u == "d" and a == int(a):
                days += timedelta(days=a)
            else:
                rest += {"d": timedelta(days=a), "h": timedelta(hours=a),
                         "m": timedelta(minutes=a), "s": timedelta(seconds=a)}[u]
        if days + rest <= timedelta():
            raise ValueError("relative time must be in the future")
        # "in 2 days" is the same time by the clock; "in 5 hours" is five real
        # hours, also on the night the clocks change
        return ((ref + days).astimezone(timezone.utc) + rest).astimezone(ref.tzinfo)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"unrecognized time {text!r}; use ISO like "
                         f"2026-10-23T17:30 or relative like 'in 20 minutes'")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ref.tzinfo)
    return dt.astimezone(ref.tzinfo)
