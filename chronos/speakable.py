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
_MONTH = {m[:3].lower(): m for m in _MONTHS}
# whole names or the usual short ones, and nothing else that starts the same:
# "Maybe 10 minutes" isn't May the tenth, nor "Marked 5 emails" March the fifth
_MON = ("Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
        "Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?")
_DAYS = {"Mon": "Monday", "Tue": "Tuesday", "Tues": "Tuesday", "Wed": "Wednesday", "Thu": "Thursday",
         "Thur": "Thursday", "Thurs": "Thursday", "Fri": "Friday", "Sat": "Saturday", "Sun": "Sunday"}
_PER = {"hr": "hour", "h": "hour", "hour": "hour", "min": "minute", "sec": "second", "day": "day",
        "wk": "week", "week": "week", "mo": "month", "month": "month", "yr": "year", "year": "year",
        "night": "night", "person": "person", "mile": "mile", "kg": "kilogram", "lb": "pound"}

_ABBREV = [
    (r"\be\.g\.", "for example"), (r"\bi\.e\.", "that is"), (r"\betc\.", "and so on"),
    (r"\bvs\.?(?=\s)", "versus"), (r"\bapprox\.", "about"), (r"\bw/o\b", "without"),
    (r"\bw/(?=\s)", "with"), (r"\bASAP\b", "as soon as possible"), (r"\bFYI\b", "for your information"),
    (r"\bmins\b", "minutes"), (r"\bhrs\b", "hours"), (r"\bsecs\b", "seconds"),
]
_UNITS = {"km": "kilometres", "kms": "kilometres", "m": "metres", "cm": "centimetres",
          "mm": "millimetres", "kg": "kilograms", "g": "grams", "lb": "pounds", "lbs": "pounds",
          "mph": "miles per hour", "kmh": "kilometres per hour", "km/h": "kilometres per hour",
          "gb": "gigabytes", "mb": "megabytes", "kb": "kilobytes", "tb": "terabytes",
          "ghz": "gigahertz", "mhz": "megahertz", "ms": "milliseconds", "°c": "degrees",
          "°f": "degrees Fahrenheit", "°": "degrees", "min": "minutes", "hr": "hours", "sec": "seconds",
          "minutes": "minutes", "hours": "hours", "seconds": "seconds"}
_ONE = {"feet": "foot"}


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
        if h > 23 or m > 59 or mo.group(1) == "0":      # (0:30 is how long something takes)
            return mo.group(0)
        if not ap and h > 12:           # 24-hour clock: say it the 12-hour way
            ap, h = "pm", h - 12
        elif not ap and h == 0:
            ap, h = "am", 12
        return _time(h, m, ap)
    # "9-5pm", "9:00 – 17:00", "9 AM - 1 PM"
    t = re.sub(r"\b(\d{1,2}(?::\d{2})?\s?(?:[ap]\.?m\.?)?)\s?[-–]\s?(?=\d{1,2}(?::\d{2}(?!\d)|\s?[ap]\.?m\b))", r"\1 to ",
               t, flags=re.I)
    t = re.sub(r"\b(\d{1,2}):(\d{2})\s*([ap]\.?m\.?)?(?![\w:])", hm, t, flags=re.I)
    t = re.sub(r"\b(\d{1,2})\s*([ap])\.?m\.?(?!\w)",
               lambda mo: _time(int(mo.group(1)), 0, mo.group(2)) if int(mo.group(1)) <= 12 else mo.group(0),
               t, flags=re.I)
    return t


def _sub_days(t: str) -> str:
    """"Mon", "Sat" and "Sun" are words too: only next to a date, a time or another day."""
    days = "|".join(_DAYS)
    t = re.sub(rf"\b({days})\.?(?=,?\s+(?:\d|(?:{_MON})\b)|\s?[-–]\s?(?:{days})\b)", lambda mo: _DAYS[mo.group(1)], t)
    return re.sub(rf"(?<=day)\s?[-–]\s?({days})(?:day)?\b", lambda mo: f" to {_DAYS[mo.group(1)]}", t)


