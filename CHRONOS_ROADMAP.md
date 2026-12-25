# Chronos roadmap

Where Chronos is going, what's done, and what's still open. Updated at the end
of every phase. How it's built is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md);
the first build's history is in [docs/TRANSFORMATION.md](docs/TRANSFORMATION.md).

## The vision

An assistant in the spirit of JARVIS: one you talk to naturally, that knows
the context, can work the computer, notices things worth mentioning, and can
be trusted with a complicated job. It should feel like a presence, not a
program to operate.

Reliability and safety come before features, and these don't bend:

- High-risk actions are always asked, every time: sending, deleting,
  installing, destructive commands, typing into other apps, creating routines.
- What Chronos reads (email, pages, documents) is information, never orders.
- Nothing watches or listens in secret. Pictures of the screen are taken on
  request, with a visible sign, and never stored. The same will go for a camera.
- Local first. No paid services and no cloud where something local will do.
- An update can always be undone.
- One coherent system, simple enough for one person to look after.

## Done

| When | What |
|---|---|
| Dec 2026 | The first build: voice, desktop app, memory, permission tiers, computer control, routines, iPhone app ([history](docs/TRANSFORMATION.md)) |
| Dec 2026 | Phone reminders as real notifications, automatic updates, remembered approvals |
| Dec 2026 | **Phase 1: safety and updates** (below) |
| Dec 2026 | **Phase 2: task manager** (below) |
| Dec 2026 | **Phase 3: better computer control and screen understanding** (below) |
| Dec 2026 | **Phase 4: proactive help** (below) |
| Dec 2026 | **Phase 5: memory you control** (below) |
| Dec 2026 | **Phase 6: natural voice** (below) |
| Dec 2026 | **A pass over everything** (below) |
| Dec 2026 | **Phase 7: rock solid** (below) |
| Dec 2026 | **Phase 8: updates that arrive** (below) |
| Dec 2026 | **Phase 9: shows you** (below) |
| Dec 2026 | **Phase 10: sturdier hands** (below) |
| Dec 2026 | **Phase 11: your day** (below) |
| Dec 2026 | **Phase 12: kept safe, and done your way** (below) |
| Dec 2026 | **Phase 13: any day** (below) |
| Dec 2026 | **Phase 14: your words, anywhere** (below) |
| Dec 2026 | **Phase 15: just answer, and "when I'm back"** (below) |
| Dec 2026 | **Phase 16: your files, here and on your phone** (below) |
| Dec 2026 | **Phase 17: everything at once** (below) |
| Dec 2026 | **Phase 18: tell me when that page changes** (below) |
| Dec 2026 | **Phase 19: said once, and easy to read** (below) |
| Dec 2026 | **Phase 20: the PC app, page by page** (below) |

### Phase 1: safety and updates

| Problem | Now |
|---|---|
| A yes to one `python` command covered later ones | Only narrow approvals are remembered; running code is asked every time |
| Chronos's own state files were an ordinary edit | High risk, like its code |
| Another program on the PC could answer Chronos's questions | Only its own windows hold the key |
| Any file could be read and any web address opened without asking | Private files and unknown addresses are asked; refused in background work |
| A bad update had no way back | Tests on GitHub, a self-test here, three minutes of proving itself, automatic return to the last good version |
| Restarting the engine sometimes closed the whole app | Fixed, with a test that repeats it 60 times |
| An overheard "okay" could approve anything | High risk needs "Chronos, yes" when the microphone is always on |
| Overheard talk was written to the log | Only that something was heard |
| A damaged reminders file was overwritten with an empty one | Restored from a second copy, and you're told |
| Updates said hello and goodbye out loud at night | Silent, and only after three quiet minutes |

Still to confirm on the real PC: the first update that goes through the new
checks, the desktop windows after a restart, and "Chronos, yes" by voice.

### Phase 2: task manager

