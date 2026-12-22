"""Watching a calendar from this PC: what's in it, what changed, what overlaps.

A calendar can be read through its private address (Google calls it the
"secret address in iCal format"; 7shifts and most rota apps have a sync link
that is the same thing). Chronos fetches that address itself every few
minutes. No Claude, no account sign-in, nothing goes anywhere else.

Everything here is a plain function of its input, so a fortnight of changes
can be replayed in a test. When to say something is watch.py's business.

What's written in a calendar can be anyone's words (an invitation, a rota).
It's only ever shown or read out, never followed.
"""
from __future__ import annotations

import hashlib
import re
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time as dtime, timedelta, timezone
from urllib.parse import urlsplit

from chronos import clock

MAX_BYTES = 8 * 2**20
MAX_EVENTS = 1500                   # in one calendar, in the weeks being watched
AHEAD = timedelta(days=45)          # how far ahead a calendar is read
TELL_AHEAD = timedelta(days=28)     # changes further off than this aren't brought up
CLASH_AHEAD = timedelta(days=14)
ALL_DAY_H = 16                      # a block this long is a background thing, not an appointment
SAME_MIN = 15                       # two entries this close at both ends are the same thing, written twice


class CalendarError(Exception):
    """Said to the person as it is. `lasting`: trying again won't help."""

    def __init__(self, msg: str, lasting: bool = False):
        super().__init__(msg)
        self.lasting = lasting


# ---- reading -----------------------------------------------------------------------------

def tidy_address(url: str) -> str:
    """The address as it should be fetched, or a CalendarError saying what's wrong with it."""
    url = "".join(str(url or "").split())
    if url.lower().startswith(("webcal://", "webcals://")):
        url = "https://" + url.split("://", 1)[1]
    parts = urlsplit(url)
    if parts.scheme.lower() != "https" or not parts.hostname or "." not in parts.hostname:
        raise CalendarError("That isn't an address I can use. It should start with https:// or webcal://.", True)
    if parts.hostname == "calendar.google.com" and "/ical/" not in parts.path:
        raise CalendarError("That's the address of the calendar's page. The one I need is further down in the same "
                            "settings: “Secret address in iCal format”, ending in .ics.", True)
    return url


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme.lower() != "https":
            raise CalendarError("That address sends me somewhere that isn't secure, so I stopped.", True)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str, timeout: float = 20) -> str:
    """The calendar's text. Never says the address: it's a key to the calendar."""
    from chronos.webpush import _tls
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_tls()), _HttpsOnly())
    req = urllib.request.Request(tidy_address(url), headers={"User-Agent": "Chronos", "Accept": "text/calendar, */*"})
    try:
        with opener.open(req, timeout=timeout) as r:
            raw = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404, 410):
            raise CalendarError("That address doesn't lead to a calendar. It may have been reset, or copied only "
                                "in part.", True) from None
        raise CalendarError(f"The calendar's website isn't working right now (it answered {e.code}).") from None
    except (OSError, ValueError) as e:
        reason = getattr(e, "reason", e)
        raise CalendarError(f"I couldn't reach the calendar's website ({type(reason).__name__}).") from None
    if len(raw) > MAX_BYTES:
        raise CalendarError("That calendar is too big for me to watch.", True)
    text = raw.decode("utf-8-sig", errors="replace")
    if not text.lstrip().upper().startswith("BEGIN:VCALENDAR"):
        raise CalendarError("That address answered, but not with a calendar.", True)
    return text


def fingerprint(text: str) -> str:
    """The same for the same calendar: some sites stamp every entry with the
    time it was fetched, which isn't a change."""
    return hashlib.sha256(re.sub(r"(?m)^DTSTAMP.*$", "", text).encode()).hexdigest()


@dataclass
class Event:
    uid: str
    slot: str                       # which one, of a repeating event: when it was first meant to start
    start: datetime
    end: datetime
    title: str
    place: str = ""
    all_day: bool = False
    busy: bool = True               # it takes your time (not marked "free")
    theirs: bool = False            # someone else organises it

    def dump(self) -> dict:
        d = {k: v for k, v in asdict(self).items() if v not in ("", False) or k in ("uid", "slot", "title", "busy")}
        return dict(d, start=self.start.astimezone(timezone.utc).isoformat(), end=self.end.astimezone(timezone.utc).isoformat())

    @staticmethod
    def load(d: dict, tz) -> "Event":
        d = {k: v for k, v in d.items() if k in Event.__dataclass_fields__}
        return Event(**dict(d, start=datetime.fromisoformat(d["start"]).astimezone(tz),
                            end=datetime.fromisoformat(d["end"]).astimezone(tz)))

    @property
    def what(self) -> tuple:
        """Everything about it that someone might want to know has changed."""
        return self.start, self.end, self.all_day, self.title, self.place


