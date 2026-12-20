"""Written text -> what a person would actually say.

TTS engines guess at "6:15", "23rd", "$4.50", "38%", "e.g." and "5 km", and
guess differently from each other. Chronos decides instead, in British
register ("half four" is a step too far; "four thirty" is safe), so every
engine says the same thing the same way.

Only unambiguous patterns are touched; anything unclear is left for the
engine. Runs after speech.for_speech (markdown, links and tags are already
gone).
"""
from __future__ import annotations

import re

try:
    from num2words import num2words
except ImportError:      # pragma: no cover - ships with the voice engine
    num2words = None

_MONTHS = ["January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December"]
_MON_ABBR = {m[:3].lower(): m for m in _MONTHS}
_MON_ABBR["sept"] = "September"

_ABBREV = [
    (r"\be\.g\.", "for example"), (r"\bi\.e\.", "that is"), (r"\betc\.", "and so on"),
    (r"\bvs\.?(?=\s)", "versus"), (r"\bapprox\.", "about"), (r"\bmins?\b", "minutes"),
    (r"\bhrs?\b", "hours"), (r"\bsecs?\b", "seconds"), (r"\bw/o\b", "without"),
    (r"\bw/(?=\s)", "with"), (r"\bASAP\b", "as soon as possible"), (r"\bFYI\b", "for your information"),
]
_UNITS = {"km": "kilometres", "kms": "kilometres", "m": "metres", "cm": "centimetres",
          "mm": "millimetres", "kg": "kilograms", "g": "grams", "lb": "pounds", "lbs": "pounds",
          "mph": "miles per hour", "kmh": "kilometres per hour", "km/h": "kilometres per hour",
          "gb": "gigabytes", "mb": "megabytes", "kb": "kilobytes", "tb": "terabytes",
          "ghz": "gigahertz", "mhz": "megahertz", "ms": "milliseconds", "°c": "degrees",
          "°f": "degrees Fahrenheit", "c": "degrees"}


def _w(n, **kw) -> str:
    if num2words is None:
        return str(n)
    try:
        return num2words(n, lang="en", **kw)
    except Exception:
        return str(n)


def _time(h: int, m: int, ampm: str | None) -> str:
    hour = _w(h)
    if m == 0:
        spoken = hour if ampm else f"{hour} o'clock"
    elif m < 10:
        spoken = f"{hour} oh {_w(m)}"
    else:
        spoken = f"{hour} {_w(m)}"
    if ampm:
        spoken += " a.m." if ampm.lower().startswith("a") else " p.m."
    return spoken


def _sub_times(t: str) -> str:
    def hm(mo):
        h, m, ap = int(mo.group(1)), int(mo.group(2)), mo.group(3)
        if h > 23 or m > 59:
            return mo.group(0)
        if not ap and h > 12:           # 24-hour clock: say it the 12-hour way
            ap, h = "pm", h - 12
        return _time(h, m, ap)
    t = re.sub(r"\b(\d{1,2}):(\d{2})\s*([ap]\.?m\.?)?(?![\w:])", hm, t, flags=re.I)
    t = re.sub(r"\b(\d{1,2})\s*([ap])\.?m\.?(?!\w)",
               lambda mo: _time(int(mo.group(1)), 0, mo.group(2)) if int(mo.group(1)) <= 12 else mo.group(0),
               t, flags=re.I)
    return t


def _sub_dates(t: str) -> str:
    def iso(mo):
        y, mth, d = int(mo.group(1)), int(mo.group(2)), int(mo.group(3))
        if not (1 <= mth <= 12 and 1 <= d <= 31):
            return mo.group(0)
        return f"{_MONTHS[mth - 1]} {_w(d, to='ordinal')}, {_w(y, to='year')}"
    t = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", iso, t)

    def mon_day(mo):
        month = _MON_ABBR.get(mo.group(1)[:4].lower().rstrip(".")) or _MON_ABBR.get(mo.group(1)[:3].lower())
        if not month:
            return mo.group(0)
        return f"{month} {_w(int(mo.group(2)), to='ordinal')}"
    t = re.sub(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b(?!:)",
               mon_day, t)
    t = re.sub(r"\b(\d{1,2})(st|nd|rd|th)\b", lambda mo: _w(int(mo.group(1)), to="ordinal"), t)
    return t


def _sub_money(t: str) -> str:
    names = {"$": ("dollar", "dollars", "cent", "cents"), "£": ("pound", "pounds", "pence", "pence"),
             "€": ("euro", "euros", "cent", "cents")}

    def money(mo):
        sym, whole, frac, scale = mo.group(1), mo.group(2).replace(",", ""), mo.group(3), mo.group(4)
        one, many, sub1, subn = names[sym]
        if scale:
            word = {"k": "thousand", "m": "million", "bn": "billion", "b": "billion"}[scale.lower()]
            amount = f"{_w(float(whole + ('.' + frac if frac else '')))}" if frac else _w(int(whole))
            return f"{amount} {word} {many}"
        n = int(whole)
        out = f"{_w(n)} {one if n == 1 else many}"
        if frac and int(frac):
            c = int(frac.ljust(2, "0")[:2])
            out += f" {_w(c)}" if sym == "£" else f" and {_w(c)} {sub1 if c == 1 else subn}"
        return out
    return re.sub(r"([$£€])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?(?:\s?(k|m|bn|b)\b)?", money, t, flags=re.I)


def _sub_numbers(t: str) -> str:
    t = re.sub(r"(\d+(?:\.\d+)?)\s?%", lambda mo: f"{mo.group(1)} percent", t)
    t = re.sub(r"\b(\d{1,3}(?:,\d{3})+)\b", lambda mo: mo.group(1).replace(",", ""), t)

    def unit(mo):
        num, u = mo.group(1), mo.group(2)
        name = _UNITS.get(u.lower())
        if not name:
            return mo.group(0)
        if num in ("1", "1.0") and name.endswith("s") and name != "degrees":
            name = name[:-1]
        return f"{num} {name}"
    return re.sub(r"(\d+(?:\.\d+)?)\s?(km/h|°[cCfF]|km|kms|kg|lbs|lb|mph|kmh|cm|mm|GB|MB|KB|TB|GHz|MHz|ms)\b", unit, t)


def speakable(text: str) -> str:
    t = text
    for pat, rep in _ABBREV:
        t = re.sub(pat, rep, t, flags=re.I)
    t = _sub_times(t)
    t = _sub_dates(t)
    t = _sub_money(t)
    t = _sub_numbers(t)
    t = re.sub(r"\s*->\s*|\s*→\s*", " to ", t)
    t = re.sub(r"(?<=\w)/(?=or\b)", " ", t)          # and/or -> and or
    t = t.replace("~", "about ").replace("#", "number ")
    t = re.sub(r"\b([ap])\.m\.\.", r"\1.m.", t)          # "p.m." ending a sentence
    return re.sub(r"\s+", " ", t).strip()
