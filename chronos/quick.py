"""Timers and quiet time asked for in so many words: "set a timer for ten
minutes", "how long is left?", "don't disturb me until four".

These are worked out here, without Claude: at once, also when there's no
internet, and without using any of your plan. Only a sentence that is that and
nothing else counts; anything more ("...and then play some music") goes to
Claude, which has the same things as tools.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from chronos import clock

LONGEST_S = 24 * 3600
FOCUS_S = 3600                  # "focus mode", without saying how long


@dataclass
class Quick:
    do: str                     # timer, left, cancel, more, focus, focus over
    seconds: int = 0
    label: str = ""             # what the timer is for
    all: bool = False


_SOFT = re.compile(r"^(?:(?:hey|okay|ok|please|now|can you|could you|would you|will you|i need|i want|id like|let me have|"
                   r"go ahead and|just) )+|(?: (?:please|thanks|thank you|now|for me))+$")
_NAME = r"([a-z][a-z' ]{0,40}?)"
_THE = r"(?:the |my |a |some )?"
_SET = [re.compile(p) for p in (
    rf"(?:set|start|make|run|put on|begin|give me)? ?(?:me )?(?:an? |another |the |my )?(?:{_NAME} )?timer (?:for |of )?(?P<span>.+?)"
    rf"(?: (?:for|called|named) {_THE}(?P<name>.+))?",
    rf"(?:set|start|make|run|put on|begin|give me)? ?(?:me )?(?:an? |another )?(?:{_NAME} )?timer (?:for|called|named) {_THE}(?P<name>.+?) "
    rf"(?:for|of|at) (?P<span>.+)",
    r"(?:time|count ?down)(?: from| for)?() (?P<span>.+)")]
_SET_BEFORE = re.compile(rf"(?:(?:set|start|make|run|put on|begin|give me) )?(?:me )?(?:another )?(.+) timer(?: (?:for|called|named) {_THE}(.+))?")
_WHICH = rf"(?:(?:all the|all my|all of my|both my|the|my|that|this|all|both|every) )?(?:{_NAME} )?timers?"
_LEFT = re.compile(rf"(?:how (?:much )?(?:time|long|much) (?:is |have i got |do i have |do we have )?(?:left|remaining)"
                   rf"(?: (?:on|in|for|of) {_WHICH})?|(?:how is|how are|hows) {_WHICH}(?: doing)?|check {_WHICH}|"
                   rf"(?:whats|what is) left (?:on|of) {_WHICH})")
_CANCEL = re.compile(rf"(?:cancel|stop|end|turn off|clear|delete|remove|kill|switch off|dismiss) {_WHICH}")
_MORE = re.compile(rf"(?:add|give (?:me|it)|put)(?: another| an extra)? (?P<span>.+?)(?: (?:to|on) {_WHICH})?")
_QUIET = r"(?:focus|do not disturb|dont disturb me|dont disturb|quiet|no interruptions|leave me alone)(?: mode| time| session)?"
_FOCUS = re.compile(rf"(?:(?:start|begin|set|turn on|go into|enter|switch on|i want to|lets) )?(?:an? |my )?(?:(?P<first>.+?) (?:of )?)?{_QUIET}"
                    rf"(?: (?P<how>for|until|till|til) (?P<when>.+))?")
_FOCUS_OVER = re.compile(rf"(?:end|stop|turn off|cancel|exit|leave|switch off|finish) (?:the |my )?{_QUIET}|"
                         r"(?:im|i am) (?:done|finished) focusing|you can (?:talk|interrupt me|disturb me) again")
_NOTHING = {"new", "quick", "short", "little", "countdown", "simple", "second", "other", "another", "cooking", "kitchen", "one"}


def _said(text: str) -> str:
    t = re.sub(r"(?<!\d)[.:]|[.:](?!\d)|[^\w\s.:]", " ", text.lower().replace("-", " ").replace("'", "").replace("\u2019", ""))
    t = " ".join(t.split())
    while (less := _SOFT.sub("", t)) != t:
        t = less
    return t


def _label(*found) -> str | None:
    """What it's for, or None if that's more than a name."""
    name = next((f.strip() for f in found if f and f.strip()), "")
    name = re.sub(r"^(?:the|my|a|some) ", "", name)
    words = name.split()
    if not name or name in _NOTHING:
        return ""
    if len(words) > 3 or {"and", "then", "to", "that", "when", "until", "for"} & set(words) or clock.span(name) \
            or name.startswith(("set ", "start ", "how ", "what ", "why ", "is ", "did ", "does ")):
        return None
    return name


def match(text: str, now: datetime) -> Quick | None:
    t = _said(text or "")
    if not t or len(t) > 120:
        return None
    if _FOCUS_OVER.fullmatch(t):
        return Quick("focus over")
    if m := _FOCUS.fullmatch(t):
        first, how, when = m["first"], m["how"], m["when"]
        if not when:
            seconds = clock.span(first) if first else 0 if t in ("quiet", "leave me alone") else FOCUS_S
        elif first:
            seconds = 0
        elif how == "for":
            seconds = clock.span(when)
        else:
            at = clock.next_time(when, now)
            seconds = round((at - now).total_seconds()) if at else 0
        return Quick("focus", seconds) if seconds and 60 <= seconds <= LONGEST_S else None
    if m := _LEFT.fullmatch(t):
        name = _label(*m.groups())
        return Quick("left", label=name) if name is not None else None
    if m := _CANCEL.fullmatch(t):
        name = _label(*m.groups())
        return Quick("cancel", label=name, all=t.endswith("timers")) if name is not None else None
    m = _MORE.fullmatch(re.sub(r" more\b", "", t))
    if m and (t.startswith("add ") or " more" in t or "timer" in t):                # not "give me a minute"
        seconds, name = clock.span(m["span"]), _label(m[2])
        if seconds and seconds <= LONGEST_S and name is not None:
            return Quick("more", seconds, name)
    for p in _SET:
        if m := p.fullmatch(t):
            seconds = clock.span(m["span"])
            name = _label(m[1], m.groupdict().get("name"))
            if seconds and seconds <= LONGEST_S and name is not None:
                return Quick("timer", seconds, name)
    if m := _SET_BEFORE.fullmatch(t):                    # "a two minute egg timer": where the time stops is where it stops making sense
        words = m[1].split()
        for i in range(len(words), 0, -1):
            first = " ".join(words[:i])
            seconds = clock.span(first) or clock.span(re.sub(r"^an? ", "", first))
            if seconds and seconds <= LONGEST_S:
                name = _label(" ".join(words[i:]), m[2])
                return Quick("timer", seconds, name) if name is not None else None
    return None


def timer_name(seconds: int, label: str = "") -> str:
    """"pasta timer", "10 minute timer"."""
    label = " ".join(str(label or "").split()).strip(" .!?")
    if label.lower() in ("", "timer", "a timer", "the timer"):
        return f"{clock.spoken_span(seconds, each=True)} timer"
    return label if label.lower().endswith("timer") else f"{label} timer"