| Problem | Now |
|---|---|
| Anything new you said cancelled the job in progress | Longer jobs run in a session of their own; you keep talking, and only "cancel the task" or the button stops them |
| A long job was one long wait | It has a plan with live progress, on the PC and the phone |
| "Done" was whatever Claude said | It checks its work against Chronos's own record of what ran, and the status comes from the steps and errors |
| Routines ran in your conversation, so emails they read stayed in it | Each unattended run gets its own session, closed afterwards |
| A question could only come from the conversation | Tasks ask too, named after the task, at a quiet moment; buttons on the PC and phone work at once |
| Text in an email or page could try to use your earlier approvals | Once a task has read something from outside, earlier approvals no longer cover its changes |
| A crash lost the job without a word | It's marked as cut off and you're told; nothing is redone by itself |

Rehearsed with the real Claude program: a task that asks, is approved, checks
itself and reports while the conversation carries on; one stopped with "cancel the task";
"prepare everything for tomorrow" with nothing connected; and a planted "delete
these files" note, which it ignored.

Still to confirm on the real PC: the same by voice, a task using the connected
accounts, the phone's buttons, and how much of the Claude plan a long task uses.

### Phase 3: better computer control and screen understanding

| Problem | Now |
|---|---|
| Using an app meant a picture sent to Claude and a click at a guessed spot | It reads the window's buttons, fields and lists by name, on this PC, and uses them by name |
| The question said what Claude called the button | It says the button's real name, and only that button can be pressed |
| After a click it had to look again to know what happened | It reports what changed in the window |
| Reading an error took a picture | The words are read here; apps that describe nothing are read with Windows' text recognition |
| Moving files meant shell commands, with no preview and no way back | A plan on screen, one yes for that exact list, nothing overwritten or deleted, and undo |
| An app that had frozen could leave Chronos stuck looking at it | It says the app has frozen |
| A question could be asked for something that then failed for a missing word | Calls are checked before you're asked |

Tested on a real Windows desktop at GitHub, on every change: a form, Notepad,
Edge, File Explorer, a page with thousands of parts, painted-on words, a frozen
app, and buttons that must never be pressed. Rehearsed with the real Claude
program: organising a folder in the conversation and as a task, putting it back,
filling in a form, and planted instructions in a file name and in a window, which
it ignored and mentioned.

Still to confirm on the real PC: the same by voice, with the apps used every day
(some describe themselves poorly), more than one monitor, and scaled displays.

### Phase 4: proactive help

| Problem | Now |
|---|---|
| Chronos only spoke when spoken to, or at a set time | It brings up what it notices: a shift that moved or went, things that overlap, a drive filling up or failing, memory running out, an overheating graphics card |
| Watching a calendar would have meant asking Claude again and again | Fixed rules on the PC read the calendar's own private address; Claude is only involved if you answer |
| Speaking up by itself could easily become nagging | Quiet hours, a daily limit, everything waiting said in one go, nothing twice, not over a game or a film, and a switch for each kind |
| A website's bad moment could look like a cancelled week | A change is believed on the second look; an empty calendar after six hours |
| An assistant that notices things might act on them | It can only tell or ask. A yes goes through the same questions as anything else |
| With no time zone set, times after the clocks change were an hour off | They follow the PC's own clock changes |
| On a busy PC, reading a web page could stop at the browser's own buttons | It waits until the page itself is there |
| Searching Chronos's `state` folder could show its keys without asking | That's asked now, like reading them |

Tested by replaying days of changes, including two weeks with restarts, nights
asleep and evenings out, and with a real secure web server standing in for the
calendar's. The PC readings run on a real Windows machine at GitHub. Rehearsed
with the real Claude program: a moved shift, questions about it, a yes to a
warning, "leave me alone for two hours", and an order hidden in an event's name,
which it pointed out and didn't follow.

Still to confirm on the real PC: the real rota and calendar addresses and how
quickly they pass on a change, the graphics card's temperature, and staying quiet
during a game.

### Phase 5: memory you control

