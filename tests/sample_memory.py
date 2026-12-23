"""A made-up vault and conversations, and questions with known answers."""
NOTES = {
"VAULT-INDEX.md": """---
status: active
project: meta
type: index
---
# Vault Index

## Who I Am
Sam lives in Leeds and works evenings at a restaurant while finishing a degree in geography.

## Key People
- **[[Priya]]**: Sam's sister, a nurse in Bristol.
- **[[Tom Okafor]]**: landlord of the flat.

## Personal Interests
- Follows Leeds United and watches most matches at home.
- Learning the guitar since the summer.
""",
"Active Priorities.md": """---
status: active
project: meta
type: reference
---
# Active Priorities
- Send the deposit form back to the letting agency.
- Finish chapter two of the dissertation before the supervisor meeting.
- Renew the passport; it runs out in March.
- Fix the squeaky bathroom door.
""",
"03 - People/Priya.md": """---
status: active
project: personal
type: reference
---
# Priya
Sam's older sister.

- Allergic to peanuts and shellfish.
- Birthday is the ninth of May.
- Prefers phone calls over messages.
- Moving to a new house near the harbour in the spring.
""",
"03 - People/Tom Okafor.md": """---
status: active
project: personal
type: reference
---
# Tom Okafor
Owns the flat. Answers emails within a day, never picks up the phone.

- Rent is due on the first of the month, 640 pounds.
- Agreed to replace the boiler in January.
""",
"02 - Projects/Dissertation.md": """---
status: active
project: dissertation
type: plan
---
# Dissertation
How river flooding changes where people buy houses.

## Decisions
- Use the Environment Agency's data rather than collecting our own.
- Three case-study towns: York, Hebden Bridge and Carlisle.
- Word limit is ten thousand.

## Open
- Supervisor wants a stronger literature review.
""",
"02 - Projects/Gaming PC.md": """---
status: parked
project: gaming-pc
type: plan
---
# Gaming PC
- Budget is 900 pounds.
- Went for an AMD processor because it runs cooler.
- Waiting for the January sales before ordering the graphics card.
""",
"04 - Resources/Cooking.md": """---
status: active
project: personal
type: reference
---
# Cooking
- The lentil soup needs cumin and a squeeze of lemon at the end.
- Roast the potatoes at 220 for fifty minutes.
- Bread dough rises best overnight in the fridge.
""",
"01 - Daily Notes/12 - December 2026/2026-12-02.md": """# Wednesday
## Session 1
### Decisions
- Swapped the Saturday shift with Marco.
- Will cycle to work instead of taking the bus to save money.
### Notes
- Slept badly; blamed the late coffee.
""",
"01 - Daily Notes/12 - December 2026/2026-12-09.md": """# Wednesday
## Session 1
- Doctor said the knee needs six weeks of rest, no running.
- Cancelled the gym membership.
- Backed up the laptop to the black external drive in the desk drawer.
""",
"01 - Daily Notes/12 - December 2026/2026-12-15.md": """# Tuesday
## Session 1
- The wifi at the flat keeps dropping; restarting the router fixes it for a day.
- Picked the blue paint for the bedroom.
- Interview at the museum went well; they'll call after New Year.
""",
}
TALK = {
"2026-12-03": [("how long do I cook a chicken thigh", "About thirty-five minutes at 200, until the juices run clear."),
               ("remind me to ring the bank about the overdraft", "Set for ten tomorrow."),
               ("what's a good film for a rainy evening", "Paddington 2. It's hard to be gloomy after it.")],
"2026-12-11": [("I'm thinking of getting a cat but the flat doesn't allow animals", "Tom's lease says no pets, so you'd need to ask first."),
               ("my left headphone stopped working", "Try the other ear cup on another device, to see if it's the cable."),
               ("I'm nervous about Thursday's presentation", "Run it twice out loud tonight. The second time is always calmer.")],
"2026-12-18": [("book ideas for my dad, he loves trains", "The Railway Man, or Christian Wolmar's Fire and Steam."),
               ("I spent too much on takeaways this month", "Want me to set a weekly limit and check in on Sundays?"),
               ("which bus goes to the hospital", "The number 5, every twelve minutes from the station.")],
}
# question, words that identify the right piece. Worded differently from the note on purpose, as people do.
ASK = [
("what food can't my sister eat", "Allergic to peanuts"),
("when was my sister born", "Birthday is the ninth"),
("how should I get in touch with Priya", "Prefers phone calls"),
("is Priya relocating", "Moving to a new house"),
("how much do I pay for the flat", "Rent is due"),
("what's happening with the heating", "replace the boiler"),
("who's my landlord", "landlord of the flat"),
("which towns am I studying", "Three case-study towns"),
("how long can my thesis be", "Word limit"),
("where does the flood data come from", "Environment Agency"),
("what does my tutor want improved", "stronger literature review"),
("how much can I spend on the computer", "Budget is 900"),
("why did I choose that CPU", "AMD processor"),
("what am I waiting for before buying the GPU", "January sales"),
("what spice goes in the lentil soup", "cumin"),
("oven temperature for roast potatoes", "Roast the potatoes"),
("which travel document do I need to renew", "Renew the passport"),
("who did I trade shifts with", "Swapped the Saturday"),
("how am I getting to my job", "cycle to work"),
("what's wrong with my leg", "knee needs six weeks"),
("am I allowed to exercise", "no running"),
("where are my backups", "Backed up the laptop"),
("internet problems at home", "wifi at the flat"),
("what colour did I choose for my room", "blue paint"),
("did I hear back about the job at the museum", "Interview at the museum"),
("what instrument am I learning", "guitar"),
("which football team do I support", "Leeds United"),
("am I allowed pets", "doesn't allow animals"),
("gift for my father", "he loves trains"),
("how do I get to the hospital", "number 5"),
("what did I say about money and eating out", "takeaways"),
("broken headset", "headphone stopped"),
("what was I anxious about", "nervous about Thursday"),
# plain word matches, which must not get worse
("boiler", "replace the boiler"), ("Hebden Bridge", "Three case-study towns"), ("Marco", "Swapped the Saturday"),
("overdraft", "overdraft"), ("bread dough", "Bread dough"),
]
NOTHING = ["what's my blood type", "when is my flight to Lisbon", "what's my car's registration", "who won the chess tournament",
           "what's the name of my dentist", "how tall is the garden fence", "what did I decide about the wedding venue",
           "which vaccine did the dog get", "what's my shoe size", "how do I reset the coffee machine",
           "what was the password hint for the router", "when does the pottery class start"]
