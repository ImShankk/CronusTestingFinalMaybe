# How Chronos is built

For whoever changes it next. What it does is in the [README](../README.md);
what's planned is in the [roadmap](../CHRONOS_ROADMAP.md).

## The shape

```
Desktop app (desktop.py: windows, tray, updates)
  │  starts, watches and restarts the engine; talks to it over 127.0.0.1
  ▼
Engine (app.py: one loop, one inbox)
  ├─ in:    talk key or an open microphone (keys, turns, echo, ears) · typing · iPhone (phone)
  ├─ brain: one warm Claude Code session for the conversation (brain)
  ├─ beside it: up to two more sessions, for tasks and unattended routines (tasks, routines)
  ├─ watch: calendars and this PC, by plain rules, in a thread (watch, calendars, health)
  ├─ gate:  every tool call (risk → approvals → gate) → activity log
  ├─ tools: reminders, routines, memory, Windows, screen, files (tools, computer, controls, files)
  ├─ out:   voice (speakable → mouth) · captions and cards (bus) · notifications (webpush)
  └─ server (server, api): the desktop pages, and the phone app via Tailscale
```

The desktop app does no heavy work. The engine runs in a Windows job object, so
it can't outlive the app. Exit code 0 from the engine means "goodbye" and closes
the app; anything else is a crash and it's started again. An engine the app
stopped on purpose is marked first, so its exit is never read as goodbye.

Typed sessions (`chronos.bat chat`) are ordinary Claude Code sessions with
Chronos's tools (`python -m chronos mcp`), a separate process that shares the
same files. Claude Code's own permission prompts apply there.

## One turn

1. Speech becomes text locally, or text arrives from a window or the phone.
2. `app.handle_text`: a waiting question gets the words first, then the instant
   commands (`console.py`), then Claude.
3. `brain.ask` streams sentences. Each is spoken as soon as it's complete.
4. A tool call goes to the gate, and may stop there for your answer.
5. Everything said is saved to history, reminders and results included (as
   `(reminder)`, `(task) name` and so on). Every decision goes to the activity log.

New speech cancels the running turn, never a task (with an open microphone, once
its words show it was meant to: below). Memory checkpoints use the
conversation's session when nothing else is happening and give way the moment
you speak.

## An open microphone

For wake word mode and hands-free (`turns.HandsFree`, one audio thread and one
that turns sound into words). Push to talk doesn't use any of it.

```
speakers ◀─ mouth ─ copy of what's played ─┐
                                           ▼
microphone ─▶ echo.Echo: its own voice taken out ─▶ turns.Voice: is that speech? ─▶ turns.Listener
   ─ somebody's talking ─▶ mouth.hold() ─ words ─▶ app._for_whom ─ "nod", "echo", "room" ─▶ mouth.release()
                                                                 └ meant for Chronos ─▶ app._heard ─▶ the usual turn
```

- `echo.py` is an adaptive filter. It was measured against the two usual
  libraries on recorded speech in simulated rooms, and heard people over loud
  speakers more often than either. `Played` lines up what was played with
  what was heard by one clock; `delay` measures how late the echo is. A slip of one
  millisecond is enough to spoil the filter, so each time the voice starts, and every few
  steps after that, `Echo` compares what comes back with what should and moves with it;
  nothing is believed until that's done (`steady`). Then it works out since when
  (`_over_again`: whatever leaves the least echo), and everything from there, up to half a
  second, is cleaned and listened to again (`Listener._again`). Without that, a "stop" said
  just as the speakers stuttered was lost more often than not. Over hours, `Played.drift`
  keeps the two clocks together.
- The filter's arithmetic is written twice: readably in numpy (`Echo._step`, `_compare`),
  and as two small models (`echo.onnx`, `echo_compare.onnx`) that do the same in one native
  call each. `scripts/make_echo_model.py` builds them; run it after changing either, and a
  test compares the two. If a model can't be loaded, numpy does the work.
