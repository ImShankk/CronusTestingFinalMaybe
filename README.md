# Chronos

A personal AI for Windows that remembers, talks, and keeps time. Hold a key (or just say "Hey Chronos"), speak, and it answers out loud a moment later while a face on your screen shows it listening, thinking and speaking. Underneath it is Claude Code, so it does real work on your PC, and its memory is a folder of markdown notes it reads and writes itself.

Speech recognition and the voice run locally on your graphics card; only the thinking goes to Claude.

> Chronos succeeds **Cronus**, an earlier assistant in this repository's history (tag `cronus-final`). Its architecture is modeled on Jared Rhodenizer's [fullstack-agent](https://github.com/jaredrhod/fullstack-agent) (memory vault + voice + face); the code here is written from scratch.

## What it does

- **Talks.** Push-to-talk (Right Ctrl), wake word ("Hey Chronos, ..."), or hands-free. Replies stream sentence by sentence and can be interrupted at any moment.
- **Works.** Reads, writes and searches files, runs commands, browses the web, and uses whatever accounts your Claude Code has connected (Gmail, Calendar, Docs and so on).
- **Asks first, by risk.** Fixed rules in code sort every action into three tiers. Reading and memory notes never ask. Ordinary changes are asked out loud ("Quick check: I want to... Okay?") unless you've told it to stop asking. Deleting, installing, sending, system settings and the like are always asked, and the question says why ("this one deletes files"). Only a plain yes or a click approves, and every decision is logged.
- **Remembers.** An Obsidian-compatible vault of notes: who you are, what's open, a daily log. It searches the vault and every past conversation before answering questions about the past, says so when something isn't there instead of guessing, and after a quiet spell writes a short checkpoint of the conversation into the vault on its own.
- **Works your PC.** Opens apps, files, folders, pages and Settings pages; brings windows forward, snaps, minimizes and closes them; plays, pauses and skips music and sets the volume; types, presses shortcuts and clicks in other apps. It looks at your screen (or one window) only when you ask, and a red "looking at your screen" sign lights each time. With the Chrome switch on, it can also work in your real Chrome through the Claude in Chrome extension.
- **Keeps time.** Spoken reminders, including repeating ones ("every weekday at 9"), and instant answers to "what time is it".
- **Works on its own.** Routines run on a schedule or when a new file lands in a folder: a morning briefing (weather, calendar, email, reminders, what's open, one idea), a muse that brings you one idea, question or connection about what you're working on, or anything you describe ("every Friday at 5, sum up my week"). Setting one up is always asked. What a routine finds waits until you're at the computer, then it's spoken. Chronos also follows up on things you said you'd do ("Did you call the landlord?").
- **Shows things.** The face displays captions, upcoming reminders, cards with links or code it would rather not read aloud, and Allow/Deny buttons. Long answers get a short spoken headline with the detail on screen.
- **Lives on the desktop.** A tray icon, a small floating companion (the astrolabe, the last line, a text box), and a full window with your conversation history, reminders, memory browser and editor, voice picker, settings, activity log and health.
- **Says things properly.** Times, dates, money, units and abbreviations are turned into spoken form before the voice sees them ("17:45" is "five forty-five p.m.").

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
| `chronos.bat doctor` | Check every part, including a live Claude request (`doctor --offline` skips that) |
| `chronos.bat voices` | Hear each voice to pick one |
| `chronos.bat face` | The face alone, acting out a demo |
| `chronos.bat bench` | Measure the voice pipeline (`bench <label> --brain` adds Claude timing) |
| `chronos.bat voicelab` | Render every candidate voice engine and open the audition page (see below) |
| `chronos.bat memory search <words>` | Search memory from a terminal (also `memory stats`, `memory reindex`, `memory dupes`) |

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

Anything goes to Chronos: "what's on my calendar tomorrow", "remind me at 5:30 to call Mom", "remind me every weekday at 9 to check applications", "find the cheapest flight to Vancouver next Friday", "put that link on screen", "open Spotify and play", "put Chrome on the left and VS Code on the right", "volume to 30", "what's this error on my screen?", "type my address into that form", "give me a morning briefing every weekday at 7", "be my muse every afternoon", "when a PDF lands in Downloads, tell me what it is", "run my briefing now", "pause my routines".

These exact phrases control the session itself and never reach the model:

| Say | Effect |
|---|---|
| "what time is it" / "what's the date" | answered instantly, locally |
| "stop" | stop talking and cancel the current task |
| "think harder" / "quick mode" | effort high / low |
| "wake word mode" | listen for "Hey Chronos"; follow-ups within 20 s need no name (saved) |
| "push to talk" / "hands free" | hold the key / act on everything heard (saved; hands-free wants headphones) |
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
| `mic_device` | `""` | part of a mic's name to pin it; empty uses the Windows default |
| `voice` | `bm_george` | Kokoro voice; first letter is the accent (`b` British, `a` American) |
| `speed` | `1.15` | speaking rate inside the voice model (1.0 ≈ 165 words/min, 1.15 ≈ 185) |
| `stt_model` | `small.en` | `base.en` faster, `medium.en` more accurate |
| `stt_device` / `tts_device` | `auto` | GPU when available, else CPU |
| `permission_mode` | `ask` | `auto`: medium-risk changes go ahead without asking; high-risk ones are always asked |
| `checkpoint_idle_minutes` | `10` | quiet minutes before a memory checkpoint; `0` turns them off |
| `computer_control` | `true` | windows, apps, media keys, typing and clicking (each action still goes through the tiers) |
| `screen_access` | `true` | looking at the screen when asked; `false` refuses every look |
| `chrome_browser` | `false` | your real Chrome through the Claude in Chrome extension (needs the extension; applies at the next start) |
| `routines` | `true` | run routines; `false` pauses every one of them |
| `follow_ups` | `true` | let memory checkpoints set follow-ups on things you said you'd do |
| `away_detection` | `true` | hold routine results and follow-ups until you're at the computer (Windows idle time); `false` speaks them at once |
| `resume_last_session` / `resume_within_hours` | `true` / `12` | pick a recent conversation back up |
| `thinking_tick` | `true` | soft clock tick while it thinks |
| `face_port` | `8790` | the face's local port |

Changes apply at the next start; spoken controls apply immediately.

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
  | low | reading, searching, the web, Chronos's own tools, writing memory notes, arranging windows, media and volume keys, pausing or deleting a routine | never |
  | medium | editing files in your folders, ordinary commands, helper agents, reading connected accounts, opening apps, pages and files, closing a window, looking at the screen, opening or reading pages in your Chrome | first, unless you said "stop asking for permission" |
  | high | deleting, installing, downloading, sending or publishing, git history, registry, system and security settings, credentials, Chronos's own code and permission rules, running a program file, typing, pressing keys or clicking in another app, clicking, typing or running code on a website, setting up a routine, unrecognised tools | always, in every mode |

  A shell command is judged by its riskiest part (`dir; del x` is high), and when in doubt a call goes up a tier, never down. Nothing that acts on the desktop runs in background work, whatever its tier. Claude Code approves a few tools on its own; a pre-tool hook sends every call that isn't on Chronos's pre-approved list to the gate anyway, so the gate is the only judge. The permission mode can only be changed by voice, never from the app. Every decision and every tool that actually ran goes to an action log in `state/activity/` (the full window's **Activity** page, with a "Computer and screen" filter), with keys, tokens and passwords masked.
- **Hands on Windows** (`chronos/computer.py`): plain Win32 through ctypes and Pillow, nothing extra installed. Windows are found by app name or title words (front-most wins a tie); apps come from the Start menu, or from Windows' registered app paths for programs missing there; an app that's already open is brought forward instead of started twice. Typing and key presses first bring the named window to the front and stop if another window takes over. Closing a window is the same as clicking its X, so unsaved work still gets its save prompt.
- **Looking at the screen**: one picture per request, of the whole screen or a single window (captured directly, even if something covers it), scaled to at most about 1.15 megapixels for Claude and never written to disk. The face and companion show a red "looking at your screen" sign each time. A click then uses coordinates in that picture, and is refused if the picture is more than 10 minutes old or the window has moved since.
- **Your Chrome** (opt-in, `chrome_browser`): starts the Claude Code session with Claude in Chrome connected, so Chronos can work in your real, signed-in browser in its own tab group. Opening or reading a page is medium risk; clicking, typing, filling forms, running code or uploading is high. With the switch off, the session is started with Chrome explicitly disconnected.
- **Routines** (`chronos/routines.py`, `state/routines.json`): a saved instruction plus a trigger, either a time (once, or the same repeats as reminders) or a folder (new files, optionally matching a pattern such as `*.pdf`; a file counts once its size stops changing, and half-finished downloads are ignored). Setting one up is high risk, so it's always asked, with the schedule and any standing permission spoken in the question. Pausing, resuming and deleting are never asked (the full window's **Routines** page has the buttons). A routine runs when Chronos is free, one at a time, and a run missed by more than 12 hours is skipped rather than run late.
  - *On its own* (the default): a silent turn. The gate allows only what never needs asking (reading, the web, memory, reminders, showing on screen), plus reading your connected accounts if, and only if, you approved that for this routine. Anything else is refused, so the routine ends with a question instead ("Want me to file it?"), which you can answer when you hear it. If it has nothing to say, nothing is held.
  - *With you*: for desktop actions like opening your work apps. It runs as an ordinary spoken turn, with the usual asks, once you're at the computer.
  - Results wait in `state/routines.json` until you're back (`chronos/presence.py` reads one number, Windows' seconds since the last key or mouse input), then they're spoken, with any card the routine made. If you start talking while a routine works, it stops and runs again later.
- **Follow-ups**: a memory checkpoint may set at most two check-ins when you committed to something with a time ("I'll call them tomorrow"). They're reminders marked as Chronos's own, spoken as "Following up: ...", and held while you're away. Your own reminders are always spoken on time.
- **Memory search** (`chronos/memory.py`) is an SQLite full-text index over the vault and the conversation history, with stemming and ranking (a note's title and headings count for more than its body). It is keyword search, not meaning-based search. The index is a disposable cache in `state/memory.db`: the vault stays the source of truth, edits show up on the next search, and a damaged index rebuilds itself. Chronos's `memory_search` tool, the Memory page's search box and `chronos.bat memory` all use it. **Duplicates** lists notes that look written twice, for you to review; nothing is merged automatically.
- **Memory checkpoints** (`chronos/checkpoint.py`): after `checkpoint_idle_minutes` of quiet, with at least three new turns (or one that's been waiting six hours), Chronos runs one silent background turn. It is given those turns and the permission outcomes from the action log, and records decisions, facts and open items in today's daily note and the notes they belong to. In that turn the gate allows memory reads and writes only. Talking to Chronos cancels it, and the same turns are tried again later.
- **The face** is one HTML page polling a local server. Anything that can make Chronos act, and anything that reads your history, memory or settings, requires a per-launch secret token, so other web pages can't reach it.
- **The desktop app** (`chronos/desktop.py`) is a light shell: Edge WebView2 windows (pywebview) showing the engine's own pages, and a tray icon (pystray). It runs the engine as a child process in a Windows job object, so the engine can never outlive it, and restarts the engine if it crashes. The GPU work stays in the engine, so the windows never stutter.

| Path | What lives there |
|---|---|
| `chronos/` | the engine: `app` (the loop), `brain`, `ears`, `mouth`, `speakable` (spoken forms), `keys`, `risk` and `gate` (permissions), `activity` (the action log), `memory` (search), `checkpoint`, `computer` (windows, apps, keyboard, mouse, screen), `routines`, `presence`, `console`, `tools`, `reminders`, `history`, `server`, `api` (the full window's data), `bus`, `window`; and `desktop` (the desktop app) |
| `face/` | the face and companion (`index.html`), the full window (`app.html`), and the icon |
| `voicelab/` | the voice lab: engine runners, installer, audition page builder |
| `templates/` | public starting points for `CLAUDE.md`, `AGENTS.md` and the vault |
| `scripts/` | tool registration, shortcuts, voice benchmark, icon |
| `tests/` | `pytest`: logic tests plus a full simulated voice session |
| `state/` | runtime files: log, reminders, session id, conversation history, action log, memory index, checkpoint marker, window positions, voice lab output (private, not committed) |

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

Never committed (see `.gitignore`): the vault, `CLAUDE.md`/`AGENTS.md`, `chronos.json`, `state/` (including conversation history), generated audio, and machine-specific tool registrations. Speech recognition and the voice are local; your words go to Claude through Claude Code, under your Claude account's terms. Conversation history, the action log and the memory index are kept only on this PC, in `state/`. Memory checkpoints are written by Claude in a normal turn, so the turns they summarize go to Claude the same way the conversation did. A picture of the screen goes to Claude only when Chronos looks, which it does only on request, with the sign lit; window titles go to Claude when it lists windows. Neither is stored. Switch either off in Settings (`screen_access`, `computer_control`). A routine sends Claude its instruction and, for a folder routine, the new files' names (it may then read them); one approved to read your accounts reads them the way a spoken request would. Away detection reads only Windows' idle time, which stays on this PC.

## Tests

```bash
%USERPROFILE%\.chronos\venv\Scripts\python -m pytest tests
```

When something breaks, see [TROUBLESHOOTING.md](TROUBLESHOOTING.md), run `chronos.bat doctor`, or ask Chronos in `chronos.bat chat`: fixing itself is part of its job.