def _sub_dates(t: str) -> str:
    def iso(mo):
        y, mth, d = int(mo.group(1)), int(mo.group(2)), int(mo.group(3))
        if not (1 <= mth <= 12 and 1 <= d <= 31):
            return mo.group(0)
        return f"{_MONTHS[mth - 1]} {_w(d, to='ordinal')}, {_w(y, to='year')}"
    t = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", iso, t)

    def day(mo, month, first, last=None):
        days = [int(d) for d in (first, last) if d]
        if not all(1 <= d <= 31 for d in days):
            return mo.group(0)
        return f"{_MONTH[month[:3].lower()]} " + " to ".join(_w(d, to="ordinal") for d in days)
    span = r"(\d{1,2})(?:st|nd|rd|th)?(?:\s?[-–]\s?(\d{1,2})(?:st|nd|rd|th)?)?"

    def the_day(mo):                                  # 25 Dec, the 4th of July
        days = [int(d) for d in mo.groups()[:2] if d]
        if not all(1 <= d <= 31 for d in days):
            return mo.group(0)
        return " to ".join(f"the {_w(d, to='ordinal')}" for d in days) + f" of {_MONTH[mo.group(3)[:3].lower()]}"
    t = re.sub(rf"\b(?:the\s+)?{span}\s+(?:of\s+)?({_MON})\b(?:\.(?=\s+[^A-Z\s]))?(?!\.?\s+\d{{1,2}}\b(?!:))", the_day, t)
    t = re.sub(rf"\b({_MON})\.?\s+{span}\b(?!:\d)", lambda mo: day(mo, *mo.groups()), t)
    t = re.sub(r"\b(\d{1,4})(st|nd|rd|th)\b", lambda mo: _w(int(mo.group(1)), to="ordinal"), t)
    return t


def _sub_money(t: str) -> str:
    names = {"$": ("dollar", "dollars", "cent", "cents"), "£": ("pound", "pounds", "pence", "pence"),
             "€": ("euro", "euros", "cent", "cents")}

    def money(mo):
        sym, whole, frac, scale = mo.group(1), mo.group(2).replace(",", ""), mo.group(3), mo.group(4)
        one, many, sub1, subn = names[sym]
        if scale:
            word = {"k": "thousand", "m": "million", "bn": "billion", "b": "billion"}.get(scale.lower(), scale.lower())
            amount = f"{_w(float(whole + ('.' + frac if frac else '')))}" if frac else _w(int(whole))
            return f"{amount} {word} {many}"
        n = int(whole)
        if not n and frac and int(frac):
            c = int(frac.ljust(2, "0")[:2])
            return f"{_w(c)} {sub1 if c == 1 else subn}"
        out = f"{_w(n)} {one if n == 1 else many}"
        if frac and int(frac):
            c = int(frac.ljust(2, "0")[:2])
            out += f" {_w(c)}" if sym == "£" else f" and {_w(c)} {sub1 if c == 1 else subn}"
        return out
    # $10-20 and $10-$20: "ten to twenty dollars"
    t = re.sub(r"([$£€])(\d+)\s?[-–]\s?\1?(\d+(?:\.\d+)?)(?!\w)",
               lambda mo: f"{_w(int(mo.group(2)))} to {mo.group(1)}{mo.group(3)}", t)
    t = re.sub(r"([$£€])(\d+\.\d{3,})\b", lambda mo: f"{mo.group(2)} {names[mo.group(1)][1]}", t)       # $0.003 each
    return re.sub(r"([$£€])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2})(?!\d))?"
                  r"(?:\s?(k|m|bn|b|thousand|million|billion|trillion)\b)?", money, t, flags=re.I)