- `Voice` is the Silero model that comes with faster-whisper, on the processor.
- Until the filter can take out its own voice (`Listener.sure`), nothing is
  heard while Chronos talks. If it stops for nothing, carries on and stops again, twice
  in a row, it goes back to that. A "right" or "yeah" in between counts for less than
  nothing at all: that's most likely you.
- `mouth.hold(seconds)` wears off by itself. Whatever breaks, Chronos can't be
  left silent.
- The end of a turn is a pause, shorter or longer depending on the words so far
  (`unfinished`). If you go on after it has started thinking, and it hasn't said
  or done anything yet, both halves become one turn (`_heard`, `joining`).
- When you cut it off, the next message to Claude says what you'd heard (`_cut_off`).
- Speech that began over its own voice is marked `over` all the way through.
  `_overheard` never takes a yes from it, at any tier, nor the "confirm" that
  switches questions off. A no always counts.

## Names and words

`words.py` keeps the list (`words` in the settings; by voice, the `learn_word` tool).

- **Hearing.** `Ears.know` shows Whisper the list and the names of the notes under People
  before every sentence, as its `hotwords`. On 96 recordings of 16 uncommon names it wrote
  74 right with the list and 21 without; ordinary speech came out the same (70 wrong words
  in 1,158 against 67). Given names to expect, Whisper also makes them up out of noise, so
  `ears._made_up` drops what repeats itself and short scraps it wasn't sure of.
- **Saying.** `mouth.say` and the phone's voice put in how a word sounds, last of all.
  Captions, and what an open microphone is compared with, keep the written form.
- **Permission questions are said exactly as they're written** (`speak(..., exact=True)`),
  so nothing it has read could teach it to say "delete" as "read". For the same reason the
  tool takes only names and the like, never the words you answer with, and routines and
  tasks don't have it.

## When something breaks

Every part puts itself right, or says that it can't. None of them may take the loop down
with it.

- `brain.py`: `trouble()` sorts what went wrong (sign-in, limit, no connection, anything
  else) into what to say. A session that died is started again on the next question, with
  the conversation picked up. While there is none, `app` also tries every five minutes by itself (`_brain_at`).
- `app.run` handles one item from the inbox at a time; an error in one is logged and said,
  and the next one works.
- `sound.py` is the only place that knows about audio devices changing. PortAudio keeps the
  list it saw first, so to see a new one, everything has to let go of it at once:
  `mouth` and `ears` ask `let_go()` and open again. One look serves everyone waiting for
  it. It watches Windows' default devices.
- numpy gives up its turn at every Fourier transform and any step on more than 500 numbers,
  even a copy, and beside a busy thread on Windows it can be milliseconds before it gets
  it back. Listening has 32 ms for 32 ms of sound, and once took 12 to 18 such turns for
  it: on GitHub's slower Windows machines it fell over four seconds behind. Now it takes
  three or four. The sums are native calls, what's left works on 256 numbers at a time
  (`echo.join`, `loudest`, `loudness`), and when some has piled up it's all taken in one go
  (`HandsFree._read`). Keep to that there. The voice's own thread hands over a copy of what
  it plays and no more; the face's bars are worked out when a page asks (`bus._look`).
- `sound.keep_up()` makes Python's threads take turns every 0.2 ms. By default a busy
  thread can hold the listening one up long enough that it falls behind and can't tell
  Chronos's voice from yours. The desk test runs beside a busy thread for that reason, and
  `tests/desktop/test_pc.py` measures it on a real Windows.
- Chronos's voice stops for you for a second at a time, renewed while you talk
  (`mouth.hold`), so nothing can leave it silent. Time in which the whole PC stood still
  doesn't count.
- Hearing and the voice fall back from the graphics card to the processor when it's full,
  for the rest of that run.
- `config.save_key` writes one setting at a time, whole, and waits out a file that Windows
  has open. The stores do the same (`LockedJson`).