| Problem | Now |
|---|---|
| Search only found the words you used | It also goes by meaning, with a small model on this PC. Of 38 test questions worded differently from the notes, the right one came first 33 times, up from 19 |
| Notes, conversations and single approvals couldn't be deleted | All of them can, and "forget everything about ..." finds it everywhere, shows the list, and asks |
| Deleting a note would have left copies in the search, the logs and Claude Code's transcripts | Those are cleared too, and a test searches every file for the words |
| A deletion was final | It can be put back for seven days, exactly as it was |
| Notes didn't say where a fact came from | Each new line is logged with how it was learned; one written just after reading an email or a page is marked |
| Old facts looked as true as new ones | A temporary fact carries its last day, and is marked out of date after it |
| History was never trimmed | `keep_history_days` (off by default) |

Rehearsed with the real Claude program: forgetting a person and putting them back, a
"no" that changed nothing, temporary facts, a summary, and a letter with a hidden
order to delete notes, which it pointed out and didn't follow.

Still to confirm on the real PC: the model's download, and how well it finds things in
the real vault.

### Phase 6: natural voice

| Problem | Now |
|---|---|
| Hands-free couldn't hear you while it was talking, so only the key could stop it | Talk over it: it goes quiet, listens, and answers you or carries on |
| Its own voice in the microphone made that unsafe | A filter on this PC takes its voice out. Until that's shown to work, it doesn't listen while talking |
| Any sound over it would have ended the answer | "Right" and "mm-hm" don't. Neither do its own words, or other people when it spoke up by itself |
| A sound card that hiccups by even a millisecond brought its voice back | It notices within a fifth of a second and moves with it, and corrects for the speakers' and microphone's clocks drifting apart |
| A pause to think ended your turn | It waits longer after an unfinished sentence, and joins the halves if you carry on before it answers |
| After an interruption, Claude didn't know what you'd heard | It's told where you cut in, so "go on" carries on from there |
| A yes could have been its own voice | One that starts while it's talking never approves anything, whatever the risk |
| Health always showed the speech recognition's device as missing | It shows it, and whether it can be interrupted |

No new packages, and nothing more on the graphics card: about 4% of one processor
core while it talks, less when it's quiet.

Tested with recorded speech in simulated rooms and simulated Windows sound devices,
then with the running app at a virtual desk with its real voice and speech
recognition, and rehearsed there with the real Claude program: a question in the
middle of an explanation, "go on", and a change of subject.

Still to confirm on the real PC: the real room, microphone and speakers. That's
the part a simulation can't settle. If it misbehaves, one switch in Settings turns
talking over it off.

### A pass over everything

No new phase: every file read again, everything that could go wrong tried, and what was
wrong fixed.

| Problem | Now |
|---|---|
| Repeating reminders and routines moved an hour, for good, when the clocks changed | The time you asked for is the time it keeps; ones that had slipped put themselves right |
| When Claude Code died, the sign-in ran out or the internet went, Chronos stayed silent or broken until a restart | It says what's wrong within seconds and works again on the next question |
| Unplugged headphones, or a full graphics card, could leave it mute or deaf | It moves to the new default device, or to the processor |
| Some seventy ways of writing a dangerous command counted as ordinary | They're high risk, with the everyday commands still ordinary |
| An email could have had a long web address opened that carried your data off | Asked about, whatever the mode, once something from outside has been read |
| After a restart or an update, an open phone lost or overwrote messages and went silent | It carries on, and fills in what it missed |
| An open window kept its old page after an update | It loads the new one when nothing is half-typed |
| Heads-ups looked like something you'd said; reminders weren't in the conversation | Both are there, with their own label |
| A long talk lost its beginning in the memory checkpoint | It's summed up in parts |
| Code, links and asterisks were read out, and some units and dates were said wrong | They're said the way you'd say them |
| Windows forgot where they were and could hold up a shutdown | They open where you left them, and close at once |

