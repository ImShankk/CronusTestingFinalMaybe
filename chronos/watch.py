"""Heads-ups: what Chronos brings up without being asked.

It watches the calendars you've given it (calendars.py) and this PC
(health.py), by plain rules, on this PC, without Claude. What it notices goes
in a list, and this file decides whether, when and how you hear about it:

  once       each thing is brought up once, ever, however often it's checked
  together   what's waiting is said in one go, not one after another
  limited    so many a day; the rest stays on the list
  quiet      nothing out loud in quiet hours. One thing still gets through, as
             a notification, not out loud: a change to something that starts
             before they're over
  in place   on the PC, the phone or as a notification, wherever you are, and
             not over a full-screen game, film or presentation

It can suggest something. It can't do anything: a yes goes to the conversation,
where the usual questions are asked.

state/watch.json holds the list, what's been brought up, your choices, and the
calendars with their private addresses, so risk.py guards it like a key.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from chronos import calendars, clock, health, pages
from chronos.calendars import CalendarError, Change, Event
from chronos.log import log
from chronos.reminders import LockedJson

CHECK_S = 10 * 60               # how often a calendar is read
PC_S = 60                       # ...and the PC looked at
CONFIRM_S = 2 * 60              # a change is looked at again after this long, before it counts
VANISHED_S = 6 * 3600           # everything gone at once is more likely their website than your week
RETRY_S = (10 * 60, 30 * 60, 60 * 60)
UNREAD_S = 24 * 3600            # a calendar that can't be read for this long is worth mentioning
SPACING_S = 30 * 60             # at least this long between two heads-ups
SPACING_SOON_S = 5 * 60         # ...if it's about today or tomorrow
AFTER_QUIET = timedelta(hours=1)
KEEP = 100                      # on the list
FORGET_S = 90 * 86400           # how long "already brought up" is remembered
MAX_FEEDS = 6
SAY_EACH = 2                    # more of a kind than this are summed up out loud, and listed on screen

TOPICS = {"changes": "changes in your calendars", "clashes": "things that overlap", "pages": "web pages you asked it to watch", "space": "disk space",
          "drives": "failing drives", "memory": "running out of memory", "heat": "an overheating graphics card",
          "plan": "your Claude plan running out", "updates": "an update of Chronos that's waiting for you"}
CALENDAR = ("changes", "clashes")
OUT = (*CALENDAR, "pages")      # worth reaching you for when you're not at the PC
PC = {"space", "drives", "memory", "heat"}
PREFS = {"quiet_from": "22:00", "quiet_to": "08:00", "limit": 5, "muted": [], "snooze": 0.0}


def clock_time(v) -> str:
    """"22:00" from what someone might type ("10 pm", "22", "7.30am")."""
    m = re.fullmatch(r"\s*(\d{1,2})(?:[:.h](\d{2}))?\s*(am|pm)?\s*", str(v or "").lower().replace("a.m.", "am").replace("p.m.", "pm"))
    h, mins = (int(m[1]), int(m[2] or 0)) if m else (99, 0)
    if m and m[3]:
        h = h % 12 + (12 if m[3] == "pm" else 0) if 1 <= h <= 12 else 99
    if h > 23 or mins > 59:
        raise ValueError(f"I can't read {v!r} as a time; use something like 22:00")
    return f"{h:02d}:{mins:02d}"


def quiet_until(prefs: dict, now: datetime) -> datetime | None:
    """When it may speak again, or None if it may now."""
    def at(hhmm: str) -> datetime:
        h, m = map(int, clock_time(hhmm).split(":"))
        return now.replace(hour=h, minute=m, second=0, microsecond=0)
    ends = []
    a, b = at(prefs["quiet_from"]), at(prefs["quiet_to"])
    if a < b and a <= now < b:
        ends.append(b)
    elif a > b and (now >= a or now < b):
        ends.append(b if now < b else b + timedelta(days=1))
    if float(prefs.get("snooze") or 0) > now.timestamp():
        ends.append(datetime.fromtimestamp(prefs["snooze"], now.tzinfo))
    return max(ends, default=None)


class Heads(LockedJson):
    """The list and everything it needs, in one file."""

    def _empty(self) -> dict:
        return {"next_id": 1, "items": [], "seen": {}, "feeds": [], "prefs": {}, "told": [0, "", 0]}

    def data(self) -> dict:
        d = self._read()
        return {**self._empty(), **d}

    def _change(self, fn):
        with self._locked():
            d = self.data()
            out = fn(d)
            self._write(d)
            return out

    # ---- your choices ----------------------------------------------------------------------
    def prefs(self, d: dict | None = None) -> dict:
        p = {**PREFS, **{k: v for k, v in ((d or self.data()).get("prefs") or {}).items() if k in PREFS}}
        try:
            clock_time(p["quiet_from"]), clock_time(p["quiet_to"])
        except ValueError:                           # edited by hand
            p.update(quiet_from=PREFS["quiet_from"], quiet_to=PREFS["quiet_to"])
        return p

    def set(self, **kw) -> dict:
        new = {}
        for k, v in kw.items():
            if k in ("quiet_from", "quiet_to"):
                new[k] = clock_time(v)
            elif k == "limit":
                new[k] = max(0, min(20, int(v)))
            elif k == "snooze":
                new[k] = float(v)
            elif k == "muted":
                bad = [t for t in v if t not in TOPICS]
                if bad:
                    raise ValueError(f"there's no kind called {bad[0]!r}; they are {', '.join(TOPICS)}")
                new[k] = sorted(set(v))
            else:
                raise ValueError(f"there's no setting called {k!r}")

        def change(d):
            d["prefs"] = {**(d.get("prefs") or {}), **new}
            for n in d["items"]:                     # what you don't want to hear about isn't kept for later
                if n.get("state") == "waiting" and n.get("topic") in new.get("muted", []):
                    n["state"] = "muted"
        self._change(change)
        return self.prefs()

    # ---- noticing ---------------------------------------------------------------------------
    @staticmethod
    def _note(d: dict, now: float, key: str, topic: str, text: str, line: str, *, ask: str = "", urgent: bool = False,
              starts: float = 0.0, expires: float = 0.0, **more) -> dict | None:
        """Put something on the list, unless it has been there before."""
        if key in d["seen"]:
            return None
        d["seen"][key] = now
        if topic in ((d.get("prefs") or {}).get("muted") or []):
            return None
        n = {"id": d["next_id"], "key": key, "topic": topic, "text": text, "line": line, "ask": ask, "urgent": bool(urgent),
             "starts": starts, "expires": expires or now + 86400, "t": now, "state": "waiting", **more}
        d["next_id"] += 1
        d["items"] = (d["items"] + [n])[-KEEP:]
        d["seen"] = {k: t for k, t in d["seen"].items() if now - t < FORGET_S}
        return n

    def pc(self, bad: list[health.Trouble], fine: set[str], now: float) -> list[dict]:
        """What's wrong with the PC (or running out), and what no longer is."""
        d = self.data()
        over = [n for n in d["items"] if n.get("state") == "waiting" and any(
            n["key"] == f or f.endswith(":") and n["key"].startswith(f) for f in fine)]
        if not over and not (fine & set(d["seen"])) and all(t.key in d["seen"] for t in bad):
            return []                                # as nearly always: nothing to write down

        def change(d):
            for n in d["items"]:
                if n.get("state") == "waiting" and any(n["key"] == f or f.endswith(":") and n["key"].startswith(f) for f in fine):
                    n["state"] = "passed"
            for f in fine:                           # if a drive fills up again one day, that's new
                d["seen"].pop(f, None)
            new = [self._note(d, now, t.key, t.topic, t.text, t.line, ask=t.ask, urgent=t.urgent,
                              expires=t.until or now + (30 if t.topic in ("space", "drives") else 1) * 86400) for t in bad]
            return [n for n in new if n]
        return self._change(change)

    def page(self, p: dict, found: dict, now: float) -> dict | None:
        """Something about a web page you asked about. It was asked for, so it doesn't wait for a day with room."""
        return self._change(lambda d: self._note(d, now, f"page:{p['id']}:{int(now)}", "pages", found["text"], found["line"], urgent=True,
                                                 expires=now + 7 * 86400, ask="The link's on screen.", url=p["url"], about=p["name"]))

    # ---- calendars -----------------------------------------------------------------------------
    def feeds(self) -> list[dict]:
        return [f for f in self.data()["feeds"] if isinstance(f, dict) and f.get("url")]

    def add_feed(self, url: str, name: str, others: bool, now: datetime, fetch=None) -> dict:
        """Start watching a calendar. What's in it now is where it starts from: none of it is news."""
        url = calendars.tidy_address(url)
        until = now + calendars.AHEAD
        theirs, events = calendars.read((fetch or calendars.fetch)(url), now.tzinfo, now - timedelta(days=1), until)
        name = calendars._words(name, 40) or theirs or ("Work" if others else "your calendar")

        def change(d):
            if any(f.get("url") == url for f in d["feeds"]):
                raise CalendarError("That calendar is already being watched.")
            if len(d["feeds"]) >= MAX_FEEDS:
                raise CalendarError(f"That's as many calendars as I watch ({MAX_FEEDS}). Remove one first.")
            f = {"id": d["next_id"], "name": name, "url": url, "others": bool(others),
                 "ok": now.timestamp(), "until": until.isoformat(), "events": [e.dump() for e in events]}
            d["next_id"] += 1
            d["feeds"].append(f)
            self._overlaps(d, now)
            return f
        return self._change(change)

    def remove_feed(self, fid: int) -> dict | None:
        def change(d):
            gone = next((f for f in d["feeds"] if f.get("id") == fid), None)
            d["feeds"] = [f for f in d["feeds"] if f.get("id") != fid]
            for n in d["items"]:
                if gone and n.get("state") == "waiting" and fid in (n.get("feeds") or []):
                    n["state"] = "passed"
            return gone
        return self._change(change)

    def events(self, tz, d: dict | None = None) -> list[tuple[dict, Event]]:
        """Everything in the watched calendars, as last read."""
        out = []
        for f in (d or self.data())["feeds"]:
            for e in f.get("events") or []:
                try:
                    out.append((f, Event.load(e, tz)))
                except (TypeError, ValueError, KeyError):
                    continue
        return out

    def still_ok(self, f: dict, now: datetime) -> None:
        """It was read, and nothing in it has changed. Only written down now and then."""
        if f.get("error") or now.timestamp() - (f.get("ok") or 0) > 3600:
            self._change(lambda d: [self._answered(d, g, now) for g in d["feeds"] if g.get("id") == f["id"]])

    @staticmethod
    def _answered(d: dict, f: dict, now: datetime) -> None:
        f.update(ok=now.timestamp(), tries=0, error="", down=0)
        for n in d["items"]:
            if n["key"].startswith(f"unread:{f['id']}:") and n.get("state") == "waiting":
                n["state"] = "passed"

    def read_ok(self, fid: int, events: list[Event], until: datetime, now: datetime, mine: bool = False) -> tuple[list[dict], str]:
        """A calendar was read. Returns (what's new on the list, what's still
        open). A change only counts once it's been seen twice running: a
        website half way through saving a rota isn't a cancelled week. So
        "soon": look again in a moment; "later": at the usual time; "": settled."""
        t = now.timestamp()

        def change(d):
            f = next((f for f in d["feeds"] if f.get("id") == fid), None)
            if f is None:
                return [], ""
            old = [e for g, e in self.events(now.tzinfo, d) if g is f]
            found = calendars.compare(old, events, now, datetime.fromisoformat(f["until"]))
            self._answered(d, f, now)
            if found:
                keys = sorted(c.key for c in found)
                p = f.get("pending") or {}
                emptied = len([e for e in old if e.start > now]) >= 2 and not any(e.start > now for e in events)
                if p.get("keys") != keys and not (emptied and p.get("emptied")):
                    f["pending"] = {"keys": keys, "since": t, "emptied": emptied}
                    return [], "later" if emptied else "soon"
                if t - p["since"] < (VANISHED_S if emptied else CONFIRM_S / 2):
                    return [], "later" if emptied else "soon"
            f.update(events=[e.dump() for e in events], until=until.isoformat(), pending=None)
            new = [self._changed(d, f, c, now) for c in found
                   if (f.get("others") or c.event.theirs and c.kind in ("moved", "gone") and not mine)
                   and c.starts < now + calendars.TELL_AHEAD]
            return [n for n in new if n] + self._overlaps(d, now), ""
        return self._change(change)

    def _changed(self, d: dict, f: dict, c: Change, now: datetime) -> dict | None:
        """A change goes on the list. If an earlier one to the same thing is
        still waiting to be said, the two become one."""
        t, base = now.timestamp(), f"change|{f['id']}|"
        if any(n.get("same") == c.key and n.get("feeds") != [f["id"]] and t - n["t"] < 2 * 86400 for n in d["items"]):
            return None                              # the same calendar, watched twice (one copied into the other)
        for n in d["items"]:
            w = n.get("change")
            if n.get("state") != "waiting" or not w or n.get("feeds") != [f["id"]] or not c.before or not w.get("after") or \
                    (w["after"]["uid"], w["after"]["start"]) != (c.before.dump()["uid"], c.before.dump()["start"]):
                continue
            n["state"] = "replaced"
            c = Change(Event.load(w["before"], now.tzinfo) if w.get("before") else None, c.after, c.more, c.also)
            if c.before is None and c.after is None or c.before and c.after and c.before.what == c.after.what:
                return None                          # it's back as you last knew it
        first = c.starts
        # when it was noticed is part of the name: the same shift can move to 4, back to 5 and to 4 again
        return self._note(d, t, base + c.key + "|" + now.isoformat(timespec="minutes"), "changes",
                          calendars.say_change(c, f["name"], now), calendars.show_change(c), starts=first.timestamp(),
                          expires=max(e.start for e in (c.before, c.after) if e).timestamp(), feeds=[f["id"]], feed=f["name"],
                          what=c.kind, same=c.key, change={"before": c.before and c.before.dump(), "after": c.after and c.after.dump(),
                                               "more": c.more})

    def _overlaps(self, d: dict, now: datetime) -> list[dict]:
        pairs = self.events(now.tzinfo, d)
        where = {id(e): f for f, e in pairs}
        found = calendars.clashes([e for _, e in pairs], now)
        still = {calendars.clash_key(a, b) for a, b in found}
        for n in d["items"]:
            if n.get("topic") == "clashes" and n.get("state") == "waiting" and n["key"] not in still:
                n["state"] = "passed"                # it sorted itself out
        out = []
        for a, b in found:
            n = self._note(d, now.timestamp(), calendars.clash_key(a, b), "clashes", calendars.say_clash(a, b, now),
                           calendars.show_clash(a, b), starts=a.start.timestamp(), expires=b.start.timestamp(),
                           ask="Want a hand sorting that out?", feeds=sorted({where[id(a)]["id"], where[id(b)]["id"]}),
                           pair=[a.dump(), b.dump()])
            out += [n] if n else []
        return out

    def read_failed(self, fid: int, e: CalendarError, now: datetime) -> float:
        """A calendar couldn't be read. Returns how long to wait before trying again."""
        t = now.timestamp()

        def change(d):
            f = next((f for f in d["feeds"] if f.get("id") == fid), None)
            if f is None:
                return CHECK_S
            f["tries"] = int(f.get("tries") or 0) + 1
            f["error"], f["down"] = str(e), f.get("down") or t
            if t - f["down"] >= (3600 if e.lasting else UNREAD_S) and f["tries"] >= 3:
                since = datetime.fromtimestamp(f.get("ok") or f["down"], now.tzinfo)
                self._note(d, t, f"unread:{fid}:{int(f['down'])}", "changes",
                           f"I haven't been able to read {f['name']} since {clock.spoken_when(since, now) if since.date() == now.date() else since.strftime('%A')}, "
                           f"so I could be missing changes." + (" Its private address may have been reset." if e.lasting else ""),
                           f"{f['name']} can't be read: {e}", feeds=[fid], expires=t + 7 * 86400)
            return RETRY_S[min(f["tries"], len(RETRY_S)) - 1]
        return self._change(change)

    # ---- telling ------------------------------------------------------------------------------------
    def ready(self, now: datetime, *, where: str, can_notify: bool, busy: bool = False,
              quiet: datetime | None = None) -> tuple[list[dict], str]:
        """What to bring up right now, and how: "pc" or "phone" (out loud),
        "notify" (a notification) or "silent" (quiet hours: a notification and
        on the screen, never out loud). Usually nothing. `quiet`: you've asked
        not to be disturbed until then."""
        d = self.data()
        t = now.timestamp()
        waiting = [n for n in d["items"] if n.get("state") == "waiting" and n.get("expires", 0) > t]
        if not waiting:
            return [], ""
        prefs = self.prefs(d)
        last, date_, n_today = d["told"]
        n_today = n_today if date_ == now.date().isoformat() else 0
        limit = prefs["limit"]
        if not limit:
            return [], ""
        tomorrow_ends = (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=2)).timestamp()
        soon = lambda n: n["urgent"] or t < n["starts"] < tomorrow_ends
        until = max((x for x in (quiet_until(prefs, now), quiet) if x), default=None)
        if until and where == "away" and not can_notify:
            return [], ""
        if until:
            # by morning it would be too late
            batch = [n for n in waiting if n["starts"] and t < n["starts"] < (until + AFTER_QUIET).timestamp()]
            via = "silent"
        elif where == "pc" and not busy:
            batch, via = waiting, "pc"
        elif where == "phone":
            batch, via = [n for n in waiting if n["topic"] in OUT], "phone"
        elif can_notify:                         # you're out, or in the middle of a game: only what matters there
            batch = [n for n in waiting if n["topic"] in OUT and (where == "away" or soon(n))]
            via = "notify"
        else:
            return [], ""
        hurry = [n for n in batch if soon(n)]
        if t - last < (SPACING_SOON_S if hurry else SPACING_S):
            return [], ""
        if n_today >= limit:                     # only what's about today or tomorrow still gets through, and not for ever
            batch = hurry if n_today < 2 * limit else []
        return sorted(batch, key=lambda n: (not soon(n), TOPIC_ORDER[n["topic"]], n["starts"] or n["t"])), via if batch else ""

    def told(self, ids: list[int], via: str, now: datetime) -> list[dict]:
        """They're about to be said. Written down first: better missed than said twice."""
        def change(d):
            out = [n for n in d["items"] if n["id"] in ids and n.get("state") == "waiting"]
            for n in out:
                n.update(state="told", told=now.timestamp(), via=via)
            today = now.date().isoformat()
            if out:
                d["told"] = [now.timestamp(), today, (d["told"][2] if d["told"][1] == today else 0) + 1]
            return out
        return self._change(change)

    def missed(self, ids: list[int]) -> None:
        """The notification reached no phone: it waits for another moment. Once,
        so a phone that's switched off isn't tried all day."""
        def change(d):
            for n in d["items"]:
                if n["id"] in ids and n.get("state") == "told" and not n.get("again"):
                    n.update(state="waiting", again=True)
        self._change(change)

    def listed(self, now: datetime, on: bool = True, n: int = 40) -> list[dict]:
        """The list, newest first, each with what became of it in a few words."""
        d = self.data()
        p = self.prefs(d)
        until = quiet_until(p, now)
        waits = ("only on this list" if not on or not p["limit"] else
                 f"waiting until {clock.spoken_time(until)}" if until else
                 "waiting: that's today's limit" if d["told"][1] == now.date().isoformat() and d["told"][2] >= p["limit"]
                 else "waiting for a good moment")
        via = {"pc": "said", "phone": "said on the phone", "notify": "sent to your phone", "silent": "shown, not said"}

        def became(x: dict) -> str:
            if x.get("state") == "waiting":
                return waits if x.get("expires", 0) > now.timestamp() else "over before I could say it"
            return {"told": via.get(x.get("via"), "told you"), "passed": "sorted itself out", "replaced": "changed again",
                    "muted": "you turned these off"}.get(x.get("state"), "")
        return [{"id": x["id"], "t": x["t"], "told": x.get("told"), "topic": x["topic"], "state": x.get("state"),
                 "line": x["line"], "became": became(x)} for x in reversed(d["items"][-n:])]