def _sub_numbers(t: str) -> str:
    t = re.sub(r"(\d+(?:\.\d+)?)\s?%", lambda mo: f"{mo.group(1)} percent", t)
    # the voice leaves these out altogether, without a word: "it's -3°" came out as "it's degrees"
    t = re.sub(r"(?<![^\s(])[-−](?=\d)", "minus ", t)                    # (not the dash in 555-1234)
    t = re.sub(r"\b([1-9]\d*)\s?[x×]\s?(?=[1-9]\d*\b)", r"\1 by ", t)    # 2x2, 1920x1080

    def span(mo):                                                          # 3-4 days, pages 12–15
        a, b = mo.group(1), mo.group(2)
        if re.search(r"\bbetween\s+$", mo.string[:mo.start()], re.I):
            return f"{a} and {b}"
        return f"{a} to {b}" if float(a) < float(b) else mo.group(0)
    t = re.sub(r"(?<![\w.,/-])(\d{1,4}(?:\.\d+)?)\s?[-–]\s?(\d{1,4}(?:\.\d+)?)(?![\w,/-]|\.\d)(?!\s?[-–]\s?\d)", span, t)

    def unit(mo):
        an, num, gap, u = mo.groups()
        name = _UNITS.get(u.lower())
        if not name:
            return mo.group(0)
        if (num in ("1", "1.0") or an or gap == "-") and name.endswith("s") and u != "°" and name != "degrees":
            name = name[:-1]                                               # 1 minute, a 5-minute job
        elif an and name.startswith("miles") or num == "1" and name.startswith("miles"):
            name = "mile" + name[5:]
        return f"{an or ''}{num}{gap if gap == '-' else ' '}{name}"
    return re.sub(r"(\b[Aa]n?\s+)?(?<![\d.])(\d+(?:\.\d+)?)(\s?|-)(km/h|°[cCfF]?|km|kms|kg|lbs|lb|mph|kmh|cm|mm|GB|MB|KB|TB|"
                  r"GHz|MHz|ms|min|minutes|hr|hours|sec|seconds)(?!\w)", unit, t)


_FRACTION = {"1/2": "half", "1/3": "a third", "2/3": "two thirds", "1/4": "a quarter", "3/4": "three quarters"}
_PHONE = re.compile(r"(?<![\w.])(?:(?:\+\d{1,3}[ .-]?)?\(?\d{3}\)?[ .-])?\d{3}[.-]\d{4}(?!\w)|"
                    r"(?<![\w.])\+\d{1,3}(?:[ .-]?\(?\d{2,4}\)?){2,4}(?!\w)|\(\d{3}\) ?\d{3} \d{4}(?!\w)")
_FILE = re.compile(r"(?<=\w)\.(?=(?:json|py|txt|md|pdf|docx?|xlsx?|pptx?|csv|png|jpe?g|gif|exe|zip|html?|js|bat|log|mp[34]|"
                   r"com|org|net|io|dev|co\.uk|uk|ca)\b)")


def _sub_figures(t: str) -> str:
    """Numbers that aren't amounts: phone numbers, halves, marks, heights."""
    def phone(mo):
        groups = re.findall(r"\d+", mo.group(0))
        return ("plus " if "+" in mo.group(0) else "") + ", ".join(" ".join(g) for g in groups)
    t = _PHONE.sub(phone, t)
    t = re.sub(r"\b(\d+) (1/2|1/3|2/3|1/4|3/4)(?![\w/])",
               lambda mo: f"{mo.group(1)} and {_FRACTION[mo.group(2)].replace('half', 'a half')}", t)
    t = re.sub(r"(?<![\d/.])(1/2|1/3|2/3|1/4|3/4)(?= [a-z])", lambda mo: _FRACTION[mo.group(1)], t)
    t = re.sub(r"(?<![\d/.])(\d+(?:\.\d+)?)/(5|10|100)(?![\d/])",
               lambda mo: f"{mo.group(1)} out of {mo.group(2)}" if float(mo.group(1)) <= int(mo.group(2)) else mo.group(0), t)
    t = re.sub(r"\b(\d)['′]\s?(\d{1,2})(?:[\"”″]|'')?(?!\w)", r"\1 foot \2", t)                     # 6'2"
    return re.sub(r"\b(\d+)h(?:\s?(\d{1,2})m)?\b",                                                    # 2h 15m
                  lambda mo: f"{mo.group(1)} hr" + (f" {mo.group(2)} min" if mo.group(2) else ""), t)