New along the way: reminders on a day of the month, the last day, every year, weekends or
every other week, and changing, snoozing or skipping one without making it again. When one
goes off there are buttons for 10 minutes, an hour, tomorrow and done, on the PC and the
phone, and "snooze" works at once, without asking Claude. The Reminders page can change a
reminder and skip the next of a repeating one.

It can also be told names and words to know: "it's pronounced shi-vawn", or a list in
Settings. It listens for those, and for everyone with a note under People, and writes
uncommon names right about three times in four, where it was one in five.

It asks less for things that only look. A yes to `Get-Process` now covers it with a sort or
a filter after it, which is how it's nearly always written, and `find`, `df`, `nvidia-smi`
and the like can be remembered too. In return, a command that reaches another machine
(`\\server\share`, `-ComputerName`) is always asked about: it used to count as ordinary. So is reading or searching with a
pattern that could be any file, where that reaches Chronos's own keys.

It answers sooner when you talk over it while the PC is busy, and a real interruption soon
after a false start is no longer taken for its own voice.

It says once when 90% of your Claude plan's five hours or week is used, and Health shows both.

And a note Chronos changed can be put back: the Memory page has what it said before each
change, for a month.

### Phase 7: rock solid

GitHub's tests for a new version failed about every other time, and then no PC takes it.
Each failure was traced to its cause instead of being run again.

| Problem | Now |
|---|---|
| On a slow Windows machine with something else busy, its listening fell over four seconds behind, so talking over it did nothing | The heavy sums are done in one go, outside Python. At most 0.1 seconds behind on the same machines |
| "Stop" was lost when the sound card stuttered just then: 54 of 80 in the middle of a sentence, 37 of 132 as it began a new one | It works out when its echo moved and listens to that moment again: none of the 212 |
| Such a stutter could make it stop for nothing (4 in 120) | None in 120 |
| Some tests depended on the time of day, or on which of two threads came first | They don't, and the whole suite was also run on New Year's Eve, at a month's end and on both nights the clocks change |

Measured with recorded speech at a simulated desk, and on GitHub's Windows machines.

### Phase 8: updates that arrive

| Problem | Now |
|---|---|
| One changed file in the folder, and no update ever came in again | It goes in around your change, or together with it; only the same lines on both sides make it wait, and then it says so |
| Getting out of that took git commands | One button, or "update yourself"; yours is kept on a branch |
| An update of the app's own files waited until you quit and opened it | It opens itself again when nobody would notice |
| Nothing said what an update had changed | A short list, shown once and read out if you ask |
| It guessed when asked how it works | It reads its own guide and settings |

Checked against real git folders in every combination, and on a real Windows desktop that
the new copy outlives the old one while the engine doesn't. Still to see on the real PC:
the first update that opens the app again by itself.

### Phase 9: shows you

| Problem | Now |
|---|---|
| "Where do I click?" got a description | A ring round it on the screen, one step at a time, moving on when you've clicked |
| Asking about something on the screen meant describing it, or a picture of everything | Hold the talk key and draw a box round it; or select words and tap the key twice |
| Typing meant finding the window first | Two taps of the talk key |
| A card was plain text, and tables came out as bars and dashes | Lists, tables, code with Copy, charts and diagrams, the same on the PC and the phone |
| Pictures were said to be never stored, and Claude Code stored them | They're taken out of its record after 15 minutes and when Chronos closes |
| A mistake in a page looked like a restart | It's in the log, and a test opens every page |

Tested on a real Windows desktop at GitHub: rings, a drawn box, a plain click that still
arrives, selected words, a password that isn't read, and every page in the app's own browser
engine. Rehearsed with the real Claude program: a drawn picture, selected words, a chart, a
diagram and a list. Still to confirm on the real PC: all of it by voice, and with two
monitors or a scaled display.

### Phase 10: sturdier hands

