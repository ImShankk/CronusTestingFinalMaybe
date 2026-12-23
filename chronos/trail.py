"""Where this conversation's web addresses came from.

Opening a page looks harmless, but the address itself is a message: a page,
an email or a document that tricks Chronos into opening
https://somewhere.example/?d=<your bank email> has sent that text to whoever
owns somewhere.example. So an address is only opened without asking when it
can't be carrying anything of yours:

  low     exactly as a web search returned it; a site you named yourself; or
          a well-known reference site whose owner isn't going to pass it on
  medium  any other site (asked once per site, then remembered)
  high    an address with a lot packed into it, or one on your own network
          (asked every time)

The trail lasts as long as the conversation and is never saved.
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import unquote, urlsplit

from chronos.risk import HIGH, LOW, MEDIUM, Risk

# Sites whose visitors can't be read by whoever wrote a page or an email.
# Kept to what briefings and everyday questions need; everything else is
# asked about once.
WELL_KNOWN = ("wikipedia.org", "wikimedia.org", "wiktionary.org", "bbc.co.uk", "bbc.com", "weather.gov",
              "metoffice.gov.uk", "open-meteo.com", "wttr.in", "timeanddate.com", "docs.python.org",
              "developer.mozilla.org", "learn.microsoft.com", "support.microsoft.com", "support.apple.com",
              "support.google.com", "premierleague.com", "uefa.com", "fifa.com")
MAX_FOUND = 3000
# Looking something up on these: long, but it goes to them and nobody else.
_LOOKUPS = re.compile(r"^(www\.|m\.)?(youtube\.com/(results|watch|playlist)|google\.[a-z.]{2,6}/(search|maps)|bing\.com/(search|maps)|"
                      r"duckduckgo\.com/|open\.spotify\.com/|amazon\.[a-z.]{2,6}/s|wikipedia\.org/)(?=[/?]|$)|^duckduckgo\.com/\?", re.I)

_LOCAL = re.compile(r"(^|\.)(localhost|local|internal|intranet|lan|home|corp|home\.arpa|ts\.net)$", re.I)
_SAID = re.compile(r"(?<![@\w.-])(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,24})(?![\w@-])", re.I)
_URL_FIELD = re.compile(r'"url"\s*:\s*"(https?://[^"\s]+)"')


def _norm(url: str) -> str:
    """The same page written two ways compares equal (#fragments are never
    sent, http is upgraded to https)."""
    u = urlsplit(url.strip())
    query = f"?{u.query}" if u.query else ""
    return f"{(u.hostname or '').lower()}{u.path.rstrip('/')}{query}"


def _under(host: str, sites) -> bool:
    return any(host == s or host.endswith("." + s) for s in sites)


def carries(url: str) -> bool:
    """Is enough packed into this address to smuggle something out?"""
    u = urlsplit(url)
    path, query = unquote(u.path), unquote(u.query)
    if len(query) > 40 or len(path) + len(query) > 250:
        return True
    if any(len(label) > 30 for label in (u.hostname or "").split(".")):
        return True
    for part in path.split("/"):
        if len(part) > 120 or len(max(re.split(r"[-_.,\s]", part), key=len)) > 32:
            return True
    return False


def _results(response) -> list[str]:
    """The result links in a search's answer. Only the engine's own list
    counts, never an address in the text written about it."""
    if isinstance(response, str):
        return _URL_FIELD.findall(response)
    out, todo = [], [response]
    while todo:
        x = todo.pop(0)
        if isinstance(x, dict):
            if isinstance(x.get("url"), str):
                out.append(x["url"])
            todo += [v for v in x.values() if isinstance(v, (dict, list))]
        elif isinstance(x, list):
            todo += [v for v in x if isinstance(v, (dict, list))]
    return [u for u in out if u.startswith(("http://", "https://"))]


class Trail:
    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.found: dict[str, None] = {}        # pages searches returned, oldest first
        self.said: set[str] = set()             # sites you named
        self.outside = ""                       # the first tool that brought in words from outside (risk.outside)
        self.resumed = False                    # picked up from before a restart: what it read then isn't known

    def heard(self, text: str) -> None:
        """Something you said or typed (never a page's or an email's words)."""
        self.said.update(m.group(1).lower() for m in _SAID.finditer(text or ""))

    def searched(self, tool_input: dict | None, response) -> None:
        """A web search came back: its results can be opened."""
        asked = unquote(" ".join(str(v) for v in (tool_input or {}).values()))
        for url in _results(response):
            # a result is something the search found, not something it was given
            if unquote(url.split("://", 1)[1]) in asked:
                continue
            self.found[_norm(url)] = None
        while len(self.found) > MAX_FOUND:
            self.found.pop(next(iter(self.found)))

    def judge_opening(self, url: str) -> Risk | None:
        """Opening a page in your own browser is asked about once per site.
        But once something from outside has been read, an address with a lot
        packed into it may be that something talking: asked every time."""
        url = url.strip()
        if not (self.outside or self.resumed) or not re.match(r"https?:", url, re.I) or not carries(url):
            return None
        host = (urlsplit(url).hostname or "").lower()
        if _norm(url) in self.found or _under(host, WELL_KNOWN) or _under(host, self.said) or \
                _LOOKUPS.search(_norm(url)):
            return None
        return Risk(HIGH, "puts a lot of detail into a web address, which that site would see", True)

    def judge(self, url: str) -> Risk:
        try:
            u = urlsplit(str(url or "").strip())
            host = (u.hostname or "").lower().rstrip(".")
            named_port = u.port not in (None, 80, 443)
        except ValueError:
            host = ""
        if not host or u.scheme.lower() not in ("http", "https"):
            return Risk(HIGH, "opens a web address I can't make sense of")
        try:
            ipaddress.ip_address(host)
            return Risk(HIGH, "reaches a machine by its network address")
        except ValueError:
            pass
        last = host.rsplit(".", 1)[-1]
        if "." not in host or _LOCAL.search(host) or not (last.isalpha() or last.startswith("xn--")):
            return Risk(HIGH, "reaches something on your own network")
        if u.username or u.password or named_port:
            return Risk(HIGH, "opens an unusual web address")
        if _norm(url) in self.found or _under(host, WELL_KNOWN):
            return Risk(LOW, "only looks")
        if carries(url):
            return Risk(HIGH, "puts a lot of detail into a web address, which that site would see")
        if _under(host, self.said):
            return Risk(LOW, "only looks")
        return Risk(MEDIUM, "opens a page that didn't come from a search")