- The desktop windows answer Windows' shutdown at once (`desktop.py`).
- `loops.py` notices when Claude goes round in circles, one `Loops` per session, reset by each thing you
  say. The same call with the same result three times (six for looking), or three misses at one button
  however they're put, and the next is refused with a reason that tells it to look again, try another way
  or say so. A result that's different, or a step that worked, starts the counts over. What you answered
  with a plain no isn't asked again until you've said something.
- `report.py` makes the problem report. It takes lines from the log only if their label is on a list of
  ones about the machinery, and covers what's quoted in them, names, addresses and paths. A new kind of
  log line stays out until its label is put on that list; keep it off if it can hold what was said.

## Repeating times

`reminders.py` is the only place that works out when something is next due, for reminders
and routines. A repeat is a short text (`daily`, `weekly:mon,thu`, `monthly:last`,
`every:2w`; `parse_recurrence` lists them). `pinned` writes the clock time into it when it's
made, so it doesn't move with the clocks, and `next_after` counts in the person's time
zone. A repeat from before that, whose time had slipped, is put right by `_clock_time`.

A routine's time counts once: `routines.finished(due=...)` does nothing for a time that's been
dealt with, and a run keeps its place in `app._jobs` until that is written.

A reminder that has gone off is in `app.rang` for three hours, or until someone deals with
it. The pages and the phone show it with buttons, and all of them (and "snooze", from
`console.again`) end in `app.put_off`, which sets a new one-off with the same words and
origin. It's locked, so two screens can't both do it.

## The pages

They ask for the state several times a second (the phone waits for a change). Two things
let a page stay open while the engine restarts:

- `bus.numbers()`: messages, cards and sounds are numbered from the clock, so a number is
  never used twice. A page knows what it has already shown by them.
- `info.pages`: a fingerprint of the page files. When it changes, a page loads itself again
  at a moment when nothing is half-typed.

**Words and cards belong together.** Every reply, and everything Chronos brings up by itself,
has a number (`bus.new_turn`); its captions and cards carry it, and `history.record` keeps the
cards with the words. `_tell` puts the words up first, then the card, once each.

**The conversation on the PC is live.** `app.html` draws two things: the record (`/api/history`),
and what's being said now (`drawNow`), from the captions and cards in the state. A turn in the
record says when it began (`from`), so the page leaves out the live words it already covers.
Quick answers that are never recorded ("It's ten past four") keep their place by time.

**Settings in words.** `api.SETTINGS` is what can be set and to what; `api.SECTIONS` and
`api.offers` are how the page puts it. A test holds them together.

**The phone.** It keeps the page itself (`sw.js`) and opens from that, so it can be older than
the PC's: `server.py` writes `info.pages` into it, and a page that finds another number loads
itself again. Opening is one request (`/phone/hello?turns=40`: the conversation and the state).
The state has only the last few captions, so after being away, or when something was forgotten
(`past`), it asks for the conversation again (`missed`). Opening the app also wakes
`routine_loop`: a result that was waiting for you is handed over then, not at the next look.
Words are sent compressed.

## Work beside the conversation

Tasks and unattended routines each get a `Brain` of their own, opened with a
`side` dict: its own instructions (`config.WORKER_DISCIPLINE`), its own copy of
Chronos's tools (`tools.server_config(Call(...))`, so a tool knows whose call it
is), its own pre-approved list, trail and log label. It isn't given connected
accounts unless it needs them. It never becomes the conversation picked up at
the next launch.

```
start_task (the conversation makes the plan) ─ queue ─ session ─ work
   ─ anything changed, failed or refused? ─ check, with Chronos's own record in front of it
   ─ status from the steps and errors ─ saved ─ handed over when it's quiet and you're there
```

- `tasks.py` holds the rules (`judge`), the record (`TaskStore`) and the runner
  (`Manager`). It knows nothing about voice or screens, so the tests run it alone.
- `Chronos._gate` takes a `Who`: none for the conversation, a task, or a routine.
  A task goes through `tasks.judge`, which can only be stricter than
  `risk.decide`. `risk.outside` says which tools bring in words from elsewhere;
  once one has run, standing approvals no longer cover that task's changes.
