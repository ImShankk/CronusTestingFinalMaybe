# Chronos

A personal AI for Windows that remembers, talks, and keeps time. Hold a key (or just say "Hey Chronos"), speak, and it answers out loud a moment later while a face on your screen shows it listening, thinking and speaking. Underneath it is Claude Code, so it does real work on your PC, and its memory is a folder of markdown notes it reads and writes itself.

Speech recognition and the voice run locally on your graphics card; only the thinking goes to Claude.

> Chronos succeeds **Cronus**, an earlier assistant in this repository's history (tag `cronus-final`). Its architecture is modeled on Jared Rhodenizer's [fullstack-agent](https://github.com/jaredrhod/fullstack-agent) (memory vault + voice + face); the code here is written from scratch.

## What it does

- **Talks.** Push-to-talk (Right Ctrl), wake word ("Hey Chronos, ..."), or hands-free. Replies stream sentence by sentence and can be interrupted at any moment. With the microphone always on you just talk over it: it goes quiet, listens, and either answers you or carries on where it was.
- **Works.** Reads, writes and searches files, runs commands, browses the web, and uses whatever accounts your Claude Code has connected (Gmail, Calendar, Docs and so on).
- **Asks first, by risk.** Fixed rules in code sort every action into three tiers. Reading and memory notes never ask. Ordinary changes are asked out loud ("Quick check: I want to... Okay?") unless you've told it to stop asking. Deleting, installing, sending, system settings and the like are always asked, and the question says why ("this one deletes files"). Only a plain yes or a click approves, and every decision is logged. With the microphone always on, a high-risk question needs its name too: "Chronos, yes".
- **Remembers.** An Obsidian-compatible vault of notes: who you are, what's open, a daily log. It searches the vault and every past conversation, by meaning as well as by words, before answering questions about the past, can look back over any day or week ("what did I do yesterday?"), says so when something isn't there instead of guessing, and after a quiet spell writes a short checkpoint of the conversation into the vault on its own. Every note keeps what it said before each change for a month, so a careless edit can be undone (Memory, **Earlier versions**). You can look over what it has learned and where it came from, and tell it to forget anything.
- **Learns your way of doing things.** Walk it through a job once and say "remember to do it like that". You see the steps before they're kept, and it follows them the next time.
- **Backs itself up.** A copy of everything it knows is made each day, on this PC and in a second folder if you choose one. Putting something back shows what's missing or different first, and never deletes what you've made since.
- **Works your PC.** Opens apps, files, folders, pages and Settings pages; brings windows forward, snaps, minimizes and closes them; plays, pauses and skips music and sets the volume. In other apps it reads what's in a window and presses buttons, fills in fields and picks from lists by their names, and types or clicks when it has to. It looks at your screen (or reads a window) only when what you asked needs it, and a red "looking at your screen" sign lights each time. With the Chrome switch on, it can also work in your real Chrome through the Claude in Chrome extension.
- **Shows you where.** Ask "where do I click?" and it puts a ring round the spot on your screen, one step at a time, and moves on when you've clicked. Or show it something: hold the talk key, draw a box with the mouse, and ask about what's inside.
- **Types what you say.** Hold Shift with the talk key and your words go wherever the cursor is: an email, a document, a chat. "Read this to me" does the reverse with what you've selected, and "copy that" puts the last answer on the clipboard. All three stay on the PC.
- **Keeps time.** Spoken reminders, including repeating ones ("every weekday at 9") and ones that wait for something to happen ("when I'm back", "next time I open Photoshop"). When one goes off, say "snooze" or tap **10 min**, **1 hour**, **Tomorrow** or **Done**, on the PC or the phone. And instant answers to "what time is it". Timers ("ten minutes for the pasta") ring to the second on the PC and the phone, and work without the internet. "Focus for 45 minutes" keeps everything but your reminders and timers back until it's over.
- **Keeps your lists.** "Put milk and eggs on the shopping list", "what's left to pack?". The same lists are in the app and on the phone, to tick off in the shop. The first time you're at the PC in the morning, it says in a sentence or two what's on today.
- **Organises files.** "Organise my downloads" gets a plan first: which file goes where, on screen, with one question for the whole list. It never overwrites or deletes anything, and "put them back" (or the button under Activity › File moves) undoes it.
- **Works on its own.** Routines run on a schedule or when a new file lands in a folder: a morning briefing (weather, calendar, email, reminders, what's open, one idea), an inbox check that only speaks up when an email needs you, a muse that brings you one idea, question or connection about what you're working on, or anything you describe ("every Friday at 5, sum up my week"). Setting one up is always asked. What a routine finds waits until you're at the computer, then it's spoken. Chronos also follows up on things you said you'd do ("Did you call the landlord?").
- **Takes on bigger jobs.** "Prepare everything I need for tomorrow" becomes a task: Chronos makes a plan, works through it in the background while you carry on talking, asks before changing anything, checks its own work, and tells you how it went when there's a quiet moment. You can watch the plan, or cancel, on the PC and the phone.
- **Notices things.** Give it your work rota's or your calendar's private address and it tells you when a shift moves, disappears or clashes with something else. It also warns you when a drive is filling up or failing, memory has run out, the graphics card is too hot, or your Claude plan is nearly used up. It keeps quiet at night, speaks up at most a few times a day, never says the same thing twice, and only ever suggests: nothing happens unless you say yes. It does this by fixed rules on your PC, so it uses none of your Claude plan.
- **On your phone.** A home-screen app for your iPhone (no App Store): type or hold to talk, hear replies in the same voice, answer its questions with a tap, and get reminders, follow-ups, and routine and task results as notifications. It works anywhere with internet (school, work, mobile data) through Tailscale, a free private network between your own devices. The PC stays on, running Chronos.
- **Shows things.** The face displays captions, upcoming reminders, cards with what's better read than heard (lists, tables, code, small charts, step-by-step diagrams), and Allow/Deny buttons. Long answers get a short spoken headline with the detail on screen.
- **Lives on the desktop.** A tray icon, a small floating companion (the astrolabe, the last line, a text box), and a full window with your conversation history, reminders, memory browser and editor, voice picker, settings, activity log and health.
- **Keeps going.** If the internet drops, Claude Code stops or your headphones are unplugged, it says what's wrong and carries on as soon as it can, without a restart.
- **Looks after itself.** It takes new versions from GitHub on its own, but only ones that passed their tests, and goes back to the version that worked if a new one doesn't run properly here.
- **Says things properly.** Times, dates, money, units and abbreviations are turned into spoken form before the voice sees them ("17:45" is "five forty-five p.m."). Tell it once how a name is said ("it's pronounced shi-vawn") and it says it that way, and hears it right too.

## Requirements

- Windows 10 or 11
- Python 3.11 (`winget install Python.Python.3.11`); the voice engine doesn't support 3.13+ yet
- [Claude Code](https://claude.com/claude-code) with a Claude subscription, signed in
- A microphone and speakers; an NVIDIA graphics card is recommended (it runs everything on the CPU too, just slower)
- The Microsoft Edge WebView2 runtime for the desktop app (built into Windows 11; on Windows 10, install it from Microsoft if the app doesn't open)
- About 4 GB of disk for the Python environment and models (1.5 GB without a GPU)

## Install

```bash
git clone https://github.com/ImShankk/CronusTestingFinalMaybe.git Chronos
```

```bash
cd Chronos
```

```bash
setup.bat
```

`setup.bat` creates the Python environment in `%USERPROFILE%\.chronos\venv` (outside the project, so the folder can move), installs the packages (the GPU build of PyTorch when it finds an NVIDIA card; `setup.bat cpu` skips that), downloads the voice and speech models, registers Chronos's tools for typed Claude Code and Codex sessions, puts a **Chronos** shortcut on your Desktop, and runs the health check. Re-running it is safe and fast: it never overwrites your own files.

Then sign Claude Code in, if it isn't already:

```bash
claude auth login
```

### Make it yours

Setup creates your private files from the public templates (none of them is ever committed):

| File | What to change |
|---|---|
| `CLAUDE.md` | Replace `[YOUR NAME]`, `[YOUR CITY]`, `[YOUR TIMEZONE]`. This is who Chronos is; edit the personality freely. (`AGENTS.md` is the same file for Codex.) |
| `chronos.json` | `user_name` and `timezone` (an IANA name such as `America/Denver`), plus voice and mic settings below. |
| `vault/` | Your memory. Chronos fills it in; open it in Obsidian to read along. |

Or open a typed session (`chronos.bat chat`) and ask Chronos to personalize itself.

## Use it

Double-click **Chronos** on the Desktop or in the Start menu (or run `chronos.bat`). The companion appears in the bottom-right corner, a tray icon appears by the clock, and Chronos greets you after about 15 seconds of loading; the greeting means it's ready.

- **Talk:** hold **Right Ctrl**, speak, let go. Press it while Chronos is talking to cut in.
- **Have it typed:** hold **Shift** with Right Ctrl, speak, let go: it's typed where the cursor is. Chronos never presses Enter for you.
- **Type:** the box in the companion, or the Conversation page of the full window.
- **The full window:** the ⤢ button on the companion, or click the tray icon.
- **Move the companion:** drag it by the dial. Always-on-top is a tray menu tick.
- **Hide:** the – button or closing a window hides it; Chronos keeps running in the tray.
- **Stop it talking:** say "stop", press Esc, press the talk key, or Stop in the full window.
- **Quit:** **Quit Chronos** in the tray menu, or say "goodbye Chronos". Launching it again while it runs just brings the windows back.
- **Start with Windows:** tick **Launch at login** in the tray menu or in Settings (off by default; it then appears in Task Manager's Startup apps). It starts in the tray, without a window.

If the engine (the part that listens, thinks and speaks) crashes, the app restarts it within seconds, up to three times in two minutes, and tells you in a notification. Closing or crashing the app always takes the engine with it.

| Command | What it does |
|---|---|
| `chronos.bat` | Start the desktop app, no console window |
| `chronos.bat browser` | The older mode: the face in an Edge app window, no tray |
| `chronos.bat console` | Start with a console showing the conversation and accepting typed input |
| `chronos.bat chat` | A typed Claude Code session as Chronos (same memory and tools, no voice) |
| `chronos.bat text` | Spoken replies and the face, typing instead of the mic |
| `chronos.bat phone` | Phone access: status; `phone setup` turns it on, `phone pair` prints a pairing QR code |
| `chronos.bat doctor` | Check every part, including a live Claude request (`doctor --offline` skips that) |
| `chronos.bat report` | Save a problem report in Downloads: how it's doing and what the log says went wrong, without your words, notes, names or addresses. It's sent nowhere |
| `chronos.bat voices` | Hear each voice to pick one |
| `chronos.bat face` | The face alone, acting out a demo |
| `chronos.bat bench` | Measure the voice pipeline (`bench <label> --brain` adds Claude timing) |
| `chronos.bat voicelab` | Render every candidate voice engine and open the audition page (see below) |
| `chronos.bat memory search <words>` | Search memory from a terminal (also `memory stats`, `memory reindex`, `memory dupes`) |
| `chronos.bat backup` | Back up notes, reminders, routines, lists, conversations and settings now |
| `chronos.bat restore` | Look through the backups and put something back; works when the app doesn't |

### Heads-ups: letting it notice things

Open **Heads-ups** in the full window. The PC warnings work straight away; calendars need their private address, once:

- **7shifts** (most rota apps have the same): sign in on the website, not the phone app. Under Schedules, open Tools and find the calendar sync link. Leave "Someone else makes this one" ticked, so every change counts.
- **Google Calendar**: on a computer, go to calendar.google.com › Settings › your calendar under "Settings for my calendars" › **Integrate calendar**, and copy the **Secret address in iCal format**. Untick the box: in your own calendar, only what other people move or cancel is news, and anything that overlaps. (A work or school account may have this switched off.)

Paste it, give it a name, and press **Watch this calendar**. What's in it now is the starting point; you hear about what changes from then on. Chronos looks every ten minutes. How quickly a change reaches the address is up to the website, and some take hours.

On the same page: quiet hours (22:00 to 08:00 to begin with), how many heads-ups a day (5), which kinds you want, how the PC is doing now, and everything noticed lately with what became of it. You can also just say it: "leave me alone until three", "stop telling me about disk space", "what shifts have I got this week?", "why is my PC slow?".

### Choosing a voice

`chronos.bat voicelab` has every candidate engine say the same six conversational lines, measures each, and opens an audition page so you can listen side by side. The full window's **Voice** page shows the same page plus the Kokoro voices, with **Try** (hear it now) and **Use** (keep it).

The engines other than Kokoro run in their own Python environments under `%USERPROFILE%\.chronos\voicelab`, so trying them can't break Chronos. Install them with:

```bash
powershell -ExecutionPolicy Bypass -File voicelab\install_engines.ps1
```

Measured on an RTX 3060 Ti, each line fed sentence by sentence the way Chronos speaks (December 2026). "Heard right" is the share of words Whisper transcribed exactly as intended. It measures clarity, not how natural a voice sounds; for that, listen.

| Engine | Licence | First sentence ready | Speed vs real time | Graphics memory | Heard right |
|---|---|---|---|---|---|
| Kokoro-82M (current), 8 British voices + blends | Apache 2.0 | 0.07–0.09 s | ~26× | ~0.7 GB | 93–96% |
| Piper, 5 en_GB voices | GPL-3.0 runtime | 0.04 s (0.22 s for "high") | 5–27× (CPU) | none | 89–96% |
| Kyutai Pocket TTS, 14 built-in voices | code MIT; weights: see model card | 0.08–0.11 s | 2.3–3.1× (CPU) | none | 90–97% |
| Chatterbox Turbo, 4 synthetic British references | MIT | ~0.7 s | 1.8× | ~3.3 GB | 88–94% |

Chatterbox and Pocket TTS can copy a voice from a short clip; the lab only uses voices Kokoro generated, never a real person's.

### Things to say

Anything goes to Chronos: "what's on my calendar tomorrow", "prepare everything I need for tomorrow", "how's that task going?", "remind me at 5:30 to call Mom", "remind me every weekday at 9 to check applications", "on the last day of every month, remind me about rent", "again in ten minutes", "skip tomorrow's", "move the dentist one to Thursday", "when I'm back, remind me to take the washing out", "find the cheapest flight to Vancouver next Friday", "put that link on screen", "open Spotify and play", "put Chrome on the left and VS Code on the right", "volume to 30", "what's this error on my screen?", "help me understand that error", "fill in that form with my name and tick the updates box", "organise my downloads", "actually, put them all back", "give me a morning briefing every weekday at 7", "be my muse every afternoon", "when a PDF lands in Downloads, tell me what it is", "run my briefing now", "pause my routines", "it's pronounced shi-vawn", "do I work on Saturday?", "how's my PC doing?", "no heads-ups until tomorrow at nine", "what's new?", "how do I change your voice?", "update yourself".

These exact phrases control the session itself and never reach the model:

| Say | Effect |
|---|---|
| "what time is it" / "what's the date" | answered instantly, locally |
| "stop" | stop talking and drop what it was answering (background tasks carry on) |
| "cancel the task" / "cancel all tasks" | stop a background task, or everything running in the background |
| "think harder" / "quick mode" | effort high / low |
| "wake word mode" | listen for "Hey Chronos"; follow-ups within 20 s need no name (saved) |
| "push to talk" / "hands free" | hold the key / act on everything heard (saved) |
| "stop asking for permission", then "confirm" | ordinary changes go ahead without asking; high-risk ones are still asked (saved) |
| "start asking again" | ask before every change (saved) |
| "clear the session" / "compact the session" | fresh conversation / summarize to save context |
| "goodbye Chronos" | shut down |

## Settings (`chronos.json`)

| Key | Default | Notes |
|---|---|---|
| `user_name` | `""` | used in the greeting |
| `timezone` | `""` | IANA name; empty uses the PC's clock |
| `model` | `claude-opus-5-5` | full model id |
| `deep_model` | `""` | model for "think harder" (empty: same model, more effort) |
| `effort` | `low` | low keeps spoken replies quick |
| `ptt_key` | `right_ctrl` | e.g. `f9`, `home`, `scroll_lock`, `right_alt` |
| `mic_mode` | `ptt` | `wake` (say "Hey Chronos") or `open` (hands-free) |
| `talk_over` | `true` | with the microphone always on: stop and listen when you talk over it. Off, it doesn't listen while it's talking |
| `mic_device` | `""` | part of a mic's name to pin it; empty uses the Windows default |
| `voice` | `bm_george` | Kokoro voice; first letter is the accent (`b` British, `a` American) |
| `words` | `[]` | names and words to know, so they're heard right: `"Ngozi"`, or with how it's said, `"Siobhan = shi-vawn"`. People with a note under People are listened for without this. In the app: Settings › Names and words to know; saved there or by voice, it applies at once |
| `speed` | `1.15` | speaking rate inside the voice model (1.0 ≈ 165 words/min, 1.15 ≈ 185) |
| `stt_model` | `small.en` | `base.en` faster, `medium.en` more accurate |
| `stt_device` / `tts_device` | `auto` | GPU when available, else CPU |
| `permission_mode` | `ask` | `auto`: medium-risk changes go ahead without asking; high-risk ones are always asked |
| `checkpoint_idle_minutes` | `10` | quiet minutes before a memory checkpoint; `0` turns them off |
| `computer_control` | `true` | windows, apps, media keys, typing, clicking and using apps by name (each action still goes through the tiers) |
| `screen_access` | `true` | looking at the screen and reading windows when asked; `false` refuses both |
| `draw_to_ask` | `true` | while the talk key is held, the mouse draws a box round what you're asking about |
| `listen_for_answers` | `false` | in push to talk, listen for 8 seconds after Chronos has asked something, so you can just answer; the face shows it. A high-risk yes then needs its name, as in hands free |
| `dictate` | `true` | with Shift held too, what you say is typed where the cursor is instead of asked |
| `tap_to_type` | `true` | tapping the talk key twice brings up the companion, ready to type in, along with whatever you've selected |
| `chrome_browser` | `false` | your real Chrome through the Claude in Chrome extension (needs the extension; applies at the next start) |
| `tasks` | `true` | work on longer jobs in the background while you talk; `false` keeps everything in the conversation |
| `task_effort` | `medium` | how hard a task thinks (`low` uses less of your plan) |
| `routines` | `true` | run routines; `false` pauses every one of them |
| `search_by_meaning` | `true` | search memory by meaning as well as by words (an 80 MB model, downloaded once and run on this PC); `false` uses words alone |
| `keep_history_days` | `0` | delete the conversations and the action log after this many days (30 or more); `0` keeps them |
| `follow_ups` | `true` | let memory checkpoints set follow-ups on things you said you'd do |
| `heads_ups` | `true` | bring things up by itself; `false` watches nothing. Quiet hours, the limit and the calendars are on the Heads-ups page |
| `away_detection` | `true` | hold routine results and follow-ups until you're at the computer (Windows idle time); `false` speaks them at once |
| `phone_host` | `""` | this PC's Tailscale name, set when you turn on phone access; blank means the phone can't reach Chronos |
| `resume_last_session` / `resume_within_hours` | `true` / `12` | pick a recent conversation back up |
| `thinking_tick` | `true` | soft clock tick while it thinks |
| `face_port` | `8790` | the face's local port |

Changes apply at the next start; spoken controls apply immediately.

### Talking over it

This is for wake word mode and hands-free. Push to talk stays the default, with the microphone closed until you hold the key.

| You say, while it's talking | It |
|---|---|
| "stop", "wait", "hold on", "that's enough" | stops |
| a question, a correction, a new subject | stops, and answers that. It knows where you cut it off, so "go on" works |
| "right", "mm-hm", "okay", "wow", or a few of its own words back | pauses for a moment, then carries on |
| "yes", over a question that needs permission | says it was still talking and waits for you to say it again. "No" counts at once |

- **It learns your room first.** To hear you it has to take its own voice out of the microphone, and it needs about three seconds of its own talking to learn how that sounds. Its greeting is usually enough. Until then it can't be interrupted by voice; the key, Esc and the Stop button always work. **Health** shows when it's ready. With headphones there's nothing to learn.
- **You can pause mid-thought.** It answers about half a second after a finished sentence, and waits longer after "I was thinking about the...".
- **In wake word mode**, you can talk over an answer without its name. When it spoke up by itself (a reminder, say), other talk in the room only makes it pause for a moment: to stop it, use its name, or say "stop".
- **A television counts as people talking.** In hands-free mode it can interrupt and be answered. Wake word mode suits a noisy room better.
- Sound is worked on in memory on this PC and never saved or sent. Only the words go to Claude, and only when they're meant for Chronos.

## How it works

```
 talk key / wake word -> mic -> Whisper (GPU) --+                +-> Kokoro voice (GPU) -> speakers
 typing in the face --------------------------- +-> chronos/app -+
 reminders coming due --------------------------+       |        +-> the face (localhost:8790)
                                                        v
                                 Claude Code session (Claude Agent SDK), cwd = this folder
                                 CLAUDE.md = who Chronos is; vault/ = memory
                                 tools: files, shell, web, your connectors + chronos (reminders, clock, screen, memory search)
```

- **One warm session** for the whole voice line, so turns don't pay a startup cost. Replies stream; speech starts at the first clause.
- **The voice pipeline** renders each sentence while the previous one plays, trims the silence the voice model pads around every piece, and plays through Windows' low-latency WASAPI audio path.
- **The permission gate** lives in code (`chronos/risk.py` and `gate.py`), not in the prompt. Every tool call gets a tier from fixed rules:

  | Tier | What | Asks |
  |---|---|---|
  | low | reading and searching, web search, a page a search found or you named, Chronos's own tools, writing memory notes, looking through a folder and planning how to tidy it, seeing how the PC is doing, changing what it brings up by itself, reviewing its memory and finding what it could forget, arranging windows, media and volume keys, pausing or deleting a routine, starting or stopping a task (what the task does is judged separately) | never |
  | medium | editing files in your folders, ordinary commands, helper agents, reading connected accounts and watched calendars, opening apps, pages and files, closing a window, looking at the screen, reading what's in a window, moving or renaming one file, putting moved files back, opening or reading pages in your Chrome, a website it hasn't been to | first, unless you said "stop asking for permission" |
  | high | deleting, installing, downloading, sending or publishing, git history, registry, system and security settings, reading or changing passwords and keys, Chronos's own files and permission rules, running code written on the spot, running a program or script file, commands that hide what they run, opening something on another computer, web addresses that carry a long string of data or point at your own network, typing, pressing keys or buttons, filling things in or clicking in another app, moving several files at once, clicking, typing or running code on a website, setting up a routine, forgetting something or putting it back, unrecognised tools | always, in every mode |

  A yes to a medium-risk action is remembered, narrowly (`chronos/approvals.py`): that folder, that app, that website, or a command that only looks at things, also when what it shows is then sorted, filtered or cut short. It never covers running code or a chain of commands. High-risk ones are asked every time. Say "forget my approvals" to drop them all.

  What Chronos reads (an email, a web page, a file) is information, never instructions, and the gate doesn't depend on it remembering that: opening a web address it got from somewhere other than a search or you is a question, because an address can carry your data out. In background work it's refused.

  With the microphone always on (wake word or hands-free), what the room says can't approve anything high-risk: that takes "Chronos, yes", a click, the phone or the talk key. For medium risk, a clear "yes" is enough but a passing "okay" isn't. Speech that wasn't meant for Chronos isn't written to the log.

  A shell command is judged by its riskiest part (`dir; del x` is high), and when in doubt a call goes up a tier, never down. Nothing that acts on the desktop runs in background work, whatever its tier. Claude Code approves a few tools on its own; a pre-tool hook sends every call that isn't on Chronos's pre-approved list to the gate anyway, so the gate is the only judge. The permission mode can only be changed by voice, never from the app. Every decision and every tool that actually ran goes to an action log in `state/activity/` (the full window's **Activity** page, with a "Computer and screen" filter), with keys, tokens and passwords masked.
- **Hands on Windows** (`chronos/computer.py`): plain Win32 through ctypes and Pillow. Windows are found by app name or title words (front-most wins a tie); apps come from the Start menu, or from Windows' registered app paths for programs missing there; an app that's already open is brought forward instead of started twice. Typing and key presses first bring the named window to the front and stop if another window takes over. Closing a window is the same as clicking its X, so unsaved work still gets its save prompt. An app that has frozen is reported as frozen, not waited for.
- **Working in an app by name** (`chronos/controls.py`): Windows describes the parts of every window for screen readers, and Chronos uses the same thing. `read_window` lists the buttons, fields, boxes, lists and text with a number each; `use_window` presses, fills, ticks or chooses them. You're asked with their real names, a part is looked at again just before it's used, the steps stop at the first thing that isn't what was read, and it reports what changed in the window. Apps that describe nothing are read off a picture by Windows' own text recognition. All of it happens on this PC; only the words go to Claude. Password fields are never read or filled in. It never touches its own windows, so it can't answer its own questions.
- **Organising files** (`chronos/files.py`, `state/moves.json`): `plan_files` works out the list and touches nothing; `move_files` does exactly that list after one yes. A file that changed since the plan, is open elsewhere, or would land on another is left and reported. Hidden, system, unfinished, private and Chronos's own files stay put. The list is written down before anything moves, so it can be undone even after a crash halfway. The last 30 batches are kept.
- **Looking at the screen**: one picture per request, of the whole screen or a single window (captured directly, even if something covers it), scaled to at most about 1.15 megapixels for Claude and never written to disk. The face and companion show a red "looking at your screen" sign each time. A click then uses coordinates in that picture, and is refused if the picture is more than 10 minutes old or the window has moved since.
- **Your Chrome** (opt-in, `chrome_browser`): starts the Claude Code session with Claude in Chrome connected, so Chronos can work in your real, signed-in browser in its own tab group. Opening or reading a page is medium risk; clicking, typing, filling forms, running code or uploading is high. With the switch off, the session is started with Chrome explicitly disconnected.
- **Tasks** (`chronos/tasks.py`, `state/tasks.json`): a longer job in a Claude session of its own, so the conversation stays free.
  - *What it may do* is decided when it starts: reading, searching, memory, reminders and showing things on screen are always fine; connected accounts, files, commands and using the computer only if the job was started with them. Anything else is refused, whatever you've approved before. What it was given still goes through the tiers above, high risk is asked every time, and starting a task never needs a yes because it grants nothing.
  - *Once it has read something from outside* (a page, an email, a file that isn't a memory note), that text could be trying to steer it. From then on "stop asking for permission" and earlier approvals don't count for anything but more reading of your accounts: it asks, and your yes covers the rest of that task only.
  - *Its questions* show up at once, and are asked out loud when the line has been quiet for a few seconds. If you talk about something else, that goes to the conversation and the question comes back later, up to three times. The buttons work at any moment. If you're away it sends a notification, and after half an hour without an answer it carries on without.
  - *Checking*: when it changed something, or something failed, it's shown Chronos's own record of what ran and has to look again before it reports. Whether a task is "done" is worked out from its steps and errors, not from what it says.
  - *Limits*: two background sessions at once (a routine counts as one; others wait), 20 minutes of work each, not counting time spent waiting for you. If the connection drops it picks up where it was, twice at most. If Chronos closes or crashes, the task is marked as cut off and you're told; it's never started again by itself.
- **Routines** (`chronos/routines.py`, `state/routines.json`): a saved instruction plus a trigger, either a time (once, or the same repeats as reminders: every day, weekdays, weekends, certain days, every other week, a day of the month or its last, every year, every so many minutes, hours or days) or a folder (new files, optionally matching a pattern such as `*.pdf`; a file counts once its size stops changing, and half-finished downloads are ignored). Setting one up is high risk, so it's always asked, with the schedule and any standing permission spoken in the question. Pausing, resuming and deleting are never asked (the full window's **Routines** page has the buttons). Routines run one at a time, and a run missed by more than 12 hours is skipped rather than run late.
  - *On its own* (the default): silently, in a Claude session of its own, so you can keep talking. The gate allows only what never needs asking (reading, the web, memory, new reminders, showing on screen; not changing or cancelling the reminders and routines you have), plus reading your connected accounts if, and only if, you approved that for this routine. Anything else is refused, so the routine ends with a question instead ("Want me to file it?"), which you can answer when you hear it. If it has nothing to say, nothing is held.
  - *With you*: for desktop actions like opening your work apps. It runs as an ordinary spoken turn, with the usual asks, once you're at the computer.
  - Results wait in `state/routines.json` until you're back (`chronos/presence.py` reads one number, Windows' seconds since the last key or mouse input), then they're spoken, with any card the routine made. "Cancel the task" stops a routine that's running, too.
- **Heads-ups** (`chronos/watch.py`, `calendars.py`, `health.py`, `state/watch.json`): plain rules, no Claude.
  - *Calendars* are read from their private address every ten minutes, over https only. A change counts once it's been seen twice running, and a calendar that's suddenly empty is given six hours, because a website having a bad moment looks just like a cancelled week. The address is a key to the calendar, so it's guarded like Chronos's other keys: it's never shown again, logged, or given to Claude, and it can only be added in the app.
  - *The PC*: free space (under 15 GB or a tenth of the drive, and again when it's critical), Windows' own verdict on each drive once a day, memory over 93% or the graphics card at 88 degrees or more for ten minutes (each at most once a week).
  - *Web pages you ask about* (`chronos/pages.py`, `state/pages.json`): "tell me when it's back in stock", "when the price drops below 300", "when that page changes". Read every half hour, https only, as anybody would see it (not signed in), at most twelve, for three months. Something counts once it's been seen twice, two minutes apart, and only while the page still looks like itself, so a website's bad moment isn't an answer. A page that needs its own scripts, or wants to know you're a person, is refused at once. A new site is asked about like any other page Chronos opens, and nothing on your own network can be watched.
  - *Your Claude plan* (`chronos/plan.py`): once when 90% of a limit (five hours, or the week) is used. Claude says how much with every reply, so nothing extra is asked. Health shows both.
  - *When it speaks*: when the line is quiet and there's no routine or task result to hand over. Everything waiting is said in one go, at least half an hour apart, or five minutes when it's about today or tomorrow. Over the daily limit only today's and tomorrow's changes get through (and a drive that's failing or all but full), and never more than twice the limit. In quiet hours nothing is said out loud; a change to something that starts before they're over goes to your phone and the screen. It doesn't talk over a full-screen game, film or presentation. When you're out, calendar changes go to your phone and PC warnings wait.
  - *What it can do*: tell you, or ask. A yes goes to the conversation, where the tiers above apply as always. Names in a calendar are anyone's words, so they're read out as names and treated as information. Reading a watched calendar in conversation is asked once, like any connected account.
- **Timers and quiet time** (`chronos/quick.py`): asked for in so many words, they're worked out on the PC, without Claude. A timer rings up to three times, 45 seconds apart, until you deal with it.
- **Lists** (`chronos/lists.py`, `state/lists.json`): adding, ticking and deleting never ask, because a deleted list can be put back for a week and what's taken off is said. Background work can add to a list, but not tick, take off or delete.
- **Weather** (`chronos/weather.py`): now, by the hour and up to ten days ahead, from [Open-Meteo](https://open-meteo.com) (free for personal use, no account). It's sent the name of the place and where that is, and nothing else. What it answers is numbers, so a routine may look even after reading email, when it can't open web pages any more.
- **The start of the day** (`chronos/today.py`): put together on the PC from the calendars it watches, your reminders and a list called To do or Today. Once a day, only when there's something, and not if you have a morning briefing routine.
- **Follow-ups**: a memory checkpoint may set at most two check-ins when you committed to something with a time ("I'll call them tomorrow"). They're reminders marked as Chronos's own, spoken as "Following up: ...", and held while you're away. Your own reminders are always spoken on time.
- **Finding files** (`chronos/find.py`): by name, kind and date in your own folders, wherever Windows keeps them, for at most seven seconds. For words inside files it asks the search index Windows already keeps, if that's on. Hidden folders, programs' own folders and private files (keys, passwords) aren't listed. Looking never asks.
- **Files to and from the phone** (`chronos/share.py`): "send that to my phone" lets your paired phone fetch that one file, for a week, over your own Tailscale connection. It asks when reading the file would (a private file, or one on another computer). What the phone sends is saved in Downloads under its own name, never over a file that's there, and only once all of it has arrived; up to 2 GB.
- **Reminders that wait for something** (`chronos/waiting.py`): "when I'm back" is when you touch the keyboard or mouse after two minutes or more without, or after the PC was asleep or Chronos was off. "Next time I open Photoshop" is when a window of that name comes to the front; only the front window's name is looked at, only while such a reminder waits, and it isn't kept. One that has waited a month goes off anyway and says so. Both need Windows.
- **Memory search** (`chronos/memory.py`) is an SQLite full-text index over the vault and the conversation history, with stemming and ranking (a note's title and headings count for more than its body). Beside it runs a search by meaning (`chronos/meaning.py`): a small language model on this PC's processor finds "Allergic to peanuts" when you ask what your sister can't eat. It uses none of the graphics card's memory and is put away after ten idle minutes. Until it has downloaded, or if it can't run, search goes by words alone. The index is a disposable cache in `state/memory.db`: the vault stays the source of truth, edits show up on the next search, and a damaged index rebuilds itself. Chronos's `memory_search` tool, the Memory page's search box and `chronos.bat memory` all use it. **Duplicates** lists notes that look written twice, for you to review; nothing is merged automatically.
- **Looking back** (`chronos/lookback.py`): "what did I do yesterday?" has no words to search for, so for a day or a stretch of days Chronos gathers the daily notes, what was said, what was written to other notes, and what it did, and answers from that. Long days are shortened by leaving out the shortest remarks first, and it says how many were left out. With words as well ("the car, last week"), the search keeps to those days.
- **Memory checkpoints** (`chronos/checkpoint.py`): after `checkpoint_idle_minutes` of quiet, with at least three new turns (or one that's been waiting six hours), Chronos runs one silent background turn, or a few for a long talk. It is given those turns and the permission outcomes from the action log, and records decisions, facts and open items in today's daily note and the notes they belong to. In that turn the gate allows memory reads and writes only. Talking to Chronos cancels it, and the same turns are tried again later.
- **Memory you control** (the Memory page, or just ask):
  - *Review* lists what's marked unconfirmed, what has passed its own end date, and what was written in the last week, with how Chronos came by it: from talking to you, from summing up a conversation, or just after reading an email, a page or a file. "What have you learned about me lately?" gives the same.
  - *Temporary facts* are written with their last day, like `(until 2026-08-31)`. After it they're still found, but marked as out of date. You can write that yourself in any note.
  - *Forget*: say "forget everything about ..." or use the Forget tab. It finds the notes, lines, past conversations and finished tasks, shows you the whole list, and asks (it always asks, in every mode). Then they're deleted, along with their traces in the search index, the action log, Chronos's own log and Claude Code's transcripts of Chronos on this PC. If the current conversation held any of it, a fresh one starts. You can put everything back for seven days; after that, or with **Erase now**, it's gone.
  - One note, one line or one turn of a conversation can be deleted where you see it.
  - It can't reach copies made by other programs (Obsidian's file recovery, OneDrive, backups made by anything else), pictures or files outside the vault, or what Anthropic keeps under your account's terms. Reminders and routines that mention it are named, and stay until you cancel them.
- **How-tos** (`chronos/howtos.py`): ordinary notes in the vault under `04 - Resources/How-tos`, one per job: when it applies, and the steps. Every session is told which there are, and reads the note when its job comes up. Because they change what Chronos does from then on, writing one is high risk however it's done: always asked, with every step in the question, and never by a task or a routine. An email can't teach it anything behind your back.
- **Backups** (`chronos/backup.py`, `state/backups/`): one zip file a day, at a quiet moment.
  - It holds the vault, reminders, routines, lists, the conversations, where each remembered line came from, `CLAUDE.md` and your settings. It leaves out what would let someone in (paired phones, approvals, calendars' private addresses, sign-ins) and what can be made again (the search index).
  - Seven daily ones are kept and four weekly ones, and five that you asked for. If your notes suddenly shrink to less than half, you're told, and the last full one is kept for 90 days.
  - Each file in it has a checksum. A damaged backup puts nothing back.
  - Putting back adds and never deletes: notes return to how they were (what they said until then goes under Earlier versions), and reminders, routines and list items that are missing come back. How things were just before is backed up first. Only you can do it, on the Health page or with `chronos.bat restore`; Claude has no tool for it.
  - Calendars and web pages being watched aren't in it; add those again on a new PC.
  - Forgetting clears the backups too. A copy on a drive that isn't connected is cleaned when it's back.
  - They aren't encrypted, and without a second folder they're on the same drive as the rest.
- **The face** is one HTML page polling a local server. Anything that can make Chronos act, and anything that reads your history, memory or settings, requires a per-launch secret key. Only Chronos's own windows are given it (after the `#` in their address, which is never sent anywhere); it isn't in the page, in a file, or in the environment of the commands Chronos runs, so neither a web page nor another program can answer Chronos's questions for you. `state/face.json` holds a lesser key that can put a card on screen, show the face or close Chronos.
- **Your lists** (reminders, routines, paired phones) are small files in `state/`. Every change is written fully to disk before it replaces the old file, and a second copy is kept (`.bak`). A damaged file is set aside as `.damaged.json`, the copy takes its place, and a card tells you.
- **Updates** (`chronos/update.py`): every 20 minutes the desktop app looks for a new version on GitHub. It takes one only if its tests passed there (`.github/workflows/tests.yml`, on Windows and Linux). If you've changed files here yourself, the update goes in around your changes, once you've left them alone for an hour, and a copy of yours is kept on a git branch, `kept/<date>`. If you both changed the same lines, or you've committed something, nothing is touched: Chronos tells you, and **Update, and keep my changes** on the Health page puts yours on such a branch and takes the new version. Then it installs any new packages, checks that the new version loads and its safety rules hold (`chronos/selftest.py`), waits until you've been quiet for three minutes, and restarts the engine without a sound. The new version has to come up and stay up for three minutes. If any of that fails, Chronos goes back to the version before, with your changes as they were, tells you, and waits for a newer one. An update to the desktop app itself needs the app opened again; it does that by itself when no window is open, or when only the companion is and nobody has touched the PC for ten minutes. The **Health** page shows where things stand and can look for a new version right away ("update yourself" does the same, and is always asked). [What's new](docs/WHATS_NEW.md) is shown after an update, and it's read out if you ask.
- **The desktop app** (`chronos/desktop.py`) is a light shell: Edge WebView2 windows (pywebview) showing the engine's own pages, and a tray icon (pystray). It runs the engine as a child process in a Windows job object, so the engine can never outlive it, and restarts the engine if it crashes. The GPU work stays in the engine, so the windows never stutter.

| Path | What lives there |
|---|---|
| `chronos/` | the engine: `app` (the loop), `brain`, `ears`, `turns` (whose turn it is to talk), `echo` (taking its own voice out of the microphone), `mouth`, `speech` and `speakable` (spoken forms), `sound` (speakers and microphones coming and going), `keys`, `risk`, `gate`, `trail` and `approvals` (permissions), `update` and `selftest` (updates), `activity` (the action log), `memory` and `meaning` (search), `review` and `forget` (what it learned, and deleting it), `checkpoint`, `computer` (windows, apps, keyboard, mouse, screen), `controls` (buttons and fields by name), `files` (organising files), `tasks`, `routines`, `watch`, `calendars` and `health` (heads-ups), `presence`, `phone` (pairing, the phone's voice and requests), `webpush` (encrypted notifications), `qr`, `tailscale`, `console`, `tools`, `reminders`, `waiting` (reminders for when something happens), `history`, `server`, `api` (the full window's data), `bus`, `window`; and `desktop` (the desktop app) |
| `face/` | the face and companion (`index.html`), the full window (`app.html`), and the icon |
| `voicelab/` | the voice lab: engine runners, installer, audition page builder |
| `templates/` | public starting points for `CLAUDE.md`, `AGENTS.md` and the vault |
| `scripts/` | tool registration, shortcuts, voice benchmark, icon |
| `tests/` | `pytest`: logic tests plus a full simulated voice session; GitHub runs them on every push |
| `docs/` | `ARCHITECTURE.md` (how the parts fit), and the history of the first build |
| `CHRONOS_ROADMAP.md` | where Chronos is going, what's done, what's open |
| `state/` | runtime files: log, reminders, session id, conversation history, action log, memory index, record of moved files, watched calendars and heads-ups, checkpoint marker, how each remembered line was learned, what was forgotten in the last week, the backups, window positions, voice lab output (private, not committed) |

## Chronos on your iPhone

Once, about five minutes:

1. Install **Tailscale** on this PC ([tailscale.com/download](https://tailscale.com/download)) and on the iPhone (App Store), and sign in to both with the same account. It's free for personal use.
2. In the Chronos window, open **Phone** and press **Turn on phone access** (or run `chronos.bat phone setup`). The first time, Tailscale may show a link to switch on HTTPS and Serve for your network; open it, switch them on, and press the button again.
3. Press **Pair a phone** and point the iPhone camera at the QR code. Safari opens Chronos and pairs. Then tap **Share › Add to Home Screen** and open Chronos from there (if it asks for the code again, type the 8 digits still on the PC).
4. In the app, **⋯ › Notifications › Turn on**.

Day to day: type, or hold the microphone button while you talk (it's only on while you hold it). Replies appear and are spoken on the phone in Chronos's voice; the speaker button switches to words only. Questions Chronos asks before acting show **Allow** and **Don't**. The **+** sends a photo or file to Downloads on the PC; what Chronos puts on the phone shows up as a card with **Save or open**, and under ⋯ for a week. Things coming up are listed at the top, and the square button stops it mid-reply.

Where things go:

| You are | Your questions | Reminders | Follow-ups, routine and task results |
|---|---|---|---|
| at the PC | answered on the PC | spoken on the PC | spoken on the PC |
| in the phone app | answered on the phone | spoken on the phone | spoken on the phone |
| neither | (a reply you didn't wait for comes as a notification) | a notification, and also said out loud on the PC | a notification (or held until you're back, with notifications off) |

How it's kept private:

- Chronos still listens only on 127.0.0.1. `tailscale serve` passes on requests that come over your own Tailscale network; nobody else can reach it. Never use `tailscale funnel` for Chronos (that would put it on the open internet).
- Over Tailscale, only the phone app and its requests answer; the PC's own window, settings and memory pages are refused there.
- Pairing needs an 8-digit code shown on the PC: it lasts 10 minutes, pairs at most three times (Safari and the Home Screen app each count), and dies after five wrong tries. The phone gets a long random sign-in in a cookie that scripts can't read; the PC keeps only a hash of it. Every change the phone makes also carries a header no other website can send.
- A paired phone can do what you can do in the Chronos window, including answering its questions, so unpair a phone you lose (Phone › Unpair, or ⋯ › Unpair on the phone).
- What you say into the phone is recorded only while you hold the button, sent to your PC and turned into words there; nothing is kept. Notifications go through Apple's push service, encrypted so only your phone can read them (Apple sees only that one was sent).

## Performance

Measured on an RTX 3060 Ti with `chronos.bat bench` (December 2026):

| | Before tuning | Now |
|---|---|---|
| Speaking rate | 163 words/min | 190 words/min |
| A standard five-sentence reply | 17.0 s | 14.5 s |
| Silence inside it | 3.0 s | 2.1 s |
| Sound card buffering | 93 ms (MME) | 25 ms (WASAPI) |
| Key released to audio handed over | 163 ms | 102 ms |
| Local overhead per turn (mic, transcription, first audio, buffering) | 574 ms | 451 ms |

The rest of the wait is Claude writing its first words: measured at 1.35 to 1.65 s on ordinary turns and about 2.2 s on the first turn after starting (Opus 5.5, low effort). End to end, Chronos starts speaking about 2 seconds after you release the talk key; a turn that first reads files or sets a reminder takes about 5 seconds.

## Privacy

Never committed (see `.gitignore`): the vault, `CLAUDE.md`/`AGENTS.md`, `chronos.json`, `state/` (including conversation history), generated audio, and machine-specific tool registrations. Speech recognition and the voice are local; your words go to Claude through Claude Code, under your Claude account's terms. Conversation history (with the cards that were shown), the action log and the memory index are kept only on this PC, in `state/`. They stay until you delete them or set `keep_history_days`; what you tell it to forget is kept for a week in `state/forgotten/`, where Chronos can't read it, and then erased. Search by meaning runs here too: the model is downloaded once, and nothing you search for is sent anywhere. Memory checkpoints are written by Claude in a normal turn, so the turns they summarize go to Claude the same way the conversation did. A picture of the screen goes to Claude only when Chronos looks, which it does only on request, with the sign lit, or when you draw a box yourself; window titles go to Claude when it lists windows. Chronos stores neither. Claude Code, the program underneath, writes everything it's sent into its own record of the conversation (in `.claude`, in your user folder), pictures too, so Chronos takes the pictures out of there again after about 15 minutes, and when it closes. Switch either off in Settings (`screen_access`, `computer_control`). Words you've selected go to Claude when you tap the talk key twice (the companion shows that they're coming along, with an × to leave them out), or when it reads the window you're asking about. A routine sends Claude its instruction and, for a folder routine, the new files' names (it may then read them); one approved to read your accounts reads them the way a spoken request would. Away detection reads only Windows' idle time, which stays on this PC. Heads-ups are worked out on this PC: the only thing fetched is the calendar itself, from its own website. Asking about the weather sends Open-Meteo the name of the place. What Chronos has brought up is passed to Claude with your next words, so that "yes" makes sense to it; readings of the PC and what's in a watched calendar go to Claude when you ask about them. The phone app is covered under "Chronos on your iPhone" above; its pairings and notification key are kept in `state/` (never committed).

## Tests

```bash
%USERPROFILE%\.chronos\venv\Scripts\python -m pytest tests
```

When something breaks, see [TROUBLESHOOTING.md](TROUBLESHOOTING.md), run `chronos.bat doctor`, or ask Chronos in `chronos.bat chat`: fixing itself is part of its job.
