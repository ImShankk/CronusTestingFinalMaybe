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


def is_quit(text: str, quit_phrases) -> bool:
    n = normalize(text)
    return any(n == normalize(q) for q in quit_phrases)


# Whisper spells the name several ways; accept the ones that sound right. It
# also runs the name into a word that starts with the same sound ("Chrono
# stop"), and writes "Chrono's".
_WAKE = re.compile(r"^\s*(?:(?:hey|hi|hello|okay|ok|yo)[,\s]+)?"
                   r"(?:(?:ch?ron[ou]s|kron[ou]s|chromos|chrono['\u2019]s)(?![a-z])|chrono(?=\s+s))[\s,.!?:;-]*", re.I)


def wake_split(text: str) -> tuple[bool, str]:
    """('Hey Chronos, what time is it?') -> (True, 'what time is it?').
    The name has to open the sentence: 'I read about Chronos' is not a call."""
    m = _WAKE.match(text or "")
    if not m:
        return False, ""
    return True, text[m.end():].strip()
