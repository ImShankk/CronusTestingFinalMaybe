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
_END = re.compile(r"[.!?…]+[\"'”’)\]*_]*(?=\s)|\n+(?=[ \t]*\S)")      # (a line break ends one too: lists have no full stops)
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
        code = [(m.start(), m.end()) for m in _FENCE.finditer(self.buf)]
        for m in _END.finditer(self.buf):
            end = m.end()
            if any(a < m.start() < b for a, b in code):       # code isn't read out: it goes in one piece, to be dropped
                continue
            candidate = self.buf[start:end].strip()
            last_word = re.split(r"\s", candidate)[-1].rstrip(".!?\"')]").lower()
            if m.group(0).startswith(".") and last_word in _ABBREV:
                after = self.buf[end:].lstrip()[:1]           # "No. 5", or "The answer is no. You..."
                if last_word not in ("no", "co", "inc", "etc") or not (after.isalpha() and after.isupper()):
                    continue
            if re.fullmatch(r"(?:[-*+•#]+|\d+\.)", candidate):       # a list's own "1."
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
# around words, not inside them: 2*3*4 and snake_case_names keep theirs
_EMPHASIS = re.compile(r"(?<!\w)(\*\*|__|\*|_|~~)(?=\S)(.+?)(?<=\S)\1(?!\w)|(?<=\w)(\*\*)(?=\S)(.+?)(?<=\S)\*\*")
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+", re.M)
_HEADING = re.compile(r"^[ \t]*#{1,6}[ \t]+", re.M)
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF]")


def aloud(text: str, most: int = 400) -> list[str]:
    """Something written, in pieces to be read out one after another: its
    sentences, and a very long one in parts."""
    s = SentenceStream(early_clause=False)
    out = []
    for piece in [*s.feed(text.strip() + "\n"), s.flush()]:
        while len(piece) > most:
            cut = max(piece.rfind(c, 0, most) for c in (", ", "; ", ": ")) + 1
            cut = cut if cut > 0 else max(piece.rfind(" ", 0, most), 0) or most
            out.append(piece[:cut].strip())
            piece = piece[cut:]
        out.append(piece.strip())
    return [p for p in out if re.search(r"\w", p)]


def for_speech(text: str) -> str:
    """Make text safe to hand a TTS engine. Never returns markup."""
    t = _FENCE.sub(" ", text)
    t = _LINK.sub(r"\1", t)
    t = _URL.sub("the link", t)
    t = _TAG.sub(" ", t)
    for _ in range(2):                       # (bold with italics in it)
        t = _EMPHASIS.sub(lambda m: m.group(2) or m.group(4), t)
    t = re.sub(r"\*\*|(?<!\w)__|__(?!\w)", "", t)          # half of a pair: the other's in the next sentence
    # a list or a heading has no full stops, and would come out in one breath
    t = re.sub(r"(?<=[^\s.,;:!?])[ \t]*\n(?=\s*(?:[-*+•]|\d+[.)])\s)", ",\n", t)
    t = re.sub(r"(?<=[^\s.,;:!?])[ \t]*\n(?=\s*\S)", ".\n", t)
    t = _HEADING.sub("", t)
    t = _BULLET.sub("", t)
    t = _EMOJI.sub("", t)
    t = t.replace("`", "").replace("|", " ").replace("&", " and ")
    t = re.sub(r"\s*—\s*", ", ", t)          # em dashes read as dead air
    t = re.sub(r"\s+", " ", t).strip()
    return t


def plain(text: str) -> str:
    """The same words to be read on a screen, without the asterisks. Lines and
    code stay as they are."""
    def tidy(t: str) -> str:
        t = _LINK.sub(lambda m: m.group(1) if m.group(1) in m.group(0).split("](")[1] else
                      f"{m.group(1)} ({m.group(0).split('](')[1][:-1]})", t)
        t = re.sub(r"(\*\*|~~)(?=\S)(.+?)(?<=\S)\1", r"\2", t)
        t = re.sub(r"(?<![\w*])\*(?=[^\s*])([^*\n]+?)(?<=[^\s*])\*(?![\w*])", r"\1", t)
        t = re.sub(r"(?<!\S)\*\*(?=\w)|(?<=[^\s*/])\*\*(?!\S)", "", t)          # half of a pair
        t = _HEADING.sub("", t)
        return re.sub(r"^([ \t]*)[-*+]\s+", r"\1• ", t, flags=re.M).replace("`", "")
    out, at = [], 0
    for m in _FENCE.finditer(text):
        out += [tidy(text[at:m.start()]), re.sub(r"^```[^\n]*\n?|\n?```$", "", m.group(0))]
        at = m.end()
    return "".join([*out, tidy(text[at:])])


def to_paste(text: str) -> str:
    """The same as `plain` leaves it, with a table's columns apart by tabs: a
    spreadsheet takes those as cells."""
    out, lines = [], text.split("\n")
    for i, line in enumerate(lines):
        rule = re.fullmatch(r"\s*\|?[\s:|-]*-[\s:|-]*\|?\s*", line) and "|" in line
        if rule and out and "|" in lines[i - 1]:
            out[-1] = _cells(out[-1])
            table = True
            continue
        table = bool(i and table and "|" in line)
        out.append(_cells(line) if table else line)
    return "\n".join(out)


def _cells(line: str) -> str:
    return "\t".join(c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip().strip("|")))


def normalize(text: str) -> str:
    """Lowercase, punctuation-free, single-spaced: how spoken commands and
    answers are compared. 'Yes, go ahead!' -> 'yes go ahead'."""
    t = text.lower().replace("-", " ").replace("'", "")
    t = re.sub(r"[^\w\s]", " ", t)
    return " ".join(t.split())
