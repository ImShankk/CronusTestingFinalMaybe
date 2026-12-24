"""Written text -> spoken text: what every voice engine is handed."""
import pytest

from chronos.speakable import speakable
from chronos.speech import for_speech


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
    ("1,250 files.", "1,250 files."),                     # (without the comma it's read like a year)
    # words that only start like a month
    ("Maybe 10 minutes.", "Maybe 10 minutes."),
    ("Marked 5 emails as read.", "Marked 5 emails as read."),
    ("Decided 3 things.", "Decided 3 things."),
    ("March 5 and Sept. 9.", "March fifth and September ninth."),
    ("On 25 Dec.", "On the twenty-fifth of December."),
    ("the 4th of July", "the fourth of July"),
    ("Dec 24-26.", "December twenty-fourth to twenty-sixth."),
    ("Sat, Nov 7: 9 AM - 1 PM.", "Saturday, November seventh: nine a.m. to one p.m."),
    ("Mon-Fri 9-5pm.", "Monday to Friday 9 to five p.m."),
    ("Sat down in the Sun.", "Sat down in the Sun."),
    ("At 00:15.", "At twelve fifteen a.m."),
    ("Lasts 0:30.", "Lasts 0:30."),
    # money
    ("It's $4.5 million.", "It's four point five million dollars."),
    ("About $3 billion.", "About three billion dollars."),
    ("Just $0.50.", "Just fifty cents."),
    ("$10-20 each", "ten to twenty dollars each"),
    ("$15/hr, 3/week", "fifteen dollars per hour, 3 per week"),
    ("a day/night thing", "a day/night thing"),
    # what the voice itself drops or gets wrong
    ("It's -3°C, feels like -8.", "It's minus 3 degrees, feels like minus 8."),
    ("It's 21° out.", "It's 21 degrees out."),
    ("A 2x2 grid.", "A 2 by 2 grid."),
    ("Call 555-1234.", "Call 5 5 5, 1 2 3 4."),
    ("+1 303 555 0199", "plus 1, 3 0 3, 5 5 5, 0 1 9 9"),
    ("1/2 cup, 3/4 done", "half cup, three quarters done"),
    ("1 1/2 hours", "1 and a half hours"),
    ("Rated 4.5/5.", "Rated 4.5 out of 5."),
    ("Open config.json.", "Open config dot json."),
    ("sam@example.com", "sam at example dot com"),
    ("He's 6'2\".", "He's 6 foot 2."),
    ("C# and #12", "C sharp and number 12"),
    # one of them, and "a ... walk"
    ("1 min or 5 mins", "1 minute or 5 minutes"),
    ("A 30 min walk, 2h 15m by bus.", "A 30 minute walk, 2 hours 15 minutes by bus."),
    ("min 5, max 10", "min 5, max 10"),
    ("Between 3–4 days, or 5-10%.", "Between 3 and 4 days, or 5 to 10 percent."),
    ("3x faster", "3 times faster"),
    ("2 * 3 and snake_case", "2 times 3 and snake case"),
])
def test_speakable(written, spoken):
    assert speakable(written) == spoken


@pytest.mark.parametrize("text", ["Version 3.11 of Python.", "Room 4B.", "Score 3-2.", "Just words here.", "Open 24/7.", "A 5-to-1 lead.", "In 2026."])
def test_leaves_unclear_things_alone(text):
    assert speakable(text) == text


@pytest.mark.parametrize("written, said", [
    ("It's 3\u00b2 + 4\u00b2 = 25, so \u221a25 = 5.", "It's 3 squared plus 4 squared equals 25, so the square root of 25 equals 5."),
    ("10 \u00f7 4 is 2.5, and 6 \u00d7 7 = 42.", "10 divided by 4 is 2.5, and 6 times 7 equals 42."),
    ("x\u00b3 \u2212 1 \u2264 7", "x cubed minus 1 is at most 7"), ("10 - 4 = 6", "10 minus 4 equals 6"),
    ("2^10 or 10^-3", "2 to the power of 10 or 10 to the power of minus 3"), ("\u00b13%", "plus or minus 3 percent"),
    ("1920 \u00d7 1080 on a 4x4 grid, 12\u201315", "1920 by 1080 on a 4 by 4 grid, 12 to 15"),       # sizes and stretches stay so
    ("The area is 12 m\u00b2", "The area is 12 square metres"), ("2\u00bd hours", "2 and a half hours"),
    ("x > 3, but <5 minutes", "x is more than 3, but under 5 minutes"),
    ("Go to Settings > System > Display.", "Go to Settings, System, Display."),
    ("Saved in C:\\Users\\sam\\Documents\\budget 2026.xlsx for you", "Saved in budget 2026 dot xlsx for you"),
    ("C:\\Users\\sam\\Downloads has 40 files; D:\\ is full", "Downloads has 40 files; drive D is full"),
    ("in /home/sam/notes/plan.md, state\\log.txt", "in plan dot md, log dot txt"),
    ("budget_2026_final.xlsx", "budget 2026 final dot xlsx"),
    ("and/or, he/she, 5/10/2026", "and or, he/she, 5/10/2026"),
    ("id 0f8fad5b-d9cb-469f-a165-70867728950e, deadbeef", "id a long code, deadbeef"),
])
def test_sums_paths_and_codes_are_said_as_you_would(written, said):
    assert speakable(for_speech(written)) == said
