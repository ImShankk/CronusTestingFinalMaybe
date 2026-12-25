"""The weather now, and the forecast, for a place by name.

From Open-Meteo (open-meteo.com): free for personal use, no account, no key.
All it's sent is the name of the place, and then where on the map that is.
What it answers is numbers, so an unattended routine may look here even after
reading things that keep it from opening web pages.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from urllib.parse import urlencode

from chronos import pages

SEARCH = "https://geocoding-api.open-meteo.com/v1/search?"
FORECAST = "https://api.open-meteo.com/v1/forecast?"
FRESH_S = 10 * 60
MAX_DAYS = 10
WAIT_S = 10
FAHRENHEIT = {"US", "BS", "BZ", "KY", "LR", "PW", "FM", "MH"}

# the World Meteorological Organisation's numbers for the weather
WORDS = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
         51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "light freezing drizzle", 57: "freezing drizzle",
         61: "light rain", 63: "rain", 65: "heavy rain", 66: "light freezing rain", 67: "freezing rain",
         71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains",
         80: "light showers", 81: "showers", 82: "violent showers", 85: "light snow showers", 86: "heavy snow showers",
         95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with heavy hail"}

_lock = threading.Lock()
_kept: dict[str, tuple[float, dict]] = {}            # address -> (when, what it answered)


class WeatherError(Exception):
    """Why there's no forecast, in words to pass on."""


class Unreachable(WeatherError):
    """The service is down, or this PC isn't online."""


def _ask(base: str, fresh_s: float, **what) -> dict:
    url = base + urlencode(what)
    with _lock:
        at, had = _kept.get(url, (0.0, None))
    if had is not None and time.monotonic() - at < fresh_s:
        return had
    for left in (1, 0):
        try:
            got = json.loads(pages.fetch(url, timeout=WAIT_S))
            break
        except pages.PageError as e:
            if not left:
                said = "" if str(e).startswith("I couldn't reach") else f" {e}"
                raise Unreachable(f"I couldn't reach the weather service just now.{said}") from None
            time.sleep(.5)
        except ValueError:
            raise WeatherError("The weather service sent something I can't read.") from None
    if not isinstance(got, dict) or got.get("error"):
        raise WeatherError("The weather service couldn't answer that.")
    with _lock:
        if len(_kept) > 40:
            _kept.clear()
        _kept[url] = (time.monotonic(), got)
    return got


def where(place: str) -> dict:
    """The best match for "Portland, Maine": the town is looked up, and what
    follows it picks between those of the same name."""
    town, *rest = [p.strip() for p in " ".join(str(place or "").split())[:80].split(",") if p.strip()] or [""]
    if not town:
        raise WeatherError("Which place? Give a town or city.")
    found = [r for r in _ask(SEARCH, 86400, name=town, count=10, language="en", format="json").get("results") or []
             if isinstance(r, dict) and isinstance(r.get("latitude"), (int, float)) and isinstance(r.get("longitude"), (int, float))]
    if not found:
        raise WeatherError(f"I can't find a place called {town}. Try the nearest town, on its own.")

    def fits(r: dict) -> int:
        names = {str(r.get(k) or "").casefold() for k in ("admin1", "admin2", "country", "country_code")}
        return sum(p.casefold() in names for p in rest)
    return max(found, key=fits)                       # (the first of equals: they come most likely first)


def _name(r: dict) -> str:
    bits = [str(r.get(k) or "")[:60] for k in ("name", "admin1", "country")]
    return ", ".join(b for i, b in enumerate(bits) if b and b not in bits[:i])


def _hour(t: datetime) -> str:
    return t.strftime("%I:%M %p" if t.minute else "%I %p").lstrip("0")


def _much(v: float) -> str:
    return f"{v:.0f}" if v >= 9.5 else f"{v:.1f}".removesuffix(".0")