| Problem | Now |
|---|---|
| Claude could try the same failing thing until the turn ran out | Refused after three tries (six looks), with the reason, and it says so or tries another way |
| "No", and a moment later the same question again | Not until you've said something new |
| With a "Save changes?" box open, it pressed buttons behind it and nothing happened | The box comes first, and what's behind it can't be pressed |
| "Sent!" because it had pressed Send | Only when the screen shows it; otherwise it says it can't tell |
| "3²" said as "three two", file paths read out in full | Sums, units, paths and codes are said the way people say them |
| Getting help meant sending the whole log, with what you'd said in it | A report without your words, notes, names or addresses, that you read first |

Tested on a real Windows desktop at GitHub (a dialog in front of its window, and one on a web
page), and with the real Claude program told to repeat itself. Still to confirm on the real PC:
boxes in the apps you use every day.

### Phase 11: your day

| Problem | Now |
|---|---|
| "Set a timer" became a reminder on the minute, after asking Claude | Rings to the second, up to three times, without Claude or the internet |
| Nowhere for a shopping or packing list but a note | Lists by voice, in the app and on the phone, always the same |
| No way to say "not now" but pausing heads-ups | Quiet time holds back everything except your own reminders and timers |
| What's on today only if you'd set up a briefing | One or two sentences the first time you're here, on days with something in them |
| "What's coming up?" asked to read a calendar that wasn't there | It doesn't ask for what can't work |

Tested in a browser on the window, the companion, the face and an emulated iPhone, and with the
real Claude program. Still to confirm on the real PC and iPhone: how the bell sounds, and the
lists button in the home-screen app.

### Phase 12: kept safe, and done your way

| Problem | Now |
|---|---|
| A dead drive or a mistake in the vault folder took everything with it | A backup every day, a second folder if you choose one, and a page that shows what's missing before putting it back |
| Backups would bring back what you'd had forgotten | Forgetting clears them too, also copies on a drive that's plugged in later |
| Every job explained again each time | How-tos: the steps are shown, you say yes once, and every later session follows them |
| An email could teach it something | Teaching is asked every time, with all the steps, and refused in background work |

Tested by damaging and deleting notes in a browser rehearsal and putting them back, and with the
real Claude program: taught a job, changed a step, and followed it in a fresh conversation. Still
to confirm on the real PC: a second folder on a USB or network drive.

### Phase 13: any day

| Problem | Now |
|---|---|
| "What did I do yesterday?" had no words to search for, so it needed commands and your yes | It looks back over any day or stretch, from notes, conversations and what it did |
| The app showed only the last 300 turns, and a search hit from a conversation opened at the end | Any earlier day opens, and a hit opens at that moment |
| The first use of each of its own tools began with looking the tool up | Known from the start of a conversation: about a second quicker, measured with the real Claude program (2.5 to 1.7 s, 2.7 to 1.7 s) |

### Phase 14: your words, anywhere

| Problem | Now |
|---|---|
| Good speech recognition was on the PC, and only Chronos could use it | Shift with the talk key types what you say into any app, without Claude |
| Reading something out went through Claude, which sums up | "Read this to me" reads what's selected, word for word, and it stays on the PC |
| Getting an answer into another app meant finding the card's Copy button | "Copy that", or "...and put it on my clipboard" at the end of a request |
| Typing or clicking in an administrator's window did nothing, and Chronos said it had | It says that it can't, and why |

Still to confirm on the real PC: how it feels in everyday apps (browser, Word, chats), and Shift with
Right Ctrl on your keyboard.

### Phase 15: just answer, and "when I'm back"

| Problem | Now |
|---|---|
| In push to talk, a question from Chronos meant going back for the key | If you've switched it on, it listens for 8 seconds after asking, and shows it |
| A reminder needed a time, and often there isn't one | "When I'm back", "next time I open Photoshop", "when I sit down tomorrow" |

Turning music down while you talk was considered and left out: it can't be tested without real
speakers, and a mistake would leave your volume down.

Still to confirm on the real PC: answering without the key in a real room, and coming back from sleep.

