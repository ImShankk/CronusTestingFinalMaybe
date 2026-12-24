"""The voice console: exact phrases, said alone, that control the session
itself rather than going to the model. Exact on purpose, so an ordinary
sentence that happens to contain "stop" never hangs up on you.
"""
from __future__ import annotations

import re

from chronos.speech import normalize

VERBS: dict[str, tuple[str, ...]] = {
    "stop":    ("stop", "stop talking", "be quiet", "quiet", "shush",
                "cancel", "never mind", "nevermind", "hold on", "stop stop", "please stop", "stop please",
                "okay stop", "ok stop", "shut up", "enough", "thats enough", "wait", "wait wait", "wait a second",
                "wait a minute", "hold on a second", "hold on a sec", "hang on", "hang on a second", "one second",
                "one sec", "just a second"),
    # "stop" is only ever about what Chronos is saying or answering
    "canceltask":  ("cancel the task", "stop the task", "cancel that task", "stop that task", "cancel my task",
                    "stop my task", "cancel task", "stop task", "cancel the background task",
                    "stop the background task"),
    "cancelall":   ("cancel all tasks", "stop all tasks", "cancel all the tasks", "stop all the tasks",
                    "cancel everything", "stop everything"),
    "time":    ("what time is it", "whats the time", "what is the time",
                "time check", "what time is it now"),
    "date":    ("whats the date", "what is the date", "whats todays date",
                "what is todays date", "what day is it", "what day is it today"),
    "deep":    ("think harder", "deep mode", "think deeply", "effort high"),
    "quick":   ("quick mode", "fast mode", "think faster", "effort low"),
    "open":    ("hands free", "go hands free", "hands free mode", "open mic",
                "open the mic"),
    "wake":    ("wake word mode", "wake word", "listen for my name",
                "wake mode"),
    "ptt":     ("push to talk", "push to talk mode", "back to push to talk"),
    "answers":  ("listen for my answer", "listen for my answers", "listen after you ask", "listen after you ask me something"),
    "noanswers": ("stop listening for my answer", "stop listening for my answers", "dont listen for my answer", "dont listen for my answers"),
    "noask":   ("stop asking for permission", "stop asking permission",
                "stop asking", "auto approve", "auto approve mode",
                "turn off permission checks"),
    "ask":     ("start asking again", "ask for permission again", "ask first",
                "ask before acting"),
    "forget":  ("forget my approvals", "forget approvals", "forget my permissions",
                "forget permissions", "reset permissions", "reset my approvals"),
    "clear":   ("clear the session", "fresh start", "start fresh",
                "new session", "clear context"),
    "compact": ("compact the session", "compact context", "compact memory"),
}

_INDEX = {normalize(p): verb for verb, phrases in VERBS.items() for p in phrases}


def match(text: str) -> str | None:
    return _INDEX.get(normalize(text))


# ("read it" and "read that" are more likely about something just talked about)
_READ_OUT = re.compile(r"^(?:please |can you |could you )?read (?:out )?(?:this|what i(?: have|ve)? (?:selected|highlighted|marked)|"
                       r"(?:the )?(?:selection|selected (?:text|words|part)))(?: (?:text|part|bit|paragraph|page|email|article))?"
                       r"(?: (?:out|aloud|out loud|to me|for me|out to me|aloud to me|out loud to me))*(?: please)?$")
_COPY = re.compile(r"^(?:please |can you |could you )?(?:copy (?:that|it|your answer|the answer|your reply|what you said|the card|that card)"
                   r"(?: (?:to|on|onto) (?:the|my) clipboard)?|put (?:that|it|your answer|the answer|the card) (?:on|in|onto) (?:the|my) clipboard)"
                   r"(?: (?:for me|please))*$")


def read_out(text: str) -> bool:
    """"Read this to me": what's selected, in Chronos's voice."""
    return bool(_READ_OUT.match(normalize(text)))


def copy_that(text: str) -> bool:
    """"Copy that": the last answer or card, onto the clipboard."""
    return bool(_COPY.match(normalize(text)))


_COPY_AFTER = re.compile(r"\b(?:copy|put|stick|get|pop|save|have) (?:.+ )?(?:to|on|onto|in|into) (?:the|my) clipboard(?: (?:for me|please|too|as well))*$")


def copy_after(text: str) -> bool:
    """"Write a reply to that and put it on my clipboard": what comes out is
    to be copied. "Don't", or a question about it, isn't."""
    n = normalize(text)
    return bool(_COPY_AFTER.search(n)) and not re.search(r"\b(?:dont|do not|never|not)\b|^(?:did|have|is|are|was|what|whats|why|how)\b", n)


_FEW = {"a": 1, "an": 1, "one": 1, "a couple of": 2, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10,
        "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty five": 45, "fifty": 50}
_AGAIN = re.compile(r"^(?:please )?(?:snooze|remind me again|again)(?: (?:it|that|this|the reminder|that reminder))?"
                    r"(?: (?:for|in)? ?(half an|\d{1,3}|" + "|".join(sorted(_FEW, key=len, reverse=True)) +
                    r") (minutes?|mins?|hours?)| (tomorrow))?(?: please)?$")


def again(text: str) -> str:
    """"Snooze", "remind me again in an hour": when, as clock.parse_when takes
    it, or "tomorrow". "" if it's anything else ("snooze until five" is for
    Claude). Only means something just after a reminder."""
    n = normalize(text)
    m = _AGAIN.match(n)
    if not m or n in ("again", "please again", "again please"):
        return ""
    many, unit, tomorrow = m.groups()
    if tomorrow:
        return "tomorrow"
    if not many:
        return "10 minutes"
    if many == "half an":
        return "30 minutes" if unit.startswith("hour") else ""
    many = _FEW.get(many) or int(many)
    return f"{many} {'hours' if unit.startswith('hour') else 'minutes'}" if many else ""


def is_quit(text: str, quit_phrases) -> bool:
    n = normalize(text)
    return any(n == normalize(q) for q in quit_phrases)


# Whisper spells the name several ways; accept the ones that sound right. It
# also runs the name into a word that starts with the same sound ("Chrono
# stop"), and writes "Chrono's".
_WAKE = re.compile(r"^\s*(?:(?:hey|he|hi|hello|okay|ok|yo)[,\s]+|(?:he|e|i)(?=ch?ron|kron))?"
                   r"(?:(?:ch?ron[ou]s|kron[ou]s|chromos|chrono['\u2019]s)(?![a-z])|chrono(?=\s+s))[\s,.!?:;-]*", re.I)


def wake_split(text: str) -> tuple[bool, str]:
    """('Hey Chronos, what time is it?') -> (True, 'what time is it?').
    The name has to open the sentence: 'I read about Chronos' is not a call."""
    m = _WAKE.match(text or "")
    if not m:
        return False, ""
    return True, text[m.end():].strip()