# C:\\Users\\sam\\Documents\\budget 2026.xlsx, \\\\server\\share\\x, ~/notes/plan.md, notes/2026/plan.md: only the last part is worth hearing
_PATHS = (re.compile(r"(?<![\w\\])(?:[A-Za-z]:|\\)\\(?:[^\\/:*?\"<>|]+\\)*(?=[^\\/:*?\"<>|\s])"),
          re.compile(r"(?<![\w/.:~<])~?/(?:[\w.@+-]+/)+(?=[\w.])"),
          re.compile(r"(?<![\w/\\.:@-])(?:[\w.-]+[/\\])+(?=[\w-]+\.(?:json|py|txt|md|pdf|docx?|xlsx?|pptx?|csv|png|jpe?g|gif|"
                     r"exe|zip|html?|js|bat|log|mp[34])\b)"))
_CODE = re.compile(r"(?<![\w-])(?=[0-9a-f-]*\d)(?=[0-9a-f-]*[a-f])[0-9a-f]{4,}(?:[0-9a-f]{6,}|(?:-[0-9a-f]{4,}){2,})(?![\w-])", re.I)
_RAISED = dict(zip("\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207b", "0123456789-"))
_LOWERED = str.maketrans("\u2080\u2081\u2082\u2083\u2084\u2085\u2086\u2087\u2088\u2089", "0123456789")
_HALVES = {"\u00bd": "1/2", "\u2153": "1/3", "\u2154": "2/3", "\u00bc": "1/4", "\u00be": "3/4"}
_AREA = {"km": "kilometres", "m": "metres", "cm": "centimetres", "mm": "millimetres", "ft": "feet", "in": "inches", "mi": "miles"}