- `Chronos.pending` is the one question your next words would answer.
  `Chronos.questions` is every question tasks have open; buttons answer by id. A
  task's question only becomes `pending` when the line is settled, and steps
  aside for anything that doesn't sound like an answer (`gate.answer_to_task`).
- Results go through one hand-over (`_hand_over`), oldest first, one at a time.
  What you were told that the conversation's session didn't say itself is put in
  front of your next turn (`_meanwhile`), so "yes, do that" makes sense to it.
- A task is saved at every step. At launch, anything still marked as going on was
  cut off: it's marked `interrupted` and you're told once. Nothing is redone.
- At closing, tasks are written down first and stopped second.

## Permissions

`Brain._route` (a hook that runs before every tool) → `Chronos._gate` (`app.py`) → your answer.

| File | Its job |
|---|---|
| `risk.py` | Fixed rules: a tool call in, a tier out (low, medium, high) with the reason. Unknown tools are high. A command is judged by its worst part, once as written and once with quotes, folders and other disguises taken off; one that hides what it runs is high |
| `trail.py` | Which web addresses came from a search or from you, and whether anything from outside has been read. After that, a long address in the browser is high too: it could carry something out. Reset with the session; a session picked up again counts as having read something |
| `approvals.py` | What a yes to a medium-risk question covers from then on. High risk never gets a key here |
| `gate.py` | The spoken question, and what counts as a yes. `judge_overheard` is the stricter version for an always-on microphone |
| `tasks.py` | What a background task may do: never more than it said it needs |
| `activity.py` | The log, with keys and passwords masked |

Rules to keep when adding a tool:

- Give it a tier in `risk.py`. Leave it out and it's high.
- If a yes should be remembered, give it a narrow key in `approvals.kind`, and
  teach `_still_good` that the key is allowed.
- Decide what happens in background work. The default is refused. For tasks, that
  means `tasks.need_for` and `tools.TASK_HANDS` or `TASK_FILES`; if it brings in words from
  outside, `risk.outside` too.
- Add it to `selftest.ALWAYS_ASKED` if it must never go ahead by itself. An
  update that breaks one of those is undone.

- If its input can be wrong in a way that only shows when it runs, add a check to
  `gate.refusal`, which runs before you're asked. A malformed call never reaches you.

## Heads-ups

```
Watcher.tick (a thread, every 30 s) ─ calendar due? ─ fetch ─ compare with the last look ─ seen twice? ─┐
                                    └ PC due? ─ read ─ wrong for ten minutes? ─────────────────────────┤
                                                                                                       ▼
    said, sent or shown ◀─ ready(): quiet hours, limit, spacing, where you are ◀─ the list (Heads, watch.json)
```

- `plan.py` keeps the last word on how full your Claude plan is. It arrives with every
  reply (`RateLimitEvent`), to any session, and becomes a heads-up through `Heads.pc`.
- `calendars.py` and `health.py` are functions of their input: text in, events and
  changes out; readings in, troubles out. `watch.py` decides whether and when.
  None of them knows about voice or screens. `test_watch.py` replays days minute
  by minute against pretend calendars, with no waiting.
- Everything noticed gets a key, and a key is only ever used once (`_note`). What's
  said is marked as told before it's said: after a crash, something may go unsaid,
  never said twice. The words are worked out again at that moment, so "tomorrow"
  is still right the next morning.
- The app asks `ready()` last in `_hand_over`, so a heads-up never comes before a
  result you asked for. It's told through `_tell`, like those, so the
  conversation knows about it.
- Quiet hours and the limit are for heads-ups only. Reminders, routines, tasks and
  follow-ups keep their own rules.
- To watch something new: a function that turns a reading into a key and a
  sentence, a topic in `watch.TOPICS`, a call in `Watcher.tick`. If it needs Claude
  to judge it (email would), it isn't a heads-up but a routine.

## Memory

The vault's notes are the memory; everything else about it can be rebuilt.

