"""Names and words Chronos should know: how they're written, so it hears them
right, and how they're said, so it says them right (and knows them by their sound).

The list is `words` in the settings, one entry each: "Ngozi", or
"Siobhan = shi-vawn". The names of the notes under People count as well, for
hearing. Whisper is shown them all before every sentence: it then writes three
in four uncommon names correctly where it got one in five, and ordinary speech
comes out the same.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from chronos import gate
from chronos.config import load, save_key
from chronos.log import log
from chronos.speech import normalize

MOST = 200                  # entries kept
SHOWN = 60                  # names Whisper is shown: no worse with 60 than with 16, and there's room for few more
SHOWN_CHARS = 480
_WRITTEN = re.compile(r"^(?=.*[^\W_])[\w .'\u2019&+-]{1,40}$")
_SAID = re.compile(r"^(?=.*[^\W\d_])[\w .,'\u2019-]{1,60}$")

_said: dict[str, str] = {}
_sounds: dict[str, str] = {}
_find: re.Pattern | None = None
ON_CHANGE = None            # told when the list has changed


def split(line: str) -> tuple[str, str]:
    written, _, said = str(line).partition("=")
    return " ".join(written.split()), " ".join(said.split())


def _an_answer(written: str) -> bool:
    """What you say to a question. Whisper mustn't be told to expect it."""
    n = normalize(written)
    return gate.is_yes(n) or n in gate.CLEAR_NO | gate.DETAILS | {"confirm"}


def clean(value) -> list[str]:
    """The list as it's kept, from what you typed. ValueError says what's wrong."""
    out: dict[str, str] = {}
    for line in value.splitlines() if isinstance(value, str) else [str(v) for v in value or []]:
        written, said = split(line)
        if not written and not said:
            continue
        if not _WRITTEN.match(written):
            raise ValueError(f"\u201c{written[:40]}\u201d isn't a name or a word I can listen for")
        if _an_answer(written):
            raise ValueError(f"\u201c{written}\u201d is how you answer my questions, so it stays as it is")
        if "=" in line and not _SAID.match(said):
            raise ValueError(f"write how {written} sounds in ordinary letters, like Siobhan = shi-vawn")
        out[written.lower()] = f"{written} = {said}" if said else written
    if len(out) > MOST:
        raise ValueError(f"that's more than {MOST}")
    return list(out.values())


def _good(value) -> list[str]:
    """The same from a file somebody may have edited: what makes no sense is left out."""
    out = []
    for line in value.splitlines() if isinstance(value, str) else value if isinstance(value, list) else []:
        try:
            out += clean([line]) if isinstance(line, (str, int)) else []
        except ValueError:
            pass
    return out[:MOST]


def lines() -> list[str]:
    """The list, from the settings file: a typed session can add to it too."""
    return _good(load().get("words"))


def ready(entries: list[str] | None = None) -> None:
    """Go by the list as it is now."""
    global _said, _find, _sounds
    said = {w: s for w, s in map(split, lines() if entries is None else entries) if s}
    # one written small is meant however it's written; "Mark" isn't the verb
    how = {k: s for w, s in said.items() for k in {w, w.upper(), *([w[:1].upper() + w[1:]] if w == w.lower() else [])}}
    longest_first = "|".join(re.escape(w) for w in sorted(how, key=len, reverse=True))
    heard = {}
    for w, s in said.items():
        if w[:1].isupper() and " " not in w and len(re.findall(r"[^AIO]", _sound(s))) > 1:      # ("Mia" sounds like half the language)
            heard.setdefault(_sound(s), w)
    _sounds = heard
    _said, _find = how, re.compile(rf"(?<!\w)({longest_first})(?!\w)") if how else None


def keep(entries: list[str]) -> None:
    """Save the list, and go by it from the next sentence on."""
    save_key("words", entries)
    ready(entries)
    if ON_CHANGE is not None:
        ON_CHANGE()


def learn(written: str, said: str = "", drop: bool = False) -> str:
    """Add one, change how it's said, or take it off. Returns what it is now."""
    [entry] = clean([f"{written} = {said}" if said else written]) or [""]
    if not entry:
        raise ValueError("say which word")
    was, kept = "", []
    for line in lines():
        if split(line)[0].lower() == split(entry)[0].lower():
            was = line
        else:
            kept.append(line)
    if drop:
        if not was:
            raise ValueError(f"\u201c{split(entry)[0]}\u201d isn't on the list")
        keep(kept)
        return ""
    if not said and was:
        entry = f"{split(entry)[0]} = {split(was)[1]}" if split(was)[1] else entry
    keep(clean([*kept, entry]))
    return entry


def spoken(text: str) -> str:
    """The sentence as it should sound."""
    find, said = _find, _said
    return find.sub(lambda m: said.get(m.group(1), m.group(1)), text) if find else text


def _sound(word: str) -> str:
    """Roughly how it sounds, as letters: "Shivon" and "shi-vawn" are both XIvOn."""
    s = "".join(c for c in unicodedata.normalize("NFKD", word.lower()) if "a" <= c <= "z")
    s = re.sub(r"(?<=[^aeiouy])e$", "", s) if re.search(r"[aeiouy].*[^aeiouy]e$", s) else s
    for was, now in ((r"t?ch", "C"), (r"sh", "X"), (r"th", "T"), (r"ph", "f"), (r"c(?=[eiy])|z", "s"), (r"ck|[cq]", "k"), (r"x", "ks"),
                     (r"y(?=[aeiou])", "Y"), (r"uh", "A"), (r"aw|au|[ou][aeiouy]*[wh]?", "O"), (r"a[aeiouy]*h?|e[iy]", "A"), (r"[eiy][aeiouy]*h?", "I"),
                     (r"h", ""), (r"(.)\1+", r"\1")):
        s = re.sub(was, now, s)
    return s


def right(text: str, others: set[str] = frozenset()) -> str:
    """What was heard, with a name written as you write it if you've said how
    it sounds: "Shivon" is Siobhan. Only what's written like a name, and isn't
    one of the `others` you know."""
    def one(m: re.Match) -> str:
        before = text[:m.start()].rstrip(" \"\u201c'(")
        if not before or before[-1] in ".!?:\u2026" or m.group().lower() in others:         # (any word has a capital at the start)
            return m.group()
        return _sounds.get(_sound(m.group()), m.group())
    return re.sub(r"(?<![\w'\u2019-])[A-Z][^\W\d_]{2,}(?![\w-])", one, text) if _sounds else text


def people(vault: str | Path) -> list[str]:
    """The names of the notes under People, the ones changed last first."""
    out, vault = [], Path(vault)
    try:
        for folder in vault.iterdir() if vault.is_dir() else []:
            if folder.is_dir() and re.fullmatch(r"(\d+\s*-\s*)?people", folder.name, re.I):
                out += [(p.stat().st_mtime, p.stem) for p in folder.rglob("*.md") if p.stem != folder.name]
    except OSError as e:
        log(f"[words] couldn't look through the People notes: {e!r}")
    names = (" ".join(re.sub(r"\(.*?\)", " ", stem).split()) for _, stem in sorted(out, reverse=True))
    return [n for n in names if _WRITTEN.match(n) and not re.search(r"\d|_", n) and len(n.split()) < 5
            and not _an_answer(n)]


def known(vault: str | Path) -> list[str]:
    """What Whisper is shown: your list, then people."""
    out, room = {}, SHOWN_CHARS
    for name in [split(line)[0] for line in lines()] + people(vault):
        if name.lower() not in out and len(out) < SHOWN and len(name) + 2 <= room:
            out[name.lower()] = name
            room -= len(name) + 2
    return list(out.values())