def _sub_maths(t: str) -> str:
    """Sums as you'd say them. The voice drops most of these signs without a
    word, so "10 \u00f7 4" came out as "ten four"."""
    t = t.translate(_LOWERED)
    t = re.sub(r"(\d)?([\u00bd\u2153\u2154\u00bc\u00be])", lambda mo: f"{mo.group(1)} " * bool(mo.group(1)) + _HALVES[mo.group(2)], t)
    t = re.sub(r"(?<=\d)(\s?)(km|cm|mm|ft|mi|in|m)([\u00b2\u00b3]|\^[23])(?!\w)",
               lambda mo: (" square " if mo.group(3)[-1] in "2\u00b2" else " cubic ") + _AREA[mo.group(2)], t)

    def power(mo):
        n = "".join(_RAISED.get(c, c) for c in mo.group(1)).strip("^()")
        return {"2": " squared", "3": " cubed"}.get(n, f" to the power of {n.replace('-', 'minus ')}")
    t = re.sub(r"(?<=[\w)])([\u2070\u00b9\u00b2\u00b3\u2074-\u2079\u207b]+|\^(?:\d+|[a-z]\b|\(?-\d+\)?))", power, t)
    t = re.sub(r"\u221a\s?(?=[\w(])", "the square root of ", t)
    t = re.sub(r"(?<=\d)\u03c0", " pi", t).replace("\u03c0", "pi").replace("\u221e", "infinity")
    sum_ = "=" in t or re.search(r"[\u00f7\u2264\u2265\u2260]|\d\s\u2212\s\d", t)
    if sum_:                                        # otherwise 1920 \u00d7 1080 is a size, and 3 - 4 a stretch
        t = re.sub(r"(?<=[\w)])\s?\u00d7\s?(?=[\w(])|(?<=\d)\sx\s(?=\d)", " times ", t)
        t = re.sub(r"(?<=[\w)])\s[-\u2212\u2013]\s(?=[\d(]|[a-z]\b)|(?<=[\w)])\u2212(?=[\w(])", " minus ", t)
    t = re.sub(r"\s?\u00f7\s?", " divided by ", t)
    t = re.sub(r"(?<=[\w)])\s\+\s(?=[\w(])|(?<=\d)\+(?=\d)", " plus ", t)
    t = re.sub(r"\s?\u00b1\s?", " plus or minus ", t)
    t = re.sub(r"(?<=[\w)%])\s?(?:\u2264|<=)\s?", " is at most ", t)
    t = re.sub(r"(?<=[\w)%])\s?(?:\u2265|>=)\s?", " is at least ", t)
    t = re.sub(r"\s?(?:\u2260|!=)\s?", " isn't equal to ", t)
    t = re.sub(r"(?<=[\w)])\s?\u2248\s?", " is about ", t).replace("\u2248", "about ")
    t = re.sub(r"(?<=[\d)])\s<\s(?=[\w(])|(?<=\b[a-z])\s<\s(?=\d)", " is less than ", t)
    t = re.sub(r"(?<=[\d)])\s>\s(?=[\d(])|(?<=\b[a-z])\s>\s(?=\d)", " is more than ", t)
    t = re.sub(r"(?<![\w<])<\s?(?=[$\u00a3\u20ac]?\d(?!$|[.!?\s]*$))", "under ", t)
    t = re.sub(r"(?<![\w>-])>\s?(?=[$\u00a3\u20ac]?\d)", "over ", t)
    t = re.sub(r"(?<=\w)\s[>\u203a]\s(?=[A-Z])", ", ", t)                # Settings > System > Display
    return re.sub(r"(?<=[\w)%])\s?(?<![=<>!])=(?!=)\s?(?=[\w(\u2212$\u00a3\u20ac-])", " equals ", t)


def speakable(text: str) -> str:
    t = text
    for path in _PATHS:
        t = path.sub("", t)
    t = re.sub(r"(?<!\w)([A-Za-z]):\\(?!\w)", lambda mo: f"drive {mo.group(1).upper()}", t)
    t = _sub_maths(_CODE.sub("a long code", t))
    t = re.sub(r"(\d(?:[\d.,]*\s?(?!km/)[a-z]*)?)\s?/\s?(" + "|".join(_PER) + r")\b(?!/)",       # $15/hr, 2 hours/day
               lambda mo: f"{mo.group(1)} per {_PER[mo.group(2)]}", t)
    for pat, rep in _ABBREV:
        t = re.sub(pat, rep, t, flags=re.I)
    t = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", lambda mo: mo.group(0).replace("@", " at ").replace(".", " dot "), t)
    t = re.sub(r"\b([CF])#", r"\1 sharp", t)
    t = _FILE.sub(" dot ", t)
    t = _sub_figures(t)
    t = _sub_days(t)
    t = _sub_times(t)
    t = _sub_dates(t)
    t = _sub_money(t)
    t = _sub_numbers(t)
    t = re.sub(r"\s*->\s*|\s*→\s*", " to ", t)
    t = re.sub(r"(?<=\w)/(?=or\b)", " ", t)          # and/or -> and or
    t = re.sub(r"~\s?(?=[$£€]?\w)", "about ", t)
    t = re.sub(r"#(?=\d)", "number ", t).replace("#", "")
    t = re.sub(r"(?<=\d)\s?\*\s?(?=\d)", " times ", t)
    t = re.sub(r"\b(\d+(?:\.\d+)?)x(?!\w)", r"\1 times", t)              # 3x faster
    t = re.sub(r"(?<=[^\W_])_+(?=[^\W_])", " ", t)                          # snake_case
    t = re.sub(r"\b([ap])\.m\.\.", r"\1.m.", t)          # "p.m." ending a sentence
    return re.sub(r"\s+", " ", t).strip()
