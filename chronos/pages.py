"""Web pages you've asked Chronos to keep an eye on: "tell me when it's back in
stock", "when it drops below 300", "when that page changes".

Every half hour the page is read from this PC, the way anybody can see it (not
signed in as you), and looked at by plain rules, without Claude. What's found
goes through the heads-ups (watch.py), which decide when you hear about it.

Something only counts once it's been seen twice, two minutes apart, and only
while the page still looks like the page it was: a website's "back in a
moment" doesn't say "sold out" either.

state/pages.json holds the addresses, what each waits for, and fingerprints of
the lines each had at first, never the words themselves.
"""
from __future__ import annotations

import hashlib
import html.parser
import http.client
import ipaddress
import json
import re
import socket
import time
import unicodedata
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit, urlunsplit

from chronos.reminders import LockedJson

EVERY_S = 30 * 60
SURE_S = 2 * 60
LEARN_S = 15 * 60
RETRY_S = (10 * 60, 30 * 60, 60 * 60, 3 * 3600)
SLOWEST_S = 40                   # for the whole page, once it's begun to arrive
UNREAD_S = 24 * 3600             # a page that can't be read for this long is worth mentioning
AGAIN_S = 6 * 3600               # a page that changes all day is news a few times, not every half hour
GIVE_UP_S = 90 * 86400
MAX_PAGES = 12
MAX_BYTES = 3_000_000
MAX_LINES = 1500
SAID = 40                        # more of a page's own words than this is for the card, not to be said out loud


class PageError(Exception):
    """Why it can't be read, or watched for that."""


# ---- fetching --------------------------------------------------------------------------

def address(url: str) -> str:
    """The address as it should be fetched: always the secure one."""
    url = "".join(str(url or "").split())
    if not re.match(r"[a-z][a-z0-9+.-]*:", url, re.I) or re.match(r"[\w.-]+:\d", url):
        url = "https://" + url
    try:
        u = urlsplit(url)
        port, host = u.port, u.hostname
    except ValueError:
        raise PageError("That isn't a web address I can use.") from None
    if u.scheme.lower() not in ("http", "https") or not host or "." not in host or u.username or port not in (None, 80, 443):
        raise PageError("That isn't a web address I can use.")
    return urlunsplit(("https", host, u.path or "/", u.query, ""))


def _public(host: str) -> None:
    """Nothing on your own network: a page there isn't the web, and shouldn't be reached because a page elsewhere says so."""
    try:
        found = {i[4][0].split("%")[0] for i in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)}
    except OSError:
        raise PageError("I can't find that website. Either the address is wrong, or there's no internet.") from None
    if not found or not all(ipaddress.ip_address(a).is_global for a in found):
        raise PageError("That address is inside your own network. I only watch pages on the web.")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _public(urlsplit(address(newurl)).hostname)
        return super().redirect_request(req, fp, code, msg, headers, address(newurl))


def _all_of(r, until: float) -> bytes:
    """What it sends, up to the size limit; a website that sends it a drop at a time doesn't get all day."""
    got = bytearray()
    while len(got) <= MAX_BYTES and (more := r.read1(65536)):
        got += more
        if time.monotonic() > until:
            raise PageError("That website is too slow right now.")
    return bytes(got)


