"""Turning a model's text stream into things worth saying out loud.

Two jobs: cut the stream into complete sentences the moment they finish (so
the mouth can start before the thought is done), and scrub whatever a TTS
engine would read badly (markdown, URLs, stray tags).
"""
from __future__ import annotations

import re

# Words whose trailing period is not a sentence end.
_ABBREV = {"mr", "mrs", "ms", "dr", "st", "jr", "sr", "vs", "etc", "e.g",
           "i.e", "approx", "no", "fig", "inc", "ltd", "co", "mt", "a.m",
           "p.m", "u.s"}
_END = re.compile(r"[.!?]+[\"')\]]*(?=\s)")
_CLAUSE_END = re.compile(r"[,;:—–]+(?=\s)")


class SentenceStream:
    """Feed text deltas, get back complete sentences.

    The very first piece of a reply may be a clause rather than a sentence
    ("Pick one task, ..." speaks "Pick one task," at once): the first word
    usually lands half a second before the first full stop, and every turn
    starts that much sooner. Short openers ("Going well, thanks.") still wait
    for the sentence so nothing comes out clipped."""

    def __init__(self, min_chars: int = 2, early_clause: bool = True):
        self.buf = ""
        self.min_chars = min_chars
        self.early_clause = early_clause
        self.emitted = False

    def _early(self) -> str | None:
        for m in _CLAUSE_END.finditer(self.buf):
            piece = self.buf[:m.end()].strip()
            if len(piece) >= 12 and len(piece.split()) >= 3:
                self.buf = self.buf[m.end():]
                return piece
        return None

    def feed(self, delta: str) -> list[str]:
        out = self._feed(delta)
        if out:
            self.emitted = True
        elif self.early_clause and not self.emitted and not _END.search(self.buf):
            piece = self._early()
            if piece:
                self.emitted = True
                out = [piece]
        return out

    def _feed(self, delta: str) -> list[str]:
        self.buf += delta
        out: list[str] = []
        start = 0
        for m in _END.finditer(self.buf):
            end = m.end()
            candidate = self.buf[start:end].strip()
            last_word = re.split(r"\s", candidate)[-1].rstrip(".!?\"')]").lower()
            if m.group(0).startswith(".") and last_word in _ABBREV:
                continue
            # "3.5" never matches (needs whitespace after), but "No. 5" might.
            if len(candidate) >= self.min_chars:
                out.append(candidate)
                start = end
        self.buf = self.buf[start:]
        return out

    def flush(self) -> str:
        tail, self.buf = self.buf.strip(), ""
        return tail


_FENCE = re.compile(r"```.*?(```|$)", re.S)
_LINK = re.compile(r"\[([^\]]+)\]\((?:[^)]+)\)")
_URL = re.compile(r"https?://\S+|www\.\S+")
_TAG = re.compile(r"</?[a-zA-Z_][\w:-]*[^>]*>")
_EMPHASIS = re.compile(r"(\*\*|__|\*|_|~~)(?=\S)(.+?)(?<=\S)\1")
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+", re.M)
_HEADING = re.compile(r"^\s*#{1,6}\s*", re.M)
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF]")


def for_speech(text: str) -> str:
    """Make text safe to hand a TTS engine. Never returns markup."""
    t = _FENCE.sub(" ", text)
    t = _LINK.sub(r"\1", t)
    t = _URL.sub("the link", t)
    t = _TAG.sub(" ", t)
    t = _EMPHASIS.sub(r"\2", t)
    t = _HEADING.sub("", t)
    t = _BULLET.sub("", t)
    t = _EMOJI.sub("", t)
    t = t.replace("`", "").replace("|", " ").replace("&", " and ")
    t = re.sub(r"\s*—\s*", ", ", t)          # em dashes read as dead air
    t = re.sub(r"\s+", " ", t).strip()
    return t


def normalize(text: str) -> str:
    """Lowercase, punctuation-free, single-spaced: how spoken commands and
    answers are compared. 'Yes, go ahead!' -> 'yes go ahead'."""
    t = text.lower().replace("-", " ").replace("'", "")
    t = re.sub(r"[^\w\s]", " ", t)
    return " ".join(t.split())