def _words(v, limit: int) -> str:
    """Text from a calendar, safe to show and to say: one line, no links, not too long."""
    s = re.sub(r"https?://\S+", "", "".join(c if c.isprintable() else " " for c in str(v or "")))
    s = " ".join(s.replace("“", "'").replace("”", "'").split()).strip(" ,;-")
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


def _aware(v, tz) -> tuple[datetime, bool]:
    if isinstance(v, datetime):
        return (v if v.tzinfo else v.replace(tzinfo=tz)), False
    if isinstance(v, date):
        return datetime.combine(v, dtime(), tzinfo=tz), True
    raise ValueError("no date")


def _mail(v) -> str:
    return str(v or "").lower().removeprefix("mailto:").strip()


def _event(c, me: str, tz) -> Event | None:
    if str(c.get("STATUS") or "").upper() == "CANCELLED":
        return None
    people = c.get("ATTENDEE") or []
    for p in people if isinstance(people, list) else [people]:
        if me and _mail(p) == me and str(getattr(p, "params", {}).get("PARTSTAT", "")).upper() == "DECLINED":
            return None                                  # you said no to it
    start, all_day = _aware(c.start, tz)
    end, _ = _aware(c.end, tz)
    slot = c.get("RECURRENCE-ID")
    slot = _aware(slot.dt, tz)[0] if slot is not None else start
    host = _mail(c.get("ORGANIZER"))
    return Event(uid=str(c.get("UID") or c.get("SUMMARY") or "")[:200], slot=slot.astimezone(timezone.utc).isoformat(),
                 start=start.astimezone(tz), end=max(end, start).astimezone(tz), title=_words(c.get("SUMMARY"), 80) or "Something",
                 place=_words(c.get("LOCATION"), 80), all_day=all_day,
                 busy=str(c.get("TRANSP") or "").upper() != "TRANSPARENT",
                 theirs=bool(host) and host != me and not host.endswith("@group.calendar.google.com"))


def read(text: str, tz, since: datetime, until: datetime) -> tuple[str, list[Event]]:
    """The calendar's own name, and what's in it between two moments, with
    repeats worked out. An entry that makes no sense is left out."""
    import icalendar
    import recurring_ical_events
    try:
        cal = icalendar.Calendar.from_ical(text)
    except (ValueError, KeyError, IndexError, TypeError):
        raise CalendarError("That address answered, but I can't make sense of the calendar.", True) from None

    def usable(c) -> bool:
        if c.name != "VEVENT":
            return True
        rule = c.get("RRULE")
        often = [str(f).upper() for r in (rule if isinstance(rule, list) else [rule] if rule else [])
                 for f in r.get("FREQ", [])]
        return c.get("DTSTART") is not None and not {"SECONDLY", "MINUTELY"} & set(often)
    kept = [c for c in cal.subcomponents if usable(c)]

    def spread(parts) -> list:
        cal.subcomponents = parts
        return recurring_ical_events.of(cal, skip_bad_series=True).between(since, until)
    try:
        found = spread(kept)
    except Exception:                                    # one of them is broken: find the rest, one at a time
        found, by_uid = [], {}
        rest = [c for c in kept if c.name != "VEVENT"]
        for c in kept:
            if c.name == "VEVENT":
                by_uid.setdefault(str(c.get("UID")), []).append(c)
        for parts in by_uid.values():
            try:
                found += spread(rest + parts)
            except Exception:
                continue
    name = str(cal.get("X-WR-CALNAME") or "")
    me = _mail(name) if "@" in name else ""
    out = []
    for c in found:
        try:
            e = _event(c, me, tz)
        except (ValueError, TypeError, AttributeError, OverflowError):
            continue
        if e:
            out.append(e)
    out.sort(key=lambda e: (e.start, e.title, e.uid))
    return ("" if me else _words(name, 40)), out[:MAX_EVENTS]