TOPIC_ORDER = {t: i for i, t in enumerate(("pages", "changes", "clashes", "drives", "space", "memory", "heat", "plan", "updates"))}


# ---- in words ----------------------------------------------------------------------------------------------

def _again(n: dict, now: datetime) -> tuple[str, str]:
    """Its sentence, worded for now: "tomorrow" when it was noticed can be "today" by the time it's said."""
    try:
        if n.get("change"):
            c, load = n["change"], lambda e: e and Event.load(e, now.tzinfo)
            c = Change(load(c["before"]), load(c["after"]), int(c.get("more") or 0))
            return calendars.say_change(c, n["feed"], now), calendars.show_change(c)
        if n.get("pair"):
            a, b = (Event.load(e, now.tzinfo) for e in n["pair"])
            return calendars.say_clash(a, b, now), calendars.show_clash(a, b)
    except (TypeError, ValueError, KeyError):
        pass
    return n["text"], n["line"]


def compose(batch: list[dict], now: datetime) -> tuple[str, dict | None]:
    """Everything waiting, as one thing to say, and a card for the screen if
    there's more than fits in a breath."""
    said, lines = [], []
    groups: dict[tuple, list] = {}
    for n in batch:
        groups.setdefault((n["topic"], n.get("feed")) if n["topic"] in CALENDAR else (n["id"],), []).append(n)
    for (topic, *_), g in groups.items():
        worded = [_again(n, now) for n in g]
        lines += [w[1] + (f" {n['url']}" if n.get("url") else "") for w, n in zip(worded, g)]
        if len(g) <= SAY_EACH:
            said += [w[0] for w in worded]
        elif topic == "clashes":
            said.append(f"{len(g)} things overlap in the next two weeks. First, {worded[0][0]}")
        else:
            where, first = g[0].get("feed") or "a calendar", worded[0][0]
            n = {k: sum(x.get("what") == k for x in g) for k in ("new", "moved", "gone", "changed")}
            count = [f"{v} {k}" for k, v in n.items() if v]
            said.append((f"There are {len(g)} new things in {where}." if n["new"] == len(g) else
                         f"{len(g)} things are gone from {where}." if n["gone"] == len(g) else
                         f"{len(g)} things in {where} have moved." if n["moved"] == len(g) else
                         f"{where[:1].upper()}{where[1:]} has changed: {', '.join(count[:-1])}{' and ' if count[1:] else ''}{count[-1]}.")
                        + f" First up, {first.removeprefix(f'New in {where}: ')}")
    text = "Heads up. " + " ".join(said)
    if len(batch) == 1:
        n = batch[0]
        card = {"title": n["about"][:1].upper() + n["about"][1:], "text": f"{n['line']}\n\n{n['url']}"} if n.get("url") else None
        return text + (f" {n['ask']}" if n.get("ask") else ""), card
    if any(len(g) > SAY_EACH for g in groups.values()):
        text += " The full list is on screen."
    return text, {"title": "Heads-ups", "text": "\n".join(f"- {x}" for x in lines)}


