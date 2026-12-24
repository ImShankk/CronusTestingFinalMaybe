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

# ---- lengths of time, the way they're said ---------------------------------------------------------

_ONES = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
         "eighteen nineteen").split()
_WORDS = {w: n for n, w in enumerate(_ONES, 1)}
for _i, _ten in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2):
    _WORDS[_ten] = _i * 10
    _WORDS.update({f"{_ten} {w}": _i * 10 + n for n, w in enumerate(_ONES[:9], 1)})
_WORDS.update({"a": 1, "an": 1, "a couple of": 2, "couple of": 2})
_MANY = r"\d+(?:\.\d+)?|" + "|".join(sorted(_WORDS, key=len, reverse=True))
_PIECE = re.compile(rf"(?:(?:an? )?(half|quarter|three quarters)(?: of)?(?: an?)? (hour|minute)|"
                    rf"({_MANY})(?: and an? (half|quarter))? ?(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)(?![a-z])"
                    rf"(?: and an? (half|quarter)\b)?)(?: and | |$|(?=\d))")
_PART_OF = {"half": .5, "quarter": .25, "three quarters": .75, None: 0}
_SECONDS = {"h": 3600, "m": 60, "s": 1}


def span(text: str) -> int | None:
    """Seconds in "25 minutes", "an hour and a half", "1 hour 30",
    "ninety seconds". None if that isn't all it says."""
    t = re.sub(r"(?<!\d)\.|\.(?!\d)|[,!?]", " ", str(text or "").lower().replace("-", " "))
    t, total, unit, at = " ".join(t.split()), 0.0, "", 0
    while at < len(t):
        m = _PIECE.match(t, at)
        if not m:
            rest = t[at:]
            n = float(rest) if re.fullmatch(r"\d{1,2}", rest) else _WORDS.get(rest)
            if unit == "h" and n and n < 60 and rest not in ("a", "an"):          # "one hour thirty"
                return round(total + n * 60)
            return None
        part, of, many, and_, u, after = m.groups()
        unit = (of or u)[0]
        n = _PART_OF[part] if part else (_WORDS.get(many) or float(many)) + _PART_OF[and_] + _PART_OF[after]
        total += n * _SECONDS[unit]
        at = m.end()
    return round(total) or None


def spoken_span(seconds: float, each: bool = False) -> str:
    """"1 hour and 30 minutes", "90 seconds"; `each`: as in "a 90 second timer"."""
    s = max(0, round(seconds))
    if s < 60 or s < 120 and s % 60:
        parts = [(s, "second")]
    else:
        if s >= 600 and not each:                    # nobody needs the seconds of an hour
            s = round(s / 60) * 60
        parts = [(s // 3600, "hour"), (s % 3600 // 60, "minute"), (s % 60, "second")]
    said = [f"{n} {u}" + ("" if n == 1 or each else "s") for n, u in parts if n] or ["0 seconds"]
    return " ".join(said) if each else " and ".join([", ".join(said[:-1]), said[-1]] if said[1:] else said)


def next_time(text: str, ref: datetime) -> datetime | None:
    """The next "3", "3:30", "half past three", "4 pm" or "noon" from now on."""
    t = " ".join(re.sub(r"\b([ap])\.? ?m\b\.?|o'?clock", lambda m: f"{m[1]}m" if m[1] else "", str(text or "").lower()).split())
    t = {"noon": "12 pm", "midday": "12 pm", "midnight": "12 am"}.get(t, t)
    past = re.fullmatch(r"(half|quarter|(?:\d+|[a-z ]+?)(?: minutes?)?) (past|to) ([a-z]+|\d+)( [ap]m)?", t)
    shift = 0
    if past:
        how = past[1].replace(" minutes", "").replace(" minute", "")
        n = {"half": 30, "quarter": 15}.get(how) or _WORDS.get(how) or (int(how) if how.isdigit() else 0)
        if not n:
            return None
        shift, t = n if past[2] == "past" else -n, past[3] + (past[4] or "")
    m = re.fullmatch(rf"(\d{{1,2}}|{'|'.join(_ONES[:12])})(?:[: ](\d{{2}}))? ?(am|pm)?", t)
    if not m:
        return None
    h, mins = _WORDS.get(m[1]) or int(m[1]), int(m[2] or 0)
    if h > 23 or mins > 59 or m[3] and not 1 <= h <= 12:
        return None
    hours = [h % 12 + (12 if m[3] == "pm" else 0)] if m[3] else [h] if h > 12 or h == 0 else [h % 12, h % 12 + 12]
    midnight = ref.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    at = [(midnight + timedelta(days=d, hours=x, minutes=mins + shift)).replace(tzinfo=ref.tzinfo) for d in (0, 1, 2) for x in hours]
    return min(a for a in at if a > ref)
