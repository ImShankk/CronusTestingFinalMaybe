"""A short start to the day: the first time you're here in the morning, what's
in your calendars and reminders today, in a sentence or two and on a card.

Put together on this PC from what Chronos already has, without Claude. It says
nothing on a day with nothing in it, and nothing if you have a morning
briefing routine, which does more.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from chronos import clock
from chronos.config import STATE_DIR
from chronos.reminders import FOLLOW_UP, Reminder, _replace, _write_through

FILE = STATE_DIR / "today.json"
FROM, UNTIL = 5, 12                 # the hours that count as the start of a day
TODO = ("to do", "todo", "today", "things to do", "tasks")


def due(now: datetime) -> bool:
    if not FROM <= now.hour < UNTIL:
        return False
    try:
        return json.loads(FILE.read_text(encoding="utf-8")).get("date") != now.date().isoformat()
    except (OSError, ValueError, AttributeError):
        return True


def done(now: datetime) -> None:
    """Written down before it's said: better missed than said twice."""
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    _write_through(tmp, json.dumps({"date": now.date().isoformat()}))
    _replace(tmp, FILE)


def _and(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


_COUNT = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


def _many(n: int, one: str, more: str = "") -> str:
    return f"{_COUNT[n] if n < 10 else n} {one if n == 1 else more or one + 's'}"


def compose(now: datetime, *, events=(), reminders=(), lists=(), hello: str = "") -> tuple[str, dict] | None:
    """(what to say, the card), or None if today is empty.
    events: [(calendar's name, calendars.Event)]."""
    tz, midnight = now.tzinfo, (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    seen, timed, whole = set(), [], []
    for where, e in sorted(events, key=lambda x: x[1].start):
        start, end = e.start.astimezone(tz), e.end.astimezone(tz)
        if (e.title.lower(), start) in seen or not (start < midnight and (end > now or start >= now)):
            continue
        seen.add((e.title.lower(), start))                          # the same thing in two calendars is one thing
        (whole if e.all_day or start.date() < now.date() else timed).append((start, end, e, where))
    mine: list[tuple[datetime, Reminder]] = [(r.due_dt.astimezone(tz), r) for r in reminders
                                             if r.kind in ("reminder", FOLLOW_UP) and not r.wait_for and now <= r.due_dt < midnight]
    todo = next((x for x in lists if x["name"].lower() in TODO), None)
    left = [t["text"] for t in todo["things"] if not t["done"]] if todo else []
    if not (timed or whole or mine or left):
        return None
    said = []
    if timed:
        first = [f"{e.title} at {clock.spoken_time(s)}" for s, _, e, _ in timed[:3]]
        said.append(f"{_many(len(timed), 'thing').capitalize()} in your calendar today"
                    + (f": {_and(first)}." if len(timed) <= 3 else f", starting with {first[0]}."))
    if whole:
        said.append(f"{'All day' if timed else 'Today'}: {_and([e.title for _, _, e, _ in whole[:3]])}.")
    if mine:
        s, r = mine[0]
        what = r.text if r.kind != FOLLOW_UP else "a follow-up"
        said.append(f"{_many(len(mine), 'reminder').capitalize()}: {what} at {clock.spoken_time(s)}." if len(mine) == 1 else
                    f"{_many(len(mine), 'reminder').capitalize()}, the first at {clock.spoken_time(s)}.")
    if left:
        said.append(f"{_many(len(left), 'thing').capitalize()} open on your {todo['name'].lower()} list.")
    rows = []
    if timed or whole:
        rows.append("## Calendar")
        rows += [f"- All day: {e.title}" for _, _, e, _ in whole]
        rows += [f"- **{clock.spoken_time(s)}** {e.title}" + (f", {e.place}" if e.place else "") for s, _, e, _ in timed]
    if mine:
        rows += ["## Reminders", *(f"- **{clock.spoken_time(s)}** {r.text}" for s, r in mine)]
    if left:
        rows += [f"## {todo['name']}", *(f"- [ ] {t}" for t in left[:12])]
        if len(left) > 12:
            rows.append(f"and {len(left) - 12} more")
    return " ".join(([hello] if hello else []) + said), {"title": now.strftime("%A, %B ") + str(now.day), "text": "\n".join(rows)}