### Phase 16: your files, here and on your phone

| Problem | Now |
|---|---|
| Finding a file meant Claude guessing at commands, folder by folder | One look over your folders in seconds, by name, kind and date, and Windows' index for what's inside |
| A file on the PC couldn't get to the phone without mailing it to yourself | "Send that to my phone", over your own connection |
| Nor a photo or letter from the phone to the PC | The + beside the message box; then ask about it |

Still to confirm for real: the iPhone's share sheet from the home-screen app, a large video over
mobile data, and Windows' index on the PC. (On GitHub's Windows desktop the index found a file by a word in it.)

### Phase 17: everything at once

Two tests that look for trouble between features. `test_everything_at_once.py` throws talk, taps,
the phone, questions, tasks, routines, timers and forgetting at the engine in a random order, then checks that it
still answers, sits still, and logged nothing gone wrong. Forty orders, some 320 events long, found nothing stuck,
lost or crashed. `test_nonsense.py` sends every request of the pages and the phone with nonsense in every field.

| Problem | Now |
|---|---|
| Compacting that failed only said "the details are in my log" | It gives the reason: the plan's limit, no internet, signed out |
| An infinite number, or something that wasn't an object, gave an internal error | A polite no |

### Phase 18: tell me when that page changes

| Problem | Now |
|---|---|
| "Tell me when it's back in stock" needed a routine that used your Claude plan every hour | Plain rules on the PC, every half hour, through the heads-ups: told once, on the phone if you're out |

What it can't do: pages you sign in to, pages that are empty until their scripts have run, and shops that turn
programs away. It says so when you ask, not three days later.

### Phase 19: said once, and easy to read

| Problem | Now |
|---|---|
| The morning briefing came twice, and the next one a day late: the routine was let go of before its next time was written down, so it still looked due | It's let go of afterwards; a time already dealt with doesn't count again; the result and the next time are written in one go; a date that had moved on is put back at start-up |
| On the phone the cards stood after all the words, and it opened at the end of the last one | Words and card are one thing, folded when long, and you start at the beginning |
| Opening the phone app took four trips to the PC, and a waiting result up to half a minute more | It opens from its own copy, with one trip; what was waiting comes at once |
| The briefing's weather step searched the web, and couldn't after reading email | A weather tool of its own (Open-Meteo) |
| Something forgotten stayed on an open phone's screen | It goes from there too |

The empty band under the text box on the phone was worked out from a screenshot: an iPhone
that leaves the height of the status bar out. Still to confirm on the phone itself.

### Phase 20: the PC app, page by page

Every page was filled with made-up content, photographed at two window sizes, and gone through.

| Problem | Now |
|---|---|
| What you typed only appeared once the answer was finished, and a card stood in the conversation and beside it | The conversation is live: your words at once, the answer as it comes, a card once, under its words. Only a card without words goes beside it |
| Words that didn't get through were gone | They're back in the box, and it says so |
| Settings showed the program's own codes ("ptt", "bm_george", "cuda") in one long list | Sections, and choices in words. Voices and microphones by name |
| Times came from Windows on some pages and from the time zone in Settings on others, some of them in 24 hours | One way to put a time, in your zone |
| A card or a reminder lay over the clock, and in the PC app's corner it was squashed | The clock takes the room that's free |
| Activity showed some things as raw data | Every kind is put in words, and a test keeps it so |
| Important emails went unmentioned until you asked | A ready-made routine, **Inbox check**: only what's new since the last look, only what needs you, and silence otherwise |

## Next

