"""The forecast: the right place, the right units, and never a guess."""
import asyncio
import json
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest

from chronos import pages, risk, routines, tasks, tools, weather

TOWNS = [
    {"id": 1, "name": "Portland", "latitude": 45.5, "longitude": -122.7, "country_code": "US", "timezone": "America/Los_Angeles",
     "population": 652503, "country": "United States", "admin1": "Oregon", "admin2": "Multnomah"},
    {"id": 2, "name": "Portland", "latitude": 43.7, "longitude": -70.3, "country_code": "US", "timezone": "America/New_York",
     "population": 66881, "country": "United States", "admin1": "Maine", "admin2": "Cumberland"},
    {"id": 3, "name": "Portland", "latitude": 50.5, "longitude": -2.4, "country_code": "GB", "country": "United Kingdom", "admin1": "England"}]


def forecast(days, start="2026-12-25", now="10:15"):
    """What the service answers, with the shape and names it uses."""
    first = datetime.fromisoformat(start)
    dates = [(first + timedelta(days=i)).date().isoformat() for i in range(days)]
    hours = [f"{d}T{h:02d}:00" for d in dates for h in range(24)]
    return {"latitude": 43.7, "longitude": -70.3, "utc_offset_seconds": -18000, "timezone": "America/New_York",
            "current_units": {"temperature_2m": "°C"},
            "current": {"time": f"{start}T{now}", "interval": 900, "temperature_2m": -6.4, "apparent_temperature": -12.1,
                        "weather_code": 71, "wind_speed_10m": 21.4, "wind_gusts_10m": 44.6},
            "hourly": {"time": hours, "temperature_2m": [-5.0 - i % 24 / 4 for i in range(len(hours))],
                       "precipitation_probability": [70 if i % 24 >= 15 else 5 for i in range(len(hours))],
                       "weather_code": [73 if i % 24 >= 15 else 3 for i in range(len(hours))]},
            "daily": {"time": dates, "weather_code": [73, 0, 63][:days] + [3] * (days - 3),
                      "temperature_2m_max": [-4.6, -0.2, 6.5][:days] + [2.0] * (days - 3),
                      "temperature_2m_min": [-14.5, -9.0, 1.0][:days] + [-1.0] * (days - 3),
                      "apparent_temperature_max": [-9.0, -4.0, 5.0][:days] + [0.0] * (days - 3),
                      "apparent_temperature_min": [-22.3, -11.0, None][:days] + [-3.0] * (days - 3),
                      "precipitation_sum": [2.4, 0.0, 11.2][:days] + [0.0] * (days - 3),
                      "snowfall_sum": [3.22, 0.0, 0.0][:days] + [0.0] * (days - 3),
                      "precipitation_probability_max": [83, 0, 95][:days] + [None] * (days - 3),
                      "wind_gusts_10m_max": [51.1, 20.0, 30.0][:days] + [10.0] * (days - 3),
                      "sunrise": [f"{d}T07:11" for d in dates], "sunset": [f"{d}T16:09" for d in dates]}}


@pytest.fixture
def sky(monkeypatch):
    """The service, kept in the test. `asked` is every address it was sent."""
    class Sky:
        asked, down, say = [], 0, None

        def fetch(self, url, timeout=0):
            self.asked.append(url)
            if self.down:
                self.down -= 1
                raise pages.PageError("I couldn't reach that website (timeout).")
            if self.say is not None:
                return self.say
            q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
            if "search" in url:
                hits = [t for t in TOWNS if t["name"].lower() == q["name"].lower()]
                return json.dumps({"generationtime_ms": .4, **({"results": hits} if hits else {})})       # no key at all when there's none
            return json.dumps(forecast(int(q["forecast_days"])))
    s = Sky()
    s.asked = []
    monkeypatch.setattr(pages, "fetch", s.fetch)
    monkeypatch.setattr(weather, "_kept", {})
    monkeypatch.setattr(weather.time, "sleep", lambda s: None)
    return s


def asked(sky, i=-1):
    return {k: v[0] for k, v in parse_qs(urlsplit(sky.asked[i]).query).items()}


def test_today_and_tomorrow_in_words(sky):
    said = weather.look("Portland, Maine", units="metric")
    assert said.splitlines() == [
        "Portland, Maine, United States. Now (10:15 AM there): light snow, -6°C, feels like -12°C, wind 21 km/h gusting to 45.",
        "Today, Friday 25 December: snow, high -5°C, low -14°C, feels as cold as -22°C, 83% chance of snow (about 3.2 cm), "
        "gusts to 51 km/h, sun 7:11 AM to 4:09 PM.",
        "  By the hour: 12 PM -8° overcast; 3 PM -9° snow 70%; 6 PM -10° snow 70%; 9 PM -10° snow 70%.",
        "Tomorrow, Saturday 26 December: clear, high 0°C, low -9°C.",
        "  By the hour: 6 AM -6° overcast; 9 AM -7° overcast; 12 PM -8° overcast; "
        "3 PM -9° snow 70%; 6 PM -10° snow 70%; 9 PM -10° snow 70%.",
        "(From Open-Meteo.)"]
    assert (asked(sky)["latitude"], asked(sky)["longitude"]) == ("43.7", "-70.3")