# ---- what changed ----------------------------------------------------------------------------

@dataclass
class Change:
    before: Event | None            # None: it's new
    after: Event | None             # None: it's gone
    more: int = 0                   # the same change to this many later ones of a repeating event
    also: list = field(default_factory=list)

    @property
    def kind(self) -> str:
        return "new" if self.before is None else "gone" if self.after is None else "moved" if (
            self.before.start, self.before.end) != (self.after.start, self.after.end) else "changed"

    @property
    def event(self) -> Event:
        return self.after or self.before

    @property
    def starts(self) -> datetime:
        """The first moment this could matter."""
        return min(e.start for e in (self.before, self.after) if e)

    @property
    def key(self) -> str:
        e = self.after
        return "|".join([self.kind, self.event.uid, (self.before or self.after).slot] + (
            [e.start.astimezone(timezone.utc).isoformat(), e.end.astimezone(timezone.utc).isoformat(), e.title, e.place]
            if e else []))


def compare(old: list[Event], new: list[Event], now: datetime, old_until: datetime) -> list[Change]:
    """What's different, for what hasn't started yet. Something further ahead
    than the last look reached isn't new, it's just come into view."""
    old = [e for e in old if e.start > now]
    exact = {(e.uid, e.slot): e for e in old}
    changes, gone, fresh = [], dict(exact), []
    for e in new:
        was = gone.pop((e.uid, e.slot), None)
        if was is not None:
            if was.what != e.what:
                changes.append(Change(was, e))
        elif e.start > now and e.start < old_until:
            fresh.append(e)

    def pair(same) -> None:
        for e in list(fresh):
            was = min((g for g in gone.values() if same(g, e)), key=lambda g: abs(g.start - e.start), default=None)
            if was is not None:
                fresh.remove(e)
                del gone[(was.uid, was.slot)]
                if was.what != e.what:
                    changes.append(Change(was, e))
    pair(lambda g, e: g.uid == e.uid)                      # moved: the same entry at another time
    # a rota that's saved again can give the same shift a new number
    pair(lambda g, e: g.title.lower() == e.title.lower() and abs(g.start - e.start) < timedelta(hours=20))
    changes += [Change(g, None) for g in gone.values()] + [Change(None, e) for e in fresh]
    return _together(sorted(changes, key=lambda c: (c.starts, c.key)))


def _together(changes: list[Change]) -> list[Change]:
    """A repeating event that changed is one change, not one a week."""
    out: list[Change] = []
    for c in changes:
        shift = lambda x: (x.after.start - x.before.start, x.after.end - x.after.start, x.after.title, x.after.place) \
            if x.before and x.after else (x.kind, x.event.title)
        same = next((o for o in out if o.event.uid and o.event.uid == c.event.uid and o.kind == c.kind
                     and shift(o) == shift(c)), None)
        if same is None:
            out.append(c)
        else:
            same.more += 1
            same.also.append(c)
    return out


# ---- what overlaps ------------------------------------------------------------------------------

def clashes(events: list[Event], now: datetime) -> list[tuple[Event, Event]]:
    """Pairs of appointments at the same time, soonest first."""
    real = sorted((e for e in events if not e.all_day and e.busy and e.end > e.start and now < e.start < now + CLASH_AHEAD
                   and e.end - e.start < timedelta(hours=ALL_DAY_H)), key=lambda e: e.start)
    near = timedelta(minutes=SAME_MIN)
    out = []
    for i, a in enumerate(real):
        for b in real[i + 1:]:
            if b.start >= a.end:
                break
            twice = abs(a.start - b.start) <= near and abs(a.end - b.end) <= near or (
                a.title.lower() == b.title.lower() and a.start == b.start)
            if not twice:
                out.append((a, b))
    return out


def clash_key(a: Event, b: Event) -> str:
    """The same two things on the same day are the same clash, even if one moves by an hour."""
    return "clash|" + "|".join([a.start.date().isoformat(), *sorted((a.uid, b.uid))])


# ---- in words ----------------------------------------------------------------------------------------

def day(dt: datetime, now: datetime) -> str:
    """'today', 'tomorrow', 'on Friday', 'on Friday, January 9'."""
    n = (dt.date() - now.date()).days
    if n in (0, 1):
        return ("today", "tomorrow")[n]
    return f"on {dt.strftime('%A')}" + ("" if 1 < n < 7 else f", {dt.strftime('%B')} {dt.day}")