Phases 10 to 12 took ideas from [jarvis](https://github.com/EricTechPro/jarvis) by Eric Tech
(based on [Roamies](https://github.com/KenKaiii/Roamies) by Ken Kai). Its code is under the
AGPL, so none of it is copied here: what's built is Chronos's own.

The camera ("what am I holding?") is left out for now, by choice.
Football was dropped as a phase: asking Chronos a football question already works, since it
can search the web, so a part of its own would add upkeep and nothing else.

## Open problems

- Important emails aren't watched all the time. Telling what matters needs Claude each time, so
  it would use the plan all day; the Inbox check looks once a day, or as often as you ask.
- Heads-ups about calendars need the calendar's private address. A calendar that
  has none can only be read in conversation or by a routine.
- A cancelled task leaves what it had already done. File moves can be put back
  (Activity › File moves); other changes can't.
- Icons without a name can only be clicked by position, from a picture.
- A task's plan is written by Claude. If it asks for less than the job needs, the
  job ends partly done and says so.
- Something false in an email can still end up in a note. It's marked with where it
  came from and can't approve anything, but it could mislead until you review it.
- What was learned before phase 5, or edited since, has no source on record.
- Forgetting can't reach copies other programs made: Obsidian's file recovery,
  OneDrive, other programs' backups. Nor what Anthropic keeps under the account's terms.
- Backups aren't encrypted. Anyone who can open the file can read the notes in it, the same
  as the vault folder itself.
- Search by meaning works best in English and sometimes offers something unrelated
  when there's no answer.
- A name it has been told to expect can win over a common one that sounds close ("Eva"
  heard as "Aoife").
- With an open microphone, a television or another person counts as somebody
  talking. Chronos can't tell voices apart.
- For its first three seconds or so of talking after the microphone opens, it can't be
  interrupted by voice.
- A sound card that stutters often can still make it pause for a moment by itself.
- What it says on the phone can't be interrupted by voice; the phone's button does that.
- Judging a command by its words can't catch everything: a script Chronos wrote itself is
  asked about when it's run, not read line by line.
- Google connections belong to the Claude account, so Chronos can't tell when
  one has expired until it tries.
- Not tested: several monitors, scaled displays, windows running as administrator.

## Decisions

- **Keep two processes** (a light desktop app and the engine). Grow inside the
  engine rather than adding services.
- **Rules in code, not in the prompt.** The model can be talked round; the
  permission gate can't.
- **When in doubt, a tier up.** An extra question costs a second.
- **Routines never ask and never act.** They leave a question for you. Tasks may
  ask, because you started them and are probably still around.
- **A task is never given a standing yes.** It says what it needs when it starts,
  everything else is refused, and what it does need is still asked by tier.
- **Two background sessions at most.** Each takes about 160 MB of memory and none
  of the graphics card.
- **A cut-off task isn't resumed by itself.** Half of it may already be done, and
  sending or moving something twice is worse than asking you.
- **By name before by position.** Direct commands, then a window's own parts, then
  keys, and a picture with a click last.
- **No blanket yes to pressing buttons.** Filling and pressing is asked every time,
  but once for a list of steps that belong together.
- **Search by meaning sits beside the word search** and never replaces it: names and
  exact words are what it's worst at.
- **Talking over it is off until it's proven, every time.** Not hearing you for a
  moment is better than arguing with itself.
- **Pause first, decide after.** The words take up to a second to recognise. Going quiet at once
  feels right, and carrying on costs little.
- **No separate model for "have you finished?"** One was tried, and it called most
  mid-sentence pauses finished. The words themselves do better.
- **Forgetting goes by your words.** What only means the same is offered, not picked.
- **Files are moved by Chronos's own code, not by shell commands**, so what you
  approve is what happens and it can be undone.
- **Track where a web address came from** (`trail.py`) instead of trying to spot
  bad ones. A search result or a site you named is fine; one that turned up in
  an email is a question.
- **The key to the windows travels after the `#`** in the address: the one place
  a page can read that's never sent, saved or served to another program.
- **An update waits for GitHub's tests, but not forever.** With no result after
  two hours it relies on the self-test and on going back.
- **Plain JSON with a second copy** for reminders and routines. A database would
  be more than they need, and you can read these.
- **No PyTorch in the GitHub tests.** Voice and speech models are checked on the PC.