def test_more_days_are_shorter(sky):
    lines = weather.look("Portland", 5).splitlines()
    assert len(lines) == 9 and lines[5].startswith("Sunday 27 December: rain, high") and "95% chance of rain" in lines[5]


@pytest.mark.parametrize("place, units, temp, wind", [
    ("Portland", "", "fahrenheit", "mph"), ("Portland, England", "", "celsius", "mph"),
    ("Portland, Oregon", "metric", "celsius", "kmh"), ("Portland, United Kingdom", "imperial", "fahrenheit", "mph")])
def test_units_are_the_persons_or_the_countrys(sky, place, units, temp, wind):
    weather.look(place, units=units)
    assert (asked(sky)["temperature_unit"], asked(sky)["wind_speed_unit"]) == (temp, wind)


def test_sleet_isnt_called_snow(sky):
    got = forecast(2)
    got["daily"]["snowfall_sum"][0], got["daily"]["precipitation_sum"][0] = .07, 3.6            # what Reykjavik had on Christmas Day
    said = weather._Said(got, False, False).day(0)
    assert "83% chance of rain or snow (about 3.6 mm)" in said


def test_only_the_place_is_sent(sky):
    weather.look("Portland, Maine")
    assert len(sky.asked) == 2 and "Maine" not in "".join(sky.asked)
    assert all(u.startswith(("https://geocoding-api.open-meteo.com/", "https://api.open-meteo.com/")) for u in sky.asked)


def test_asking_again_doesnt_go_out_again_for_a_while(sky, monkeypatch):
    weather.look("Portland, Maine")
    weather.look("Portland, Maine")
    assert len(sky.asked) == 2
    at = weather.time.monotonic() + weather.FRESH_S + 1
    monkeypatch.setattr(weather.time, "monotonic", lambda: at)
    weather.look("Portland, Maine")
    assert len(sky.asked) == 3                              # the forecast, not where the town is


def test_no_forecast_is_said_as_that(sky):
    for place, says in (("Nowhereville", "can't find a place called Nowhereville"), ("  ,, ", "Which place?")):
        with pytest.raises(weather.WeatherError, match=says):
            weather.look(place)
    sky.down = 1                                            # once is a hiccup
    assert "Now (" in weather.look("Portland")
    weather._kept.clear()
    sky.down = 2
    with pytest.raises(weather.WeatherError, match="couldn't reach the weather service"):
        weather.look("Portland")
    for junk in ("<html>", "[]", '{"error": true, "reason": "no"}'):
        weather._kept.clear()
        sky.say = junk
        with pytest.raises(weather.WeatherError):
            weather.look("Portland")


@pytest.mark.parametrize("gone", ["current", "daily", "hourly"])
def test_a_half_answer_never_breaks_it(sky, gone):
    whole = forecast(2)
    del whole[gone]
    town = weather.where("Portland")
    weather._kept.clear()
    sky.fetch, was = None, sky.fetch
    pages.fetch = lambda url, timeout=0: was(url) if "search" in url else json.dumps(whole)
    if gone == "hourly":
        assert "By the hour" not in weather.look("Portland") and town
    else:
        with pytest.raises(weather.WeatherError, match="can't read"):
            weather.look("Portland")


def _call(**args):
    r = asyncio.run(tools.weather.handler(args))
    return r["content"][0]["text"], r.get("is_error", False)


def test_the_tool(sky):
    text, bad = _call(place="Portland, Maine", days="1", units="Metric")
    assert not bad and "Today" in text and "Tomorrow" not in text and "°C" in text
    assert _call(place="Portland", days="soon")[1] and _call(place="Nowhereville")[1] and _call()[1]
    assert _call(place="Portland", days=99)[0].count("December") == 7 and asked(sky)["forecast_days"] == "10"


def test_a_routine_may_look_even_after_reading_email():
    """The morning briefing couldn't: a web page's address can carry things out, a town's name can't be sent anywhere of a page's choosing."""
    r = risk.classify("mcp__chronos__weather", {"place": "Portland"}, vault_dir="/v")
    assert r.tier == risk.LOW and risk.decide(r, auto=False, background=True) == "allow"
    assert tools.weather in tools.ROUTINE_SAFE and tools.weather in tools.TASK_SAFE and tools.weather in tools.SAFE_TOOLS
    assert not risk.outside("mcp__chronos__weather", {}, "/v")
    assert "weather" in tasks._FREE
    assert "weather tool" in routines.BRIEFING