class _Said:
    """One answer, in the units it was asked in."""

    def __init__(self, got: dict, fahrenheit: bool, mph: bool):
        self.got, self.deg = got, "°F" if fahrenheit else "°C"
        self.speed, self.deep, self.fallen = "mph" if mph else "km/h", "in" if fahrenheit else "cm", "in" if fahrenheit else "mm"
        self.felt, self.gusty = (5 if fahrenheit else 3), (25 if mph else 40)

    def temp(self, v, unit: bool = True) -> str:
        return f"{round(v)}{self.deg if unit else ''}"

    @staticmethod
    def column(table: dict, key: str, i: int):
        col = table.get(key)
        return col[i] if isinstance(col, list) and i < len(col) else None

    def now(self) -> str:
        c = self.got["current"]
        t = c["temperature_2m"]
        out = [f"{WORDS.get(c.get('weather_code'), 'weather unknown')}, {self.temp(t)}"]
        if (f := c.get("apparent_temperature")) is not None and abs(f - t) >= self.felt:
            out.append(f"feels like {self.temp(f)}")
        if (w := c.get("wind_speed_10m")) is not None:
            g = c.get("wind_gusts_10m") or 0
            out.append(f"wind {round(w)} {self.speed}" + (f" gusting to {round(g)}" if g >= self.gusty else ""))
        return ", ".join(out)

    def day(self, i: int) -> str:
        d = self.got["daily"]
        hi, lo = self.column(d, "temperature_2m_max", i), self.column(d, "temperature_2m_min", i)
        code = self.column(d, "weather_code", i)
        out = [WORDS.get(code, "weather unknown")]
        if hi is not None and lo is not None:
            out.append(f"high {self.temp(hi)}, low {self.temp(lo)}")
            cold, hot = self.column(d, "apparent_temperature_min", i), self.column(d, "apparent_temperature_max", i)
            if cold is not None and lo - cold >= self.felt:
                out.append(f"feels as cold as {self.temp(cold)}")
            if hot is not None and hot - hi >= self.felt:
                out.append(f"feels as hot as {self.temp(hot)}")
        if (p := self.column(d, "precipitation_probability_max", i)) is not None and p >= 10:
            snow, wet = self.column(d, "snowfall_sum", i) or 0, self.column(d, "precipitation_sum", i) or 0
            much = f" (about {_much(snow)} {self.deep})" if snow >= .3 else \
                f" (about {_much(wet)} {self.fallen})" if wet >= (.1 if self.fallen == "in" else 1) else ""
            out.append(f"{round(p)}% chance of {'snow' if snow >= .3 else 'rain or snow' if snow else 'rain'}{much}")
        if (g := self.column(d, "wind_gusts_10m_max", i) or 0) >= self.gusty:
            out.append(f"gusts to {round(g)} {self.speed}")
        up, down = self.column(d, "sunrise", i), self.column(d, "sunset", i)
        if i == 0 and up and down:
            out.append(f"sun {_hour(datetime.fromisoformat(up))} to {_hour(datetime.fromisoformat(down))}")
        return ", ".join(out)

    def hours(self, day: str, after: datetime) -> str:
        """Every third hour of what's left of that day."""
        h, out = self.got.get("hourly") or {}, []
        for i, t in enumerate(h.get("time") or []):
            at = datetime.fromisoformat(t)
            temp = self.column(h, "temperature_2m", i)
            if not t.startswith(day) or at <= after or at.hour % 3 or temp is None or at.hour < 6 and at.date() != after.date():
                continue
            p = self.column(h, "precipitation_probability", i) or 0
            out.append(f"{_hour(at)} {self.temp(temp, False)}\u00b0 {WORDS.get(self.column(h, 'weather_code', i), '')}".rstrip()
                       + (f" {round(p)}%" if p >= 20 else ""))
        return "; ".join(out)


def look(place: str, days: int = 2, units: str = "") -> str:
    """Now, and `days` days from today, in lines for Claude to say it from."""
    at = where(place)
    country = str(at.get("country_code") or "").upper()
    fahrenheit = units == "imperial" or units != "metric" and country in FAHRENHEIT
    mph = fahrenheit or not units and country == "GB"
    got = _ask(FORECAST, FRESH_S, latitude=at["latitude"], longitude=at["longitude"], timezone="auto", forecast_days=days,
               current="temperature_2m,apparent_temperature,weather_code,wind_speed_10m,wind_gusts_10m",
               hourly="temperature_2m,precipitation_probability,weather_code",
               daily="weather_code,temperature_2m_max,temperature_2m_min,apparent_temperature_max,apparent_temperature_min,"
                     "precipitation_sum,snowfall_sum,precipitation_probability_max,wind_gusts_10m_max,sunrise,sunset",
               temperature_unit="fahrenheit" if fahrenheit else "celsius", wind_speed_unit="mph" if mph else "kmh",
               precipitation_unit="inch" if fahrenheit else "mm")
    s = _Said(got, fahrenheit, mph)
    try:
        now = datetime.fromisoformat(got["current"]["time"])
        out = [f"{_name(at)}. Now ({_hour(now)} there): {s.now()}."]
        for i, d in enumerate(got["daily"]["time"][:days]):
            date = datetime.fromisoformat(d)
            which = ("Today, ", "Tomorrow, ")[i] if i < 2 else ""
            out.append(f"{which}{date:%A} {date.day} {date:%B}: {s.day(i)}.")
            if i < 2 and (by := s.hours(d, now)):
                out.append(f"  By the hour: {by}.")
    except (KeyError, TypeError, ValueError, AttributeError):
        raise WeatherError("The weather service sent something I can't read.") from None
    return "\n".join([*out, "(From Open-Meteo.)"])