def _span(e: Event) -> str:
    return "all day" if e.all_day else clock.spoken_time(e.start) if e.end == e.start else \
        f"{clock.spoken_time(e.start)} to {clock.spoken_time(e.end)}"


def _later(c: Change) -> str:
    return "" if not c.more else " The one after it, too." if c.more == 1 else f" The next {c.more} after it, too."


def say_change(c: Change, where: str, now: datetime) -> str:
    """One sentence for the ear."""
    a, b, e = c.before, c.after, c.event
    name, on = f"“{(a or b).title}”", day(e.start, now)
    if c.kind == "new":
        s = f"New in {where}: {name}, {day(b.start, now)}" + (", all day." if b.all_day else
            f" from {_span(b)}." if b.end > b.start else f" at {_span(b)}.")
    elif c.kind == "gone":
        s = f"{name} {on}{'' if a.all_day else f' at {clock.spoken_time(a.start)}'} is gone from {where}."
    elif c.kind == "moved":
        timed = not (a.all_day or b.all_day)
        if a.end == b.end and timed:
            s = f"{name} {on} now starts at {clock.spoken_time(b.start)} instead of {clock.spoken_time(a.start)}."
        elif a.start == b.start and timed:
            s = f"{name} {on} now ends at {clock.spoken_time(b.end)} instead of {clock.spoken_time(a.end)}."
        elif a.start.date() == b.start.date() and timed:
            same_length = a.end - a.start == b.end - b.start
            s = (f"{name} {on} has moved from {clock.spoken_time(a.start)} to {clock.spoken_time(b.start)}"
                 + ("." if same_length else f", and ends at {clock.spoken_time(b.end)}."))
        else:
            at = lambda x: day(x.start, now).removeprefix("on ") + ("" if x.all_day else f" at {clock.spoken_time(x.start)}")
            s = f"{name} has moved from {at(a)} to {at(b)}."
    elif a.title != b.title:
        s = f"{name} {on} is now “{b.title}”."
    else:
        s = f"{name} {on} is now at {b.place}." if b.place else f"{name} {on} no longer says where it is."
    return s + _later(c)


def _date(e: Event) -> str:
    return f"{e.start.strftime('%a')} {e.start.day} {e.start.strftime('%b')}"


def _line(e: Event) -> str:
    return f"{_date(e)}, {_span(e)}"


def show_change(c: Change) -> str:
    """The same as a line for the screen."""
    a, b = c.before, c.after
    more = f" (and {c.more} more)" if c.more else ""
    if c.kind == "new":
        return f"New: {b.title}, {_line(b)}{f', {b.place}' if b.place else ''}{more}"
    if c.kind == "gone":
        return f"Gone: {a.title}, {_line(a)}{more}"
    if c.kind == "moved":
        was = _span(a) if _date(a) == _date(b) else _line(a)
        return f"Moved: {b.title}, now {_line(b)} (was {was}){more}"
    return f"Changed: {a.title}, {_line(a)}, is now {b.title}{f' at {b.place}' if b.place else ''}{more}"


def say_clash(a: Event, b: Event, now: datetime) -> str:
    end = min(a.end, b.end)
    return (f"“{a.title}” and “{b.title}” overlap {day(b.start, now)}, from {clock.spoken_time(b.start)} to "
            f"{clock.spoken_time(end)}.")


def show_clash(a: Event, b: Event) -> str:
    return f"Overlap: {a.title} ({_line(a)}) and {b.title} ({_line(b)})"


def agenda(events: list[tuple[str, Event]], now: datetime, days: int) -> str:
    """What's coming, by day, for the conversation to read."""
    end = datetime.combine(now.date() + timedelta(days=days), dtime(), tzinfo=now.tzinfo)
    rows, last = [], None
    for where, e in sorted(events, key=lambda x: x[1].start):
        if e.end <= now or e.start >= end:
            continue
        head = f"{e.start.strftime('%A, %B')} {e.start.day}"
        if head != last:
            rows.append(head + ":")
            last = head
        rows.append(f"- {_span(e)}: {e.title}{f', {e.place}' if e.place else ''} [{where}]")
    return "\n".join(rows)
