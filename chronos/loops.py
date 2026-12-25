"""Noticing when Claude goes round in circles.

Now and then it presses the same button five times because nothing happened,
or runs the same search again hoping for more. Each go costs time and plan,
and pressing something over and over in somebody's app can do harm. So every
session counts, one turn at a time:

  - the same call with the same result, three times (looking: six): the next
    is refused, with a word on what to do instead;
  - the same button or field failing or changing nothing three times, however
    the attempts were worded: the same;
  - something you've just said no to isn't asked again.

Doing something new counts as progress and starts the counting again, so
"change the code, run the tests" can go on as long as it needs. Only
fingerprints are kept, and only until the next turn.
"""
from __future__ import annotations

import hashlib
import json
import re

from chronos import risk

DOING, LOOKING = 3, 6
# Waiting for something is meant to look the same until it doesn't.
_WAITS = {"BashOutput", "TaskOutput", "KillShell", "TodoWrite", "ToolSearch", "TaskList", "TaskGet", "current_time", "mark_step",
          "update_plan", "list_tasks", "media"}
_SLEEPS = re.compile(r"\b(sleep|timeout /t|start-sleep|wait-process|--watch|-wait)\b", re.I)
_LOOKS = {"read_window", "look_at_screen", "list_windows", "computer_health", "weather", "read_calendar", "list_folder", "find_files", "list_reminders",
          "list_routines", "read_lists", "memory_search", "review_memory", "press_keys", "point_at"}

AGAIN = ("You've done exactly this {n} times now with the same result, so once more won't help. Look at what's really there, "
         "try a different way, or tell the person what's in the way.")
STUCK = ("That's {n} tries at \u201c{what}\u201d without anything changing. Stop trying it. Look at the window again to see "
         "what's really there (a box may be open in front), try another way in, or tell the person what's in the way.")
SAID_NO = ("They've just said no to exactly this. Don't ask again: go on without it, or ask what they'd like instead.")


def _mark(v) -> str:
    return hashlib.sha1(json.dumps(v, sort_keys=True, default=str, ensure_ascii=False).encode("utf-8", "replace")).hexdigest()[:16]


def _aim(name: str, ti: dict) -> str:
    """What a hand is reaching for: the window and the first part named, so
    that three wordings of one attempt count as one."""
    if name == "use_window":
        steps = ti.get("steps")
        first = steps[0] if isinstance(steps, list) and steps and isinstance(steps[0], dict) else {}
        what = str(first.get("name") or "")
    elif name == "click":
        what = str(ti.get("target") or "")
    else:
        return ""
    return " ".join(what.casefold().split()) and f"{name}|{str(ti.get('window') or '').casefold()}|{' '.join(what.casefold().split())}"


class Loops:
    def __init__(self):
        self.fresh()

    def fresh(self) -> None:
        """You've said something new, so everything may be tried again."""
        self.same: dict[str, list] = {}         # a call -> [its last result, how many times running]
        self.open: dict[str, int] = {}          # a call -> times asked for since it last ran
        self.missed: dict[str, int] = {}        # a button -> tries that changed nothing
        self.no: set[str] = set()               # what you've said no to

    @staticmethod
    def _key(tool: str, ti: dict) -> tuple[str, str]:
        return tool.split("__")[-1], f"{tool}|{_mark(ti)}"

    def said_no(self, tool: str, ti: dict) -> None:
        self.no.add(self._key(tool, ti)[1])

    def before(self, tool: str, ti: dict) -> str:
        """Why this call shouldn't run, or ""."""
        name, key = self._key(tool, ti)
        if key in self.no:
            return SAID_NO
        if name in _WAITS or _SLEEPS.search(str(ti.get("command") or "")):
            return ""
        aim = _aim(name, ti)
        if aim and self.missed.get(aim, 0) >= DOING:
            return STUCK.format(n=self.missed[aim], what=aim.split("|")[-1])
        most = LOOKING if name in _LOOKS or tool in risk.READ_ONLY else DOING
        times = self.same.get(key, ["", 0])[1]
        if times >= most or self.open.get(key, 0) >= most:
            return AGAIN.format(n=max(times, self.open.get(key, 0)))
        self.open[key] = self.open.get(key, 0) + 1
        return ""

    def after(self, tool: str, ti: dict, result, failed: bool = False) -> None:
        name, key = self._key(tool, ti)
        self.open.pop(key, None)
        aim, said = _aim(name, ti), result if isinstance(result, str) else json.dumps(result, default=str, ensure_ascii=False)
        bad = failed or '"is_error": true' in said or "Nothing in the window looks different" in said
        if aim:
            self.missed[aim] = self.missed.get(aim, 0) + 1 if bad else 0
        mark, was = _mark(said), self.same.get(key)
        looks = name in _LOOKS or tool in risk.READ_ONLY
        if was and was[0] != mark or was is None and not bad and not looks:
            # the same look shows something else now, or it did something it hadn't done: that's getting somewhere
            self.same.clear()
            self.missed = {k: n for k, n in self.missed.items() if k == aim}
        self.same[key] = [mark, was[1] + 1 if was and was[0] == mark else 1]