def fetch(url: str, timeout: float = 20) -> str:
    """The page as its website sends it."""
    from chronos.webpush import _tls
    url = address(url)
    _public(urlsplit(url).hostname)
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_tls()), _Redirects())
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; Chronos)", "Accept": "text/html, text/plain;q=0.8",
                                               "Accept-Language": "en", "Accept-Encoding": "identity"})
    try:
        with opener.open(req, timeout=timeout) as r:
            kind, raw = r.headers.get("Content-Type") or "text/html", _all_of(r, time.monotonic() + SLOWEST_S)
            packed = r.headers.get("Content-Encoding") or ""
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            raise PageError("That page isn't there.") from None
        if e.code in (401, 402, 403, 429, 451, 503):
            raise PageError(f"That website doesn't let programs read this page (it answered {e.code}).") from None
        raise PageError(f"That website isn't working right now (it answered {e.code}).") from None
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise PageError(f"I couldn't reach that website ({type(getattr(e, 'reason', e)).__name__}).") from None
    if packed.lower() in ("gzip", "x-gzip"):
        try:
            raw = zlib.decompressobj(31).decompress(raw, MAX_BYTES + 1)
        except zlib.error:
            raise PageError("That website sent something I can't read.") from None
    if len(raw) > MAX_BYTES:
        raise PageError("That page is too big for me to watch.")
    if not re.match(r"\s*(text/|application/(xhtml|json))", kind, re.I):
        raise PageError("That's a file, not a page.")
    m = re.search(r"charset=[\"']?([\w-]+)", kind) or re.search(r"<meta[^>]{0,200}charset=[\"']?([\w-]+)", raw[:4096].decode("latin-1"), re.I)
    try:
        return raw.decode(m[1] if m else "utf-8", errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


# ---- what's on it -------------------------------------------------------------------------

# what a website shows a program instead of the page
_GUARD = re.compile(r"just a moment|access denied|attention required|client challenge|are you a robot|not a robot|verify(ing)? (that )?you are (a )?human|captcha|"
                    r"unusual traffic|checking your browser|(enable|turn on|requires?) (javascript|js|cookies)|disable any ad blockers|pardon our interruption")


@dataclass
class Page:
    title: str = ""
    lines: list[str] = field(default_factory=list)


_BLOCKS = set("p div li ul ol dl dt dd br hr tr table h1 h2 h3 h4 h5 h6 section article header footer nav main aside form button option "
              "label figure figcaption blockquote pre details summary".split())
_UNSEEN = {"script", "style", "noscript", "template", "svg", "iframe"}
_VOID = set("area base br col embed hr img input link meta source track wbr".split())


class _Reader(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.title, self.data = [], [], []
        self.unseen, self.depth, self.in_title, self.in_data = "", 0, False, False
        self.shut = False                            # a tag has just been closed: two links side by side are two words

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.unseen:
            self.depth += tag == self.unseen
            return
        self.in_data = tag == "script" and "ld+json" in str(a.get("type"))
        if self.in_data:
            self.data.append("")
        style = "".join(str(a.get("style") or "").lower().split())
        if tag in _UNSEEN or tag not in _VOID and ("hidden" in a and a["hidden"] != "until-found" or "display:none" in style or "visibility:hidden" in style):
            self.unseen, self.depth = tag, 1
        self.in_title = self.in_title or tag == "title"
        self.out.append("\n" if tag in _BLOCKS else " " if tag in ("td", "th") or self.shut else "")
        self.shut = False

    def handle_startendtag(self, tag, attrs):
        if tag in _BLOCKS and not self.unseen:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if self.unseen:
            if tag == self.unseen:
                self.depth -= 1
                if not self.depth:
                    self.unseen, self.in_data = "", False
            return
        if tag == "title":
            self.in_title = False
        self.out.append("\n" if tag in _BLOCKS else "")
        self.shut = tag in ("a", "span")

    def handle_data(self, data):
        self.shut = False
        if self.in_data:
            self.data[-1] += data
        elif self.in_title:
            self.title.append(data)
        elif not self.unseen:
            self.out.append(data)


def _offers(data) -> list[str]:
    """What a shop's page tells search engines: often the only place the price is before its scripts run."""
    out, todo = [], [(data, "")]
    while todo and len(out) < 20:
        x, name = todo.pop(0)
        if isinstance(x, list):
            todo += [(v, name) for v in x[:50]]
        elif isinstance(x, dict):
            name = str(x.get("name") or name)[:120]
            price, stock = x.get("price") or x.get("lowPrice"), str(x.get("availability") or "").rsplit("/", 1)[-1]
            if price or stock:
                stock = {"InStock": "in stock", "OutOfStock": "out of stock", "SoldOut": "sold out", "PreOrder": "pre-order"}.get(stock, stock)
                money = f"{price} {x.get('priceCurrency') or ''}".strip() if isinstance(price, (str, int, float)) else ""
                out.append(": ".join(p for p in (name, ", ".join(p for p in (f"price {money}" if money else "", stock[:40]) if p)) if p))
            todo += [(v, name) for v in x.values() if isinstance(v, (dict, list))]
    return list(dict.fromkeys(out))


def _fields(data) -> list[str]:
    """A data feed, one "name: value" to a line, in the order it's in: "crate.max_version: 1.0.230"."""
    out, todo = [], [(data, "")]
    while todo and len(out) < MAX_LINES:
        x, name = todo.pop()
        if isinstance(x, (dict, list)):
            inner = x.items() if isinstance(x, dict) else enumerate(x, 1)
            todo += [(v, f"{name}.{k}" if name else str(k)) for k, v in inner][:MAX_LINES][::-1]
        elif x not in (None, ""):
            out.append(f"{name}: {' '.join(str(x).split())[:300]}")
    return out


def read(text: str) -> Page:
    """The words somebody would see on it. PageError if it isn't really the page."""
    if text.lstrip("\ufeff \r\n\t")[:1] in ("{", "["):
        try:
            return Page("a data feed", _fields(json.loads(text.lstrip("\ufeff"))))
        except (ValueError, RecursionError):
            pass
    if not re.search(r"<(html|body|div|p|head|table)\b", text[:200_000], re.I):
        return Page("", [" ".join(x.split()) for x in text.splitlines() if x.strip()][:MAX_LINES])
    r = _Reader()
    try:
        r.feed(text)
        r.close()
    except (AssertionError, ValueError):                 # (hopelessly broken; what was read until there counts)
        pass
    lines = [" ".join(x.split()) for x in "".join(r.out).splitlines()]
    lines = [x for x in lines if x]
    for d in r.data[:10]:
        try:
            lines += _offers(json.loads(d))
        except (ValueError, RecursionError):
            continue
    page = Page(" ".join("".join(r.title).split())[:200], lines[:MAX_LINES])
    if len(lines) < 40 and _GUARD.search(_flat(page.title + " " + " ".join(lines[:12]))):
        raise PageError("That website wants to be sure a person is looking, so I can't watch it.")
    if sum(map(len, lines)) < 80:
        raise PageError("There's hardly anything on that page until its own scripts have run, so I can't see what it says this way.")
    return page


def shown(page: Page, limit: int = 5000) -> str:
    """The page's words, for Claude to check it's the right one."""
    text = "\n".join(page.lines)
    return f"The page now, \u201c{page.title}\u201d:\n" + (text if len(text) <= limit else text[:limit] + "\n(and more)")


# ---- what's looked for -----------------------------------------------------------------------

def _flat(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s)).casefold().replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return " ".join(s.split())


def places(page: Page, words: str) -> list[str]:
    """The lines that say it, as whole words: "in stock" isn't in "in Stockholm"."""
    w = _flat(words)
    p = re.compile((r"(?<!\w)" if w[:1].isalnum() else "") + re.escape(w) + (r"(?!\w)" if w[-1:].isalnum() else ""))
    return [x for x in page.lines if p.search(_flat(x))]


_MONEY = r"(?:[£$€¥₹]|\b(?:gbp|usd|eur|cad|aud|chf|kr|zł)\b)"
_NUM = r"\d{1,3}(?:[ ,.'\u00a0\u202f]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
_PRICE = re.compile(rf"{_MONEY}\s?({_NUM})(?!\d)|(?<![\d.,])({_NUM})(?!\d)\s?{_MONEY}", re.I)
_ANY = re.compile(rf"(?<![\w.,])({_NUM})(?![.,]?\d)(?=(?:k|m|bn)?\b)", re.I)
_BIG = re.compile(r"(?:(k|m|bn)|\s(thousand|million|billion))\b", re.I)          # 8.4k, 1.2 million


def number(s: str) -> float:
    """"1,299.00", "1.299,00" and "1 299" are all the same."""
    s = re.sub(r"[ '\u00a0\u202f]", "", s)
    whole, dec = s, ""
    if m := re.fullmatch(r"(.*)[.,](\d{1,2})", s):
        whole, dec = m[1], m[2]
    return float(re.sub(r"[.,]", "", whole) + ("." + dec if dec else ""))


def amount(page: Page, near: str, before: bool = False) -> tuple[float, str] | None:
    """The price that comes first on the page; or the first price or number after those words, or just before them
    on that line ("8.4k likes"). `before`: the one before them, also when that's a line of its own.
    (value, as it's written there)"""
    def first(text: str, last: bool = False) -> tuple[float, str] | None:
        found = list(_PRICE.finditer(text)) or (list(_ANY.finditer(text)) if near else [])
        if not found:
            return None
        m = found[-1 if last else 0]
        g = next(i for i in range(1, m.re.groups + 1) if m[i])
        big = _BIG.match(text, m.end(g))
        times = {"k": 1e3, "t": 1e3, "m": 1e6, "b": 1e9}[(big[1] or big[2])[0].lower()] if big else 1
        return round(number(m[g]) * times, 2), " ".join(text[m.start():max(m.end(), big.end() if big else 0)].split())
    if not near:
        return first("\n".join(page.lines))
    at = _at(page, near)
    if at is None:
        return None
    i, left, right = at
    if before:
        return first("\n".join([*page.lines[max(0, i - 3):i], left]), last=True)
    return first(right) or first(left, last=True) or first("\n".join(page.lines[i + 1:i + 13]))


def _at(page: Page, near: str) -> tuple[int, str, str] | None:
    """Where those words are: (the line's number, what's before them on it, what's after)."""
    found = places(page, near)
    if not found:
        return None
    line = " ".join(unicodedata.normalize("NFKC", found[0]).split())
    k = _flat(line).find(_flat(near))
    return page.lines.index(found[0]), line[:k], line[k + len(_flat(near)):]


def beside(page: Page, near: str) -> str | None:
    """What it says after those words: the rest of the line, or else the next one."""
    at = _at(page, near)
    if at is None:
        return None
    rest = at[2].strip(" :\u00b7|-\u2013\u2014")
    return (rest or next(iter(page.lines[at[0] + 1:]), ""))[:160]


def _plain(s: str) -> str:
    """A page's own words for the card: words only, no links or layout of its own making."""
    return re.sub(r"[\[\]*_`~<>|#\\]", "", s).replace("://", ": ")


def _marks(page: Page) -> list[list[str]]:
    """Each line's fingerprint, and that of the same line whatever its numbers."""
    h = lambda s: hashlib.sha256(s.encode()).hexdigest()[:10]        # noqa: E731
    seen = {}
    for x in page.lines:
        f = _flat(x)
        seen[h(f)] = h(re.sub(r"\d+", "#", f))
    return [[a, b] for a, b in seen.items()]


def waits_for(p: dict) -> str:
    """"it says “in stock”", "the price drops below 300"."""
    if p.get("says"):
        return f"it says \u201c{p['says']}\u201d"
    if p.get("gone"):
        return f"it no longer says \u201c{p['gone']}\u201d"
    what = f"the number {'before' if p.get('before') else 'after'} \u201c{p['near']}\u201d" if p.get("near") else "the price"
    if p.get("below") is not None:
        return f"{what} drops below {p['below']:g}"
    if p.get("above") is not None:
        return f"{what} goes above {p['above']:g}"
    if p.get("near"):
        return f"what comes after \u201c{p['near']}\u201d changes"
    return "it changes"


def _is_so(p: dict, page: Page) -> tuple[str, str]:
    """(what to say about it, or "" if it isn't so yet; the words of the page that show it)."""
    name = p["name"][:1].upper() + p["name"][1:]
    if p.get("says"):
        at = places(page, p["says"])
        return (f"{name} now says \u201c{p['says']}\u201d.", at[0]) if at else ("", "")
    if p.get("gone"):
        return ("", "") if places(page, p["gone"]) else (f"{name} no longer says \u201c{p['gone']}\u201d.", "")
    if p.get("below") is None and p.get("above") is None:
        there = beside(page, p["near"])
        if there is None:
            raise PageError(f"I can't find \u201c{p['near']}\u201d on that page any more.")
        if _flat(there) == _flat(p["was"]):
            return "", ""
        if there and len(there) <= SAID and len(p["was"]) <= SAID:
            return f"{name} has changed: it was \u201c{p['was']}\u201d, and now it's \u201c{there}\u201d.", ""
        return f"What comes after \u201c{p['near']}\u201d on {p['name']} has changed.", there or "nothing there now"
    got = amount(page, p.get("near") or "", bool(p.get("before")))
    if got is None:
        raise PageError("I can't find the number I was to watch on that page any more.")
    value, written = got
    if p.get("below") is not None and value < p["below"]:
        return f"{name} is down to {written}.", ""
    if p.get("above") is not None and value > p["above"]:
        return f"{name} is up to {written}.", ""
    return "", ""


# ---- the ones being watched ----------------------------------------------------------------------

class Pages(LockedJson):
    def _empty(self) -> dict:
        return {"next_id": 1, "items": []}

    def all(self) -> list[dict]:
        return [p for p in self._read()["items"] if isinstance(p, dict) and p.get("url") and p.get("name")]

    def _change(self, pid: int, fn):
        with self._locked():
            d = self._read()
            p = next((p for p in d["items"] if p.get("id") == pid), None)
            if p is None:
                return None
            out = fn(p, d)
            self._write(d)
            return out

    def add(self, url: str, name: str, page: Page, now: datetime, *, says: str = "", gone: str = "", near: str = "",
            before: bool = False, below: float | None = None, above: float | None = None) -> dict:
        """Start watching. `page` is how it is now; PageError if it can't be watched for that, or it's so already."""
        says, gone, near = (" ".join(str(x or "").split())[:120] for x in (says, gone, near))
        if sum((bool(says), bool(gone), below is not None or above is not None)) > 1 or None not in (below, above):
            raise PageError("One thing at a time: what it should say, what it should stop saying, or one number to pass.")
        name = " ".join(str(name or "").split())[:60] or page.title[:60] or urlsplit(url).hostname
        p = {"url": address(url), "name": name, "says": says, "gone": gone, "near": near, "before": before, "below": below, "above": above,
             "made": now.timestamp(), "ok": now.timestamp(), "base": _marks(page), "noisy": [], "new": None, "was": near and beside(page, near)}
        if p["was"] is None:
            raise PageError(f"I can't see \u201c{near}\u201d on it. Its words are below.")
        if waits_for(p) != "it changes":
            try:
                so, _ = _is_so(p, page)
            except PageError:
                raise PageError("I can't see a price or number there" + (f" beside \u201c{near}\u201d" if near else "") + ". Its words are below.") from None
            if so:
                raise PageError(("It doesn't say \u201c" + gone + "\u201d now, as far as I can read it." if gone else "That's so already: " + so))
        with self._locked():
            d = self._read()
            d["items"] = [x for x in d["items"] if not (x.get("url") == p["url"] and waits_for(x) == waits_for(p))]
            if len(d["items"]) >= MAX_PAGES:
                raise PageError(f"I'm watching {MAX_PAGES} pages already. Stop one first.")
            p["id"] = d["next_id"]
            d["next_id"] += 1
            d["items"].append(p)
            self._write(d)
        return p

    def remove(self, which) -> dict | None:
        """By its number, or its name if only one is called that."""
        with self._locked():
            d = self._read()
            k = _flat(which)
            found = [p for p in d["items"] if str(p.get("id")) == k] or [p for p in d["items"] if _flat(p.get("name") or "") == k] \
                or [p for p in d["items"] if k and k in _flat(p.get("name") or "")]
            if len(found) != 1:
                return None
            d["items"].remove(found[0])
            self._write(d)
            return found[0]

    def looked(self, p: dict, page: Page, now: datetime) -> tuple[dict | None, float]:
        """It's been read. (What there is to tell: {"text", "line"}, or None; when to look again)."""
        t, on, base, noisy = now.timestamp(), dict(_marks(page)), dict(p["base"]), set(p.get("noisy") or [])
        kinds = set(base.values())
        if kinds and len(kinds & set(on.values())) < .25 * len(kinds):      # (whatever its numbers: a list of prices is still that list)
            # another page altogether: an apology, a queue, a sign-in. It isn't an answer
            return self.failed(p, PageError("That page looks quite different now, so I can't tell. It may be worth a look."), now)
        any_change, first, so, shows, diff = waits_for(p) == "it changes", p.get("new"), "", "", {}
        stays = any_change or waits_for(p).startswith("what comes after")          # tells you each time, not once
        # two minutes after the first look, what's different already is what changes by itself. Any later (the PC was off), it may be the news
        learning = not p.get("learned") and t - max(p["made"], p.get("told", 0)) < LEARN_S
        restless = False
        if not any_change:
            try:
                so, shows = _is_so(p, page)
            except PageError as e:
                return self.failed(p, e, now)
            restless = bool(so and stays and learning)
        else:
            diff = {a: b for a, b in [*on.items(), *base.items()] if (a in on) != (a in base) and b not in noisy}
            if learning:                                  # a clock, an advert, a counter
                noisy |= set(diff.values())
                diff = {}
            elif first is not None:                       # what isn't the same both times comes and goes by itself
                noisy |= {b for a, b in [*first.items(), *diff.items()] if (a in first) != (a in diff)}
                diff = {a: b for a, b in diff.items() if a in first and b not in noisy}
                if diff:
                    so = f"{p['name'][:1].upper()}{p['name'][1:]} has changed."
                    line = next((x for x in page.lines if _marks(Page("", [x]))[0][0] in diff), "")
                    shows = f"new on it: \u201c{line[:160]}\u201d" if line else "something is gone from it"
        if stays and t - p.get("told", 0) < AGAIN_S:
            so, diff, first = "", {}, None                # not again already; if it's still so later, then
        twice = first is not None

        def change(q, d):
            if restless:
                d["items"].remove(q)
                return {"text": f"What comes after \u201c{q['near']}\u201d on {q['name']} changes all by itself, so I've stopped watching it.",
                        "line": f"Stopped watching {q['name']}: that part changes all the time"}, EVERY_S
            q.update(ok=t, noisy=sorted(noisy)[-400:], learned=True)
            for k in ("error", "down", "tries", "said_down"):
                q.pop(k, None)
            if not twice and (so or diff):                # once more, to be sure
                q["new"] = dict(list(diff.items())[:400])
                return None, SURE_S
            q["new"] = None
            if not any_change:
                q["base"] = _marks(page)                  # it's still that page; over the weeks the rest of it may change
            if so:
                if any_change:                            # from here on, that's how it is; what flickers is learned afresh
                    q.update(base=_marks(page), learned=False, told=t)
                elif stays:
                    q.update(was=beside(page, q["near"]), told=t)
                else:
                    d["items"].remove(q)                  # that's what you were waiting for
                return {"text": so, "line": so + (f" ({_plain(shows)[:200]})" if shows else "")}, SURE_S
            if t - q["made"] > GIVE_UP_S:
                return self._enough(q, d), EVERY_S
            return None, EVERY_S
        # nothing to write down, as nearly always
        if p.get("learned") and not so and not diff and not twice and not p.get("error") and t - p["made"] <= GIVE_UP_S and t - p["ok"] < 6 * 3600:
            return None, EVERY_S
        return self._change(p["id"], change) or (None, EVERY_S)

    @staticmethod
    def _enough(q: dict, d: dict) -> dict:
        d["items"].remove(q)
        return {"text": f"I've watched {q['name']} for three months, and I've stopped now. Ask again if it still matters.",
                "line": f"Stopped watching {q['name']} after three months"}

    def failed(self, p: dict, e: PageError, now: datetime) -> tuple[dict | None, float]:
        t = now.timestamp()

        def change(q, d):
            if t - q["made"] > GIVE_UP_S:
                return self._enough(q, d), EVERY_S
            q["tries"] = int(q.get("tries") or 0) + 1
            q["error"], q["down"], q["new"] = str(e), q.get("down") or t, None
            wait = RETRY_S[min(q["tries"], len(RETRY_S)) - 1]
            if t - q["down"] >= UNREAD_S and not q.get("said_down"):
                q["said_down"] = True
                return {"text": f"I haven't been able to read {q['name']} for a day, so I could be missing it. {e}", "line": f"{q['name']} can't be read: {e}"}, wait
            return None, wait
        return self._change(p["id"], change) or (None, EVERY_S)


__all__ = ["Page", "PageError", "Pages", "address", "amount", "fetch", "read", "waits_for"]
