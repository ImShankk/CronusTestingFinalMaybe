"""How much of your Claude plan is used.

Claude Code says so with every reply, whichever session it was for: how full
the five-hour limit and the weekly one are, and when each starts again. It's
kept in memory only, and nothing is asked for it.
"""
from __future__ import annotations

import time
from datetime import datetime

from chronos import clock
from chronos.health import Trouble

NEARLY = .9                      # worth a word from here
SOON_S = 30 * 60                 # ...unless it starts again this soon anyway
NAMES = {"five_hour": "these five hours", "seven_day": "this week"}

USED: dict[str, dict] = {}       # "seven_day" -> {"used": .97, "resets": 1798088400.0, "paid": False}


def note(info) -> None:
    """What came with a reply. A session on a different kind of sign-in sends
    less, or nothing: then there's nothing to show."""
    raw = getattr(info, "raw", None) or {}
    each = dict(raw.get("unifiedWindows") or {})
    paid = raw.get("overageStatus") in ("allowed", "allowed_warning")       # it goes on, for money
    each.setdefault(getattr(info, "rate_limit_type", None), {"utilization": getattr(info, "utilization", None),
                                                             "resetsAt": getattr(info, "resets_at", None)})
    for name, w in each.items():
        try:
            if name in NAMES and w["utilization"] is not None and w["resetsAt"]:
                USED[name] = {"used": float(w["utilization"]), "resets": float(w["resetsAt"]), "paid": paid}
        except (TypeError, KeyError, ValueError):
            continue


def now_used() -> dict[str, dict]:
    """What's still true: once a limit has started again, the old number isn't."""
    return {k: USED[k] for k in NAMES if k in USED and USED[k]["resets"] > time.time()}


def nearly_out(now: datetime) -> list[Trouble]:
    """Said once for each limit, each time round."""
    out = []
    for name, w in now_used().items():
        if w["used"] < NEARLY or w["resets"] - now.timestamp() < SOON_S:
            continue
        percent, when = min(100, round(100 * w["used"])), clock.spoken_when(datetime.fromtimestamp(w["resets"], now.tzinfo), now)
        out.append(Trouble(f"plan:{name}:{w['resets']:.0f}", "plan",
                           f"You've used {percent} percent of your Claude plan for {NAMES[name]}. It starts again {when}. "
                           + ("If it runs out before then, it goes on at an extra cost." if w["paid"] else
                              "If it runs out before then, I can still keep your reminders, but not answer."),
                           f"Claude plan: {percent}% used for {NAMES[name]}; starts again {when}", until=w["resets"]))
    return out
