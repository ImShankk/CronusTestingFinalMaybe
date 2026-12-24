"""Timers and quiet time in so many words (quick.py), and the lengths and
times said in them (clock.py)."""
from datetime import datetime

import pytest

from chronos import clock, quick

NOW = datetime(2026, 12, 24, 14, 20, tzinfo=clock.zone("America/Denver"))


@pytest.mark.parametrize("said, seconds, again", [
    ("25 minutes", 1500, "25 minutes"), ("an hour and a half", 5400, "1 hour and 30 minutes"), ("1 hour 30", 5400, None),
    ("one hour thirty", 5400, None), ("ninety seconds", 90, "90 seconds"), ("half an hour", 1800, "30 minutes"),
    ("three quarters of an hour", 2700, "45 minutes"), ("1.5 hours", 5400, None), ("two and a half minutes", 150, "2 minutes and 30 seconds"),
    ("1h30m", 5400, None), ("25-minute", 1500, None), ("a couple of minutes", 120, "2 minutes"), ("1 hour, 10 minutes.", 4200, None),
    ("1h 5m 10s", 3910, "1 hour and 5 minutes"), ("hour", None, None),
    ("ten", None, None), ("5 minutes and tell me", None, None), ("a few minutes", None, None), ("0 minutes", None, None), ("", None, None)])
def test_lengths(said, seconds, again):
    assert clock.span(said) == seconds
    if again:
        assert clock.spoken_span(seconds) == again


def test_a_length_before_a_word():
    assert clock.spoken_span(5400, each=True) == "1 hour 30 minute" and clock.spoken_span(90, each=True) == "90 second"


@pytest.mark.parametrize("said, at", [
    ("3", "24 15:00"), ("3:30", "24 15:30"), ("half past three", "24 15:30"), ("4 p.m.", "24 16:00"), ("noon", "25 12:00"),
    ("quarter to five", "24 16:45"), ("9 am", "25 09:00"), ("three o'clock", "24 15:00"), ("2", "25 02:00"), ("14:30", "24 14:30"),
    ("midnight", "25 00:00"), ("5 to 3", "24 14:55"), ("tomorrow", None), ("soon", None), ("25", None), ("13 pm", None)])
def test_the_next_time_it_is_that(said, at):
    got = clock.next_time(said, NOW)
    assert (got and got.strftime("%d %H:%M")) == at


@pytest.mark.parametrize("said, do, seconds, label", [
    ("Set a timer for 10 minutes.", "timer", 600, ""), ("set a ten-minute timer", "timer", 600, ""),
    ("Start a 25 minute timer for the laundry", "timer", 1500, "laundry"), ("set a pasta timer for 9 minutes", "timer", 540, "pasta"),
    ("Set a timer for the pasta for nine minutes, please.", "timer", 540, "pasta"), ("Timer for 5 minutes", "timer", 300, ""),
    ("5 minute timer", "timer", 300, ""), ("timer 10 minutes", "timer", 600, ""), ("give me a two minute egg timer", "timer", 120, "egg"),
    ("Can you set me a timer for an hour and a half?", "timer", 5400, ""), ("set another timer for 90 seconds", "timer", 90, ""),
    ("Okay, set a timer for 1 hour 30.", "timer", 5400, ""), ("count down 30 seconds", "timer", 30, ""),
    ("set a timer called tea for four minutes", "timer", 240, "tea"),
    ("How long is left?", "left", 0, ""), ("how much time is left on the pasta timer?", "left", 0, "pasta"),
    ("How's my timer doing?", "left", 0, ""), ("how much time do I have left", "left", 0, ""),
    ("Cancel the timer", "cancel", 0, ""), ("stop the pasta timer", "cancel", 0, "pasta"), ("turn off the timer", "cancel", 0, ""),
    ("Add five minutes to the timer.", "more", 300, ""), ("add 2 more minutes", "more", 120, ""), ("give me 5 more minutes", "more", 300, ""),
    ("Don't disturb me until 4.", "focus", 6000, ""), ("Do not disturb for an hour", "focus", 3600, ""), ("focus for 45 minutes", "focus", 2700, ""),
    ("Focus mode", "focus", 3600, ""), ("start a 25 minute focus session", "focus", 1500, ""),
    ("don't disturb me until half past three", "focus", 4200, ""), ("no interruptions for 2 hours", "focus", 7200, ""),
    ("stop focus mode", "focus over", 0, ""), ("I'm done focusing", "focus over", 0, ""), ("turn off do not disturb", "focus over", 0, "")])
def test_understood_without_claude(said, do, seconds, label):
    q = quick.match(said, NOW)
    assert q and (q.do, q.seconds, q.label, q.all) == (do, seconds, label, False)


def test_all_of_them():
    assert quick.match("cancel all my timers", NOW) == quick.Quick("cancel", all=True)


@pytest.mark.parametrize("said", [
    "Set a timer for 10 minutes and then play some music", "set a timer", "set a timer for the pasta", "what's a good timer app?",
    "how long is left in the movie?", "how long until christmas", "set a reminder for 10 minutes", "in ten minutes remind me to call mom",
    "Add milk to the list", "give me five minutes of your best jokes", "stop", "focus on the second paragraph", "quiet", "leave me alone",
    "time is an illusion", "add 5 to 10", "give me a minute", "time for bed", "cancel my reminder", "how is my mom doing",
    "time the race for me", "set a timer for tomorrow", "don't disturb me until tomorrow", "I set a timer for ten minutes yesterday",
    "did the 10 minute timer go off", "how do I set a 10 minute timer", "my 10 minute timer didn't go off", "", "run 5 minutes",
    "put another hour on the calendar", "is the 5 minute timer done", "why did you cancel the timer", "what is a 10 minute timer",
    "set a timer for 40 hours"])
def test_anything_more_goes_to_claude(said):
    assert quick.match(said, NOW) is None


def test_what_a_timer_is_called():
    assert quick.timer_name(600) == "10 minute timer" and quick.timer_name(5400, "the timer") == "1 hour 30 minute timer"
    assert quick.timer_name(540, "pasta") == "pasta timer" and quick.timer_name(540, "Pasta Timer.") == "Pasta Timer"