```
memory_search ─┬ words: SQLite full text, best match first ─────────┬─ ranks added up ─▶ hits, each saying
               └ meaning: the question and every piece as numbers ──┘   how it matched, and if it's out of date
```

- `memory.py` cuts a note into pieces: a heading with its text, and each line that
  has an end date by itself. A piece's numbers are kept until its text changes, so a
  search costs a few milliseconds. `CLOSE` is how alike a question and a piece must
  be. `tests/desktop/test_real_meaning.py` measures it: 38 questions that avoid the
  notes' words, and 12 with no answer. With the real model 33 come first (19 by words
  alone) and 36 in the first three; 3 of the 12 still find something unrelated.
- `meaning.py` runs the model on two processor threads, never the graphics card. The
  libraries came with speech recognition. The download is checked against a fixed
  fingerprint. `Chronos.memory_loop` fetches it, and learns new text a little at a time
  while nobody's talking.
- `review.py`: `Watch` compares a note before and after each write and logs a
  fingerprint of each new line with who wrote it and what had been read from outside.
  The words themselves aren't in that log. A line that's edited later has no source.
- `forget.py`: `find` → a numbered list, good once → `forget`. Before anything goes, all of
  it is written to `state/forgotten/`, so a crash halfway can be put back. Then the
  notes, lines, turns and tasks go, and `scrub` clears what quoted them: the index (and
  the file's unused space), the action log, `chronos.log`. `Chronos.after_forgetting` starts
  the conversation afresh if it held any of it, and deletes Claude Code's transcripts
  that do, only ones Chronos itself made.
- Only words you gave decide what's picked. A match by meaning is offered, never ticked.
- `forget` and `put_back_forgotten` are high risk, refused in tasks and routines, and not
  given to routines at all: an email can't talk its way into deleting your notes.
  Claude can't read `state/forgotten`.
- A new place that stores what was said needs a line in `forget.scrub`.
- A new session is started with `Chronos._start_afresh`, never `brain.restart(fresh=True)` alone: a
  reply still being said belongs to the old one, and cutting it off must not hand its words to the new one.
  `test_forgotten_words_are_in_no_file_at_all` searches every file for them.

**Looking back.** `memory_search` takes days as well as words. With words, `MemoryIndex.search(days=)`
keeps to what's dated on them (a conversation by its day, a note by the date in its name, or
else the day it was last changed). Without, `lookback.told` gathers what's on record, each part
with its own share of the room (`NOTES`, `TALK`, `REST`). It reads the stores as they are and
keeps nothing, so there's nothing for `forget.py` to clear.

**Undoing a change.** Writing to memory never asks, so `earlier.py` keeps what a note said
before each change, by Chronos (`review.Watch`, the hooks around every tool) or in the
app: thirty copies a note at most, for a month, in `state/earlier/`. The Memory page
shows one in the editor and Save puts it back. Forgetting deletes every copy that has what's
going, and all copies of a note it takes lines from.

### Cards