# ---- looking -------------------------------------------------------------------------------------------------

class Watcher:
    """Does the looking, from a thread. `tick` is called every half minute or so."""

    def __init__(self, heads: Heads, tz, *, fetch=None, read_pc=None, drives=None, changed_by_you=lambda: False,
                 web: pages.Pages | None = None):
        self.web = web
        self._page_due: dict[int, float] = {}       # when each web page is read next
        self.page_read: dict[int, float] = {}       # ...and when it was last read
        self.heads, self.tz, self._yours = heads, tz, changed_by_you
        self._fetch = fetch or calendars.fetch
        self._read_pc, self._drives = read_pc or health.read, drives or health.drives
        self._due: dict[int, float] = {}            # when each calendar is read next
        self._same: dict[int, tuple] = {}           # what each looked like when it was last gone through
        self._read: dict[int, float] = {}           # ...and when it was last read
        self._pc = health.Watch()
        self._pc_at = 0.0
        self._drives_at: float | None = None
        self._last = 0.0
        self.health: list[dict] | None = None       # each drive's health, as last asked

    def tick(self, now: datetime, mono: float) -> list[dict]:
        if self._last and mono - self._last > 150:           # the PC was asleep: give the network a moment
            self._due = {k: max(v, mono + 30) for k, v in self._due.items()}
            self._page_due = {k: max(v, mono + 30) for k, v in self._page_due.items()}
        self._last = mono
        new = []
        for f in self.heads.feeds():
            if mono >= self._due.get(f["id"], 0):
                new += self.check(f, now, mono)
        if self.web is not None:                     # two at a time: a slow website doesn't hold the rest up for long
            for p in [p for p in self.web.all() if mono >= self._page_due.get(p["id"], 0)][:2]:
                new += self.look_at(p, now, mono)
        if mono >= self._pc_at and not PC <= set(self.heads.prefs()["muted"]):
            self._pc_at = mono + PC_S
            try:
                bad, fine = self._pc.look(self._read_pc(), mono, now.strftime("%G-W%V"))
                if self._drives_at is None:
                    self._drives_at = mono + 600                 # not while everything's starting
                elif mono >= self._drives_at:
                    self._drives_at = mono + 86400
                    self.health = self._drives()
                    bad += health.Watch.failing(self.health)
                new += self.heads.pc(bad, fine, now.timestamp())
            except Exception as e:                   # a reading Windows won't give isn't worth more than a line
                log(f"[watch] couldn't read how the PC is doing: {e!r}")
                self._pc_at = mono + 600
        for n in new:
            log(f"[watch] noticed ({n['topic']}) #{n['id']}")        # not its words: they're from your calendar
        return new

    def check(self, f: dict, now: datetime, mono: float) -> list[dict]:
        try:
            until = now + calendars.AHEAD
            text = self._fetch(f["url"])
            self._read[f["id"]] = now.timestamp()
            same = calendars.fingerprint(text), now.date()          # once a day it's gone through anyway, as days come into view
            if self._same.get(f["id"]) == same:
                self.heads.still_ok(f, now)
                self._due[f["id"]] = mono + CHECK_S
                return []
            _, events = calendars.read(text, self.tz, now - timedelta(days=1), until)
        except Exception as e:                       # whatever it is, the others still get looked at
            if not isinstance(e, CalendarError):
                e = CalendarError(f"something went wrong reading it ({type(e).__name__})")
            wait = self.heads.read_failed(f["id"], e, now)
            log(f"[watch] calendar #{f['id']} can't be read ({e}); trying again in {wait / 60:.0f} min")
            self._due[f["id"]] = mono + wait
            return []
        new, still_open = self.heads.read_ok(f["id"], events, until, now, mine=self._yours())
        if not still_open:
            self._same[f["id"]] = same
        self._due[f["id"]] = mono + (CONFIRM_S if still_open == "soon" else CHECK_S)
        return new

    def look_at(self, p: dict, now: datetime, mono: float) -> list[dict]:
        try:
            page = pages.read(pages.fetch(p["url"]))
        except Exception as e:                       # whatever it is, the others still get looked at
            if not isinstance(e, pages.PageError):
                e = pages.PageError(f"something went wrong reading it ({type(e).__name__})")
            found, wait = self.web.failed(p, e, now)
            log(f"[watch] page #{p['id']} can't be read ({e}); trying again in {wait / 60:.0f} min")
        else:
            self.page_read[p["id"]] = now.timestamp()
            found, wait = self.web.looked(p, page, now)
        self._page_due[p["id"]] = mono + wait
        n = found and self.heads.page(p, found, now.timestamp())
        return [n] if n else []

    def added(self, p: dict, mono: float) -> None:
        """A page has just been read, to start watching it: look again soon, to learn what on it changes by itself."""
        self._page_due[p["id"]] = mono + pages.SURE_S

    def soon(self) -> None:
        """Look at every calendar and page again at the next tick."""
        self._due.clear()
        self._page_due.clear()

    def coming(self, now: datetime) -> tuple[list[tuple[str, Event]], list[str]]:
        """What's in the calendars, as fresh as it can be, and anything to
        know about how fresh that is. Changes nothing: whether something is
        news is worked out by `check`."""
        d, out, notes = self.heads.data(), [], []
        for f in d["feeds"]:
            events, ok = [e for g, e in self.heads.events(self.tz, d) if g is f], max(f.get("ok") or 0, self._read.get(f["id"], 0))
            if now.timestamp() - ok > 2 * CHECK_S:                    # it hasn't been watched lately: switched off, asleep or offline
                try:
                    events = calendars.read(self._fetch(f["url"]), self.tz, now - timedelta(days=1), now + calendars.AHEAD)[1]
                except Exception as e:
                    was = datetime.fromtimestamp(ok, now.tzinfo)
                    notes.append(f"{f['name']} can't be read right now; this is how it was {clock.spoken_when(was, now)}."
                                 + (f" ({e})" if isinstance(e, CalendarError) else ""))
            out += [(f["name"], e) for e in events]
        return out, notes


__all__ = ["Heads", "Watcher", "TOPICS", "PREFS", "compose", "quiet_until", "clock_time"]
