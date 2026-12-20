"""Written text -> spoken text: what every voice engine is handed."""
import pytest

from chronos.speakable import speakable


@pytest.mark.parametrize("written, spoken", [
    ("Leaves at 6:15.", "Leaves at six fifteen."),
    ("Up by 4:30 AM.", "Up by four thirty a.m."),
    ("At 12:05 pm.", "At twelve oh five p.m."),
    ("The review at 10am.", "The review at ten a.m."),
    ("Meet at 17:45.", "Meet at five forty-five p.m."),
    ("Starts at 9:00.", "Starts at nine o'clock."),
    ("Friday the 23rd.", "Friday the twenty-third."),
    ("Not Dec 22nd.", "Not December twenty-second."),
    ("Due 2026-12-31.", "Due December thirty-first, twenty twenty-six."),
    ("It's $4.50, fine.", "It's four dollars and fifty cents, fine."),
    ("About £20, or less.", "About twenty pounds, or less."),
    ("Raised $2.5m today.", "Raised two point five million dollars today."),
    ("Up 38% this year.", "Up 38 percent this year."),
    ("It's 5 km away.", "It's 5 kilometres away."),
    ("A 1 km walk.", "A 1 kilometre walk."),
    ("3.5 GB left.", "3.5 gigabytes left."),
    ("Apples, e.g. Fuji.", "Apples, for example Fuji."),
    ("1,250 files.", "1250 files."),
])
def test_speakable(written, spoken):
    assert speakable(written) == spoken


@pytest.mark.parametrize("text", ["Version 3.11 of Python.", "Room 4B.", "Score 3-2.", "Just words here."])
def test_leaves_unclear_things_alone(text):
    assert speakable(text) == text