`show_on_screen` puts markdown on a card. `bus.card(rich=True)` keeps it as it came
(`rich`) beside a plain version (`text`, for search, the phone's notifications and pages
that haven't been reloaded). Cards made by Chronos itself, such as the exact command
you're being asked about, are never `rich`: they're shown to the letter.

`face/phone/cards.js` draws them for all three pages. It's under `phone/` because that
folder is the part a phone may fetch. What a card says can come from a web page or an
email, so it's built with `textContent` and never as HTML, a link shows which site it goes
to, and nothing but `http(s)` is a link. A ```` ```chart ```` or ```` ```flow ```` block it can't make sense of is shown as
the text it is.

A mistake in a page used to look like "Chronos is restarting". It now goes in the log as
`[page] ...` (`/oops`), and `tests/desktop/app_pages.py` opens every page in the app's own
browser engine and fails if there is one.

## Working in apps, and with files

Three ways to do something on the computer, surest first. The order is in
`config.VOICE_DISCIPLINE`; the code doesn't force it.

1. Direct: open an app, a file or a page, arrange a window, press a media key
   (`computer.py`), move files (`files.py`).
2. By name (`controls.py`), through UI Automation, or words read by Windows' text
   recognition when the app describes nothing.
3. Keys, then a picture and a click by position (`computer.py`).

`controls.py` keeps the last reading of each window (`_readings`). A step carries
a number and a name, and both must match the reading (`_planned`): once before
you're asked, once before anything is touched. Each part is then looked at again
before it's used. `Element` is what a part of a window looks like; `_Real` is
Windows' version, and the tests have a pretend one. Everything that talks to
another program runs on one helper thread (`_Helper`), which is left behind and
replaced if that program hangs. `computer._responds` asks first, because drawing
or moving a frozen window freezes whoever tries.

`files.py`: `plan` → an exact list in memory → one question → `move`. The record
is written before the first file moves, and undo works from the files themselves,
so it's right even if Chronos stopped halfway. Only `os.rmdir` ever removes
anything: a folder it made, if it's empty again.

A box in front of its window (Windows says so for real dialogs, `role=dialog` does on web pages) is
listed first, and the parts behind it are marked out of reach and refused. After a step the reading is
compared with the one before, and the answer says what changed, that a box opened or closed, or that
nothing did. Buttons of older-style .NET apps get a click put in their queue: pressed through
accessibility they stay inside the press while the box they opened is up, and the whole app can't be read
until it's closed. A box that can't describe itself is read off its own picture. For a button that sends, it says plainly when it can't tell whether it went.

### Pointing, and being shown

`pointing.py` draws rings over the screen: small layered windows that let every click
through. With an item from `read_window` the ring follows the control. `wait_for_click`
answers when that spot has been clicked, with what changed, which is how a walk-through
goes one step at a time. It's allowed in the conversation only.

`shown.py` is the other way round. While the talk key is held, a mouse hook turns a drag into a box
(`Lasso`); a plain click still reaches the app below. The hook exists only while the key is
down. The picture, or the words selected in the window in front when the key is
tapped twice (`controls.selection`), becomes
`app.shown`, goes with the next question, and is let go of after five minutes. It never
includes a password field or one of Chronos's own windows.

`dictate.py` types what you say into the window in front, when Shift is held with the talk key
(`TalkKey.shifted`; any other key makes it a shortcut and not dictation). It runs on the talk key's
thread and never reaches the conversation: Whisper, then `computer._type`. It's your own key press, so
it doesn't go through the gate, and there's no tool for it, so Claude can't start it. Nothing Chronos
is doing is stopped; its voice pauses while you talk. The words aren't logged or kept, except in
memory as the last thing "copy that" can copy, and on a card when they couldn't be typed.

"Read this to me" (`_read_out`) and "copy that" (`_copy_that`) are worked out in the app too, from exact
phrases in `console.py`. Claude is told that something was read out, not what it said. A request that ends in "...on my clipboard" goes to
Claude as usual, and the app copies the card or answer when the turn has ended, so there's no
clipboard tool that a web page could talk Claude into using.

**Listening for an answer** (`listen_for_answers`, off unless you switch it on): in push to talk, when
the voice has finished and the last thing said was a question, or a permission question waits,
`Chronos._listen_for_answer` opens the microphone for `ANSWER_S`, with the same `turns.HandsFree` as the always-on
modes, and closes it again. What's heard takes the same path (`_heard`, `_overheard`), so the
stricter rules for a yes apply, and the spoken question says "Chronos, yes" when that's what it takes. The talk key, the
phone and dictation end it at once.

`computer.above_us` compares Windows' integrity levels, because Windows drops what an ordinary program types
or clicks in an administrator's window and reports success.

The bundled Claude Code writes every picture it's sent into its own record, and a copy in the
temp folder. `forget.drop_pictures` takes both away once they're 15 minutes old, and all of them when
Chronos closes. It touches only the records of Chronos's own folder.

## Who can talk to the engine

It listens on 127.0.0.1 only.

| Who | How it proves itself | What it can do |
|---|---|---|
| Chronos's windows | this launch's key, after the `#` in their address (or from the desktop app's bridge) | everything in the app |
| A browser window (`chronos.bat browser`) | a one-time ticket, good for two minutes, swapped for the key | the same |
| Typed sessions | the lesser key in `state/face.json` | show a card, show the face, close |
| The phone, via Tailscale | its paired device's cookie | the phone pages and requests only |
| Anything else on the PC | nothing | see that Chronos is running, and whether it's busy |

The full key is never in a page, a file, the log, or the environment of commands
Chronos runs. This keeps ordinary programs and web pages out. It can't stop
malicious software already running under your Windows account, which could read
the app's memory.

## Files to and from the phone

`Chronos.put_on_phone` notes a file in `state/shared.json` and puts up a card whose `file` part holds a number,
name and size, never the path. `GET /phone/file?id=` serves only what's on that list, in pieces if asked, as a
download with a `sandbox` policy, so a web page among the files can't act as the phone app. The page fetches it on a
tap and hands it to the phone's share sheet.

`POST /phone/upload` is the one request whose body isn't read into memory. The cookie and the header are
checked first; `share.receive` writes to a `.part` file in Downloads and renames it when the last byte is in. Claude hears
of the file with your next question (`app.told`), and nothing is read or run by itself.

Both skip `PhoneApi.handle`, which is for small JSON, and use the same `Devices.find`.

## Timers, quiet time, lists and the start of the day

A timer and quiet time are reminders of another kind (`kind` is `timer` or `focus`), so
there's one clock, one file and one loop (`reminder_loop`) for all of them. Timers keep
milliseconds and wake the loop exactly (`_look_ahead`); `_ring_again` rings one again until
it's dealt with. `quick.match` recognises them when the sentence is that and nothing else;
anything longer goes to Claude, which has the same things as tools.

During quiet time (`_hushed`) `_hand_over` holds back everything Chronos would say by itself.
Reminders and timers don't go through it, so they always come out, and a question from a
background task shows on screen without being read out.

`lists.py` keeps every list in one file. Everything that changes one, from voice, the app or
the phone, ends in `Lists.change`, and the pages are told by a number (`stamp`) that goes up,
then fetch the lists themselves: what's on them never travels with the ordinary state.

`today.compose` writes the start of the day by rule, without Claude. `today.json` holds the
date it was last said, written before it's said, so it can be missed but never said twice.

## Backups, and how-tos

`backup.py` makes one zip a day in the housekeeping of `_memory_tick`, with a manifest
(`backup.json`) of checksums. It copies through each store's own lock, so nothing is half
written. What goes in is a list of names in the module, never "everything in `state/`": a new
file is left out until it's added there, on purpose, since some of them let you in.

- `compare` works out what's missing or different against the running stores, and `put_back`
  applies only that. It adds and never deletes, and makes a `before` backup first.
- A path from a zip is only used after `_allowed` and `_part` agree it stays in the vault or
  is one of the known files.
- The app applies settings through `DesktopApi._change`, so they take effect like a change on
  the Settings page. `permission_mode` and the like are never put back.
- `forget.scrub` calls `backup.clean`, which rewrites every backup that holds what's going.
  `backups.json` remembers the copies made in `backup_dir`; only those are ever tidied or
  cleaned, and one that can't be reached is marked and done later.

`howtos.py` writes a note per job. `index` is added to the system prompt of every session, side
sessions too, so the names must stay one line and short (`SHOWN`, `SHOWN_CHARS`). The folder is
high risk in `risk.classify_path` and `classify_command`, so no other tool is a way round the
question.

## Files in `state/`

| File | Written by | If it's damaged |
|---|---|---|
| `reminders.json`, `routines.json`, `tasks.json`, `moves.json`, `phone.json` | `LockedJson`: lock, write fully to disk, replace, then a `.bak` copy | set aside as `.damaged.json`, restored from `.bak`, and you're told |
| `watch.json` (holds the calendars' private addresses, so it's guarded like `phone.json`) | `LockedJson` | the same |
| `approvals.json` | `approvals.py` | nothing is approved; it asks again |
| `lists.json` (lists, and deleted ones for a week) | `LockedJson` | the same |
| `today.json` | `today.py`: the day the start of the day was last said | it's said again |
| `shared.json` (where the files are that your phone may fetch, for a week) | `LockedJson` | the same |
| `pages.json` (the web pages being watched, and fingerprints of their lines) | `LockedJson` | the same |
| `news.json` | `about.py`: the newest entry of `docs/WHATS_NEW.md` you've seen | the last three are shown again |
| `update.json` | `update.py` | treated as no update in progress |
| `conversations/`, `activity/` | one line per entry; rewritten only to forget something | the bad line is skipped |
| `learned.jsonl` | `review.py`: how each remembered line was learned (fingerprints, not words) | the bad line is skipped |
| `earlier/` | `earlier.py`: what notes said before they were changed, for a month | that copy is skipped |
| `backups/` | `backup.py`: a zip a day | that one is skipped, and can't be put back |
| `backups.json` | `backup.py`: the copies made in your second folder | treated as none; they stay there |
| `forgotten/` | `forget.py`: one file per time, for seven days | it can't be put back |
| `memory.db` | `memory.py` | deleted and rebuilt from the vault |

A file that can't be read (as opposed to a damaged one) raises an error rather
than looking empty, so it can't be overwritten with nothing. An entry that makes
no sense is skipped and left in place.

## Updates

```
every 20 min ─ new version? ─ tests passed on GitHub? ─ edits here? ─ take it
                                                          ├ other files, or other lines: both, with a copy on kept/<date>
                                                          └ the same lines, or commits: wait and say so
   ─ install packages ─ self-test in another process ─ wait for 3 quiet minutes
   ─ restart the engine silently ─ up for 3 minutes? ─ keep it
any "no" after taking it ─ back to the last good version and your edits, skip this one
```

- `state/update.json` records what's being tried and what to go back to. A
  second update arriving before the first is proven keeps the older, proven one
  as the way back.
- When the desktop app's own files changed, only an app running them can
  confirm the update. A version that's launched three times without staying up is
  undone at the next launch.
- Edits of yours are never lost: a snapshot of the folder is committed to a `kept/`
  branch through an index of its own, so git's staging area and your files aren't
  touched, and only then are the files changed, all of them or none. What counts as
  an edit is anything no version on GitHub had. `git merge-tree` does the merging
  (git 2.38 or newer; with an older one it waits instead).
- The engine asks for an update by leaving `state/update.ask`; the desktop app, the
  only one that updates, looks for it every second.
- After an update of its own files, the app starts its successor and stays for
  half a minute to see it stand. Everything the app starts dies with it (a Windows
  job object); the successor is started outside of that.
- Pushing to `main` is what ships. Push to another branch first and let the
  tests run there.

## Tests

`python -m pytest tests`. They never touch your real settings or state
(`conftest.py` points both at temporary files, and fails the run if either
changed), and can't start a real Claude session. `test_flow.py` runs a whole
simulated session; `test_tasks.py` runs tasks with a scripted Claude through the
real gate; `test_watch.py` replays days of changes, and `test_heads_up.py` has them
said by the running app. `test_natural_voice.py` plays recorded speech to the
running app at a virtual desk (`virtual_desk.py`: speakers, a room and a microphone,
in real time). GitHub runs all of them
on Windows and Linux without PyTorch; the voice, the GPU, the phone and the
real room are checked by hand.

`tests/desktop` works real windows: a throwaway form, Notepad, Edge, File
Explorer, and an app frozen on purpose. It also reads that PC's health and a public
calendar, and downloads the search model to ask it known questions and the speech
model to interrupt it. An ordinary run skips it. GitHub runs it
on a spare Windows desktop (the `desktop` job); here it needs
`CHRONOS_REAL_DESKTOP=1` and your hands off the keyboard for a minute.
