# Chronos transformation: plan and status

> The first build, kept as history. For what's next see
> [CHRONOS_ROADMAP.md](../CHRONOS_ROADMAP.md); for how it works now see
> [ARCHITECTURE.md](ARCHITECTURE.md).

The working plan for turning Chronos from a voice assistant into a personal AI
environment. Kept short and current: each phase is ticked off as it lands, with
what was verified. Started 2026-12-20 from commit `9cc34bb` (tag
`pre-transformation`).

## Phase 1: audit (done 2026-12-20)

Baseline: 43 tests pass; doctor passes (Claude signed in); ~3,400 lines
(`chronos/` engine, `face/index.html`, `scripts/`). GPU idle use 1.2 of 8 GB.

What works and stays:
- Brain: one warm Claude Code session (Claude Agent SDK), streaming sentences,
  interrupt and re-align, spoken permission gate in code (`gate.py`).
- Voice I/O: faster-whisper on GPU (0.15-0.21 s per utterance), Kokoro on GPU
  (~80 ms to first audio), WASAPI out (25 ms), push-to-talk / wake / open mic.
- Face: canvas astrolabe, local server with per-launch token, captions, cards.
- Memory: markdown vault + CLAUDE.md identity; reminders (JSON + MCP tools).

Limits found:
- Voice quality: one engine (Kokoro, bm_george); flat prosody; no text
  normalization for times/dates/units; long answers are read out in full.
- App: a browser window opened by a Python script; no tray, no autostart, no
  companion mode, no history/memory/settings UI; a crash leaves nothing running.
- Intelligence: memory retrieval is whatever Glob/Grep the model chooses; no
  index, no conversation summaries; permission gate is ask/auto only (no tiers).
- Computer: no screen understanding, no Windows/UI automation beyond shell.
- Cost: Claude turns use the Pro plan (5-hour and weekly limits); everything
  else is local and free.

## Phase 2: architecture

Keep the Claude Agent SDK brain and the engine; grow around it in modules.

```
 chronos-app (desktop shell: tray, companion, full app; restarts the engine)
      |  HTTP on localhost (token)
 chronos engine (voice, brain, tools, reminders, automations)
      |                         \
 Claude Code (Agent SDK)        local models: Whisper, TTS (pluggable), later OCR
      |
 MCP tools: chronos (time, reminders, screen cards) + memory + windows + workflows
```

Decisions:
- **Voice**: pluggable TTS engines behind one interface; choose by benchmark
  plus your ears (voice lab with audition page). Local and free only.
- **Desktop app**: pywebview (Edge WebView2, already on Windows 11) + pystray.
  Reuses the existing HTML/canvas face as one design system; light (no Qt
  WebEngine). The engine stays a separate process so the GPU work never
  blocks the UI and the shell can restart it after a crash.
- **Packaging**: a real install (venv + Start menu/Desktop shortcuts +
  optional autostart + uninstall), not a frozen exe: PyTorch with CUDA does not
  freeze reliably and would be several GB per update.
- **Memory**: keep the vault as the source of truth; add a rebuildable SQLite
  index (full-text, later embeddings) exposed as a `memory_search` tool;
  conversation summaries written to the vault.
- **Permissions**: risk tiers (read: auto; low: auto + logged; medium:
  configurable; high: always ask) with an activity log.
- **Computer**: Windows tools (apps, windows, files, screenshot-on-request with
  a visible indicator, UI automation) as MCP tools under the same gate.

## Phases

- [~] 3. Voice: lab + benchmarks + audition page; text normalizer; spoken
      summary with on-screen detail; integrate the chosen engine.
      (All done but the last step, which waits on the user's pick.)
- [~] 4. Desktop app: companion window, full app (chat history, reminders,
      memory browser, settings, voice picker, health, activity), tray,
      autostart, engine supervision, installer.
      (Done but: uninstall script, update command, tray icon showing state.)
- [x] 5. Intelligence: memory index + search tool, conversation summaries,
      risk-tiered permissions, activity log. (Semantic, meaning-based search
      not built: keyword search with stemming covers the vault's size today.)
- [x] 6. Computer: Windows app/window/file tools, on-request screen
      understanding, browser workflows. (No UI Automation element tree:
      clicks go by coordinates in a screen picture.)
- [x] 7. Automation and proactive help: workflows (time and file triggers),
      morning briefing, follow-ups, and a muse (one idea at a time).
- [x] 8. Chronos on the iPhone: a home-screen web app served by the engine,
      reached from anywhere over Tailscale (free; private network, nothing
      open to the internet), with voice in and out, asks and reminders. The
      PC stays on running Chronos.

## Status log

- 2026-12-20: Phase 1 done; plan written; tag `pre-transformation`.
- 2026-12-20: Phase 3 (voice), all but the engine switch.
  - `chronos/speakable.py`: times, dates, money, units, abbreviations to
    spoken form before any engine sees them (22 tests).
  - `config.VOICE_DISCIPLINE`: answers shaped by kind (headline aloud,
    detail on screen; varied openers; no needless narration).
  - Voice lab (`voicelab/`, `chronos.bat voicelab`): Kokoro, Piper, Kyutai
    Pocket TTS, Chatterbox Turbo, each in its own venv under
    `%USERPROFILE%\.chronos\voicelab`; measured sentence by sentence and
    scored for intelligibility with Whisper. Results in README ("Choosing a
    voice"). Pocket's voice-copying weights are gated (Hugging Face sign-in
    and terms), so only its built-in voices were tested.
  - Waiting on: the user's pick by ear. Kokoro voices switch live from the
    app. Another engine needs a worker process (its own venv) behind the
    `synth(text) -> audio chunks` interface in `chronos/mouth.py`.
- 2026-12-20: Phase 4 (desktop app), commits e68f761 and a9883d2.
  - `chronos/desktop.py` (`chronos desktop`, `Chronos.pyw`, the default for
    `chronos.bat` and both shortcuts); `face/app.html`; `chronos/api.py`;
    `chronos/history.py`; companion view in `face/index.html`; charcoal and
    cyan restyle.
  - Tested by hand: launch (engine serving in 9.5 s), crash restart (5.9 s,
    same token), kill-on-close (force-killing the app leaves nothing),
    clean quit, a typed turn end to end through the app, every API route,
    token required for reads.
  - Not verified: the real pywebview window's drag, always-on-top and tray
    menu clicks (no one clicked them yet); launch at login (the registry
    write from this session goes to the Claude app's private copy, so only
    the app itself, started by the user, can test it).
- 2026-12-20: Phase 5 (intelligence).
  - `chronos/risk.py`: every tool call gets a tier (low, medium, high) from
    fixed rules. High always asks, including after "stop asking for
    permission", which now only covers medium. This replaces the old
    all-or-nothing auto mode. Background work can't go past low.
    `gate.ask_line` says why a high-risk ask is high-risk.
  - `chronos/activity.py`: the action log (`state/activity/`): every gate
    decision, plus every tool that ran (SDK PostToolUse hooks), with secrets
    masked. Shown on the app's Activity page.
  - `chronos/memory.py`: SQLite FTS5 index over the vault and conversation
    history (`state/memory.db`, disposable, self-repairing).
    `memory_search` tool; Memory page search; `chronos.bat memory`;
    duplicate report (review only).
  - `chronos/checkpoint.py`: silent background turn after
    `checkpoint_idle_minutes` of quiet; writes a summary into the vault,
    including permission outcomes from the action log. Memory honesty rule
    (search first; mark inferences "(unconfirmed)") added to the voice
    session's prompt.
  - Tests: 135 pass (58 new). Live with the real model: memory question
    answered via `memory_search` (search 64 ms); medium asked and denied;
    medium allowed in stop-asking mode; high asked in both modes, denied
    then approved; two automatic checkpoints. The first misreported an
    automatic allow as "approved"; the fix feeds it permission outcomes, and
    the second was accurate.
  - Not verified: a checkpoint cut short by speech on the real mic (covered
    by a simulated test); search quality on a much larger vault.
- 2026-12-20: Phase 6 (computer).
  - `chronos/computer.py` (Win32 via ctypes + Pillow, no new packages):
    list, focus, snap, minimize, maximize, restore and close windows; open
    apps (Start menu, then registered app paths; an open app is brought
    forward); open links, files, folders, Settings pages; media and volume
    keys; type text and press keys into a named window (stops if another
    window takes over); look at the screen or one window (PrintWindow, so
    covered windows still capture); click by coordinates in the last picture.
  - Tools in `chronos/tools.py`; tiers in `risk.py` (arranging windows and
    media keys low; opening, closing and looking medium; typing, keys,
    clicks and program files high); nothing on the desktop in background
    work. Spoken asks name the action ("type 'hello' into Notepad").
  - Transparency and control: a red "looking at your screen" sign on the face
    and companion for every picture; pictures not kept (corrected in phase 9:
    Claude Code did keep them in its own record; Chronos now takes them out); Settings switches
    `computer_control` and `screen_access` (refused at the gate, not asked);
    Activity filter "Computer and screen".
  - Browser: opt-in `chrome_browser` starts the session with Claude in Chrome
    (`--chrome`; `--no-chrome` when off). Browser tools tiered: page open and
    read medium, click/type/form/code/upload high.
  - Gate hardening: a PreToolUse hook sends every tool call not on the
    pre-approved list to the gate. Found live: Claude Code approved the
    extension's tab-close on its own, skipping the gate.
  - Tests: 206 pass (71 new). Live on the real desktop against a throwaway
    test window: focus, typing (exact, including Unicode), Ctrl+S, window
    picture, click on the button, snap, minimize, restore, close. Live with
    the real model: typed by request (high ask), looked and clicked (medium
    then high ask; the face showed the sign), denied key press not sent,
    snap without asking then close with one, opened and closed Calculator, and
    a Chrome task (open example.com, read it, close the tab).
  - Not verified: media and volume keys live (they'd have changed the person's
    music), elevated windows, multiple monitors, a scaled (125%+) display.
- 2026-12-20: Phase 7 (automation and proactive help).
  - `chronos/routines.py`: routines with a time trigger (once or repeating,
    reminder repeats) or a folder trigger (new files, pattern, settled
    size). Templates: morning briefing (weather, calendar, email,
    reminders, what's open, one spark) and muse. Store shared by the engine
    and the MCP tool server (same locking as reminders, now `LockedJson`).
  - Tools: `create_routine` (high: always asked; the spoken question names
    the schedule, how it runs and any standing permission), `list_routines`,
    `pause_routine`, `cancel_routine`, `run_routine` (low).
  - Running: unattended by default, a silent turn where only low-risk tools
    work, plus reading connected accounts when the routine was approved with
    `read_accounts` (the only grant there is; `routines.granted`). Anything
    else is refused with a message to ask the person instead. "With you"
    routines run as spoken turns once the person is at the computer.
    Missed by more than 12 hours: skipped. Interrupted by speech: rerun.
    Failed: one retry after 15 minutes.
  - `chronos/presence.py`: Windows idle time (GetLastInputInfo) decides
    "at the computer"; results and follow-ups wait until then. Switchable
    (`away_detection`).
  - Follow-ups: reminders of kind `follow_up`, set by memory checkpoints
    (at most two, only for commitments with a time; `follow_ups` setting),
    spoken "Following up: ...", held while away.
  - App: Routines page (run now, pause, resume, delete; results waiting),
    "coming up" shows the next routine runs, Activity filter "Routines",
    three new Settings switches.
  - Tests: 239 pass (33 new). Live with the real model: a briefing routine
    set up by request (high ask naming the account permission), run on its
    own two minutes later: weather search, calendar and Gmail reads allowed
    by the routine's grant (logged "by routine"), card on screen, held and
    spoken 3 s later; a folder routine fired on a new .txt (a .log was
    ignored) and ended with a question, and "yes" in the next turn set the
    reminder; a muse routine searched memory, wrote its idea to the daily
    note and was spoken; a follow-up fired as "Following up: did you
    actually stretch?".
  - Found live and fixed: the muse put its line mid-note (now: always the
    end); the briefing's weather search came back empty (now: open a
    forecast page if search results don't have it); a log field stored as
    text would have broken the Activity view's routine rows.
  - Not verified: the held-until-you're-back path on the real machine (you
    were at the computer during every live run; covered by tests); a
    routine running "with you" live; a real morning at 7 AM.
- 2026-12-20: Phase 8 (Chronos on the iPhone).
  - `face/phone/`: a home-screen web app (manifest, icons, service worker
    for an offline page and notifications). Type or hold to talk, replies
    spoken in Chronos's own voice, Allow/Don't for asks, cards, coming up,
    stop, sound toggle, notifications, unpair.
  - `chronos/phone.py`: paired devices (8-digit code, 10 min, 3 uses, 5
    wrong tries; token kept as a hash, HttpOnly SameSite=Strict cookie,
    custom header on every change), `PhoneVoice` (Kokoro sentences encoded
    to MP3, fetched by the phone), `VoiceRouter` (the mouth: PC or phone),
    `PhoneApi` (/phone/...: hello, pair, state long poll, history, audio,
    ask, permit, interrupt, listen, push, test, hidden, unpair).
  - `chronos/webpush.py`: Web Push with no service or account: VAPID key in
    state/, RFC 8291 encryption, only known push services contacted.
  - `chronos/qr.py`: a dependency-free QR encoder for the pairing link.
  - `chronos/tailscale.py`: status, `tailscale serve` (never funnel), and
    the one-time enable link. `chronos.bat phone [setup|pair]`.
  - Server: over Tailscale (Host = phone_host exactly) only /m/ and /phone/
    answer. Bus: a change counter for the phone's long poll.
  - Delivery: answered where asked; reminders, follow-ups and routine
    results go to the PC if you're there, the phone if its app is open,
    otherwise a notification. A phone turn whose reply lands after the phone
    was put away, and an ask it's waiting on, also notify.
  - App: Phone page (Tailscale status, turn access on/off, pair with QR,
    paired phones with test and unpair), "on the phone" tags, Activity
    filter "Phone".
  - Tests: 268 pass (29 new), including an independent QR reader, the
    phone's side of the push encryption, and every request over HTTP with
    the Tailscale host. Live with the real model in a phone-sized browser:
    pairing from the link, a reply streamed and its voice clips fetched and
    played, an ask answered with Allow on the phone (logged "click on the
    phone"), a spoken AAC/MP4 recording transcribed exactly by Whisper on
    the PC (2.2 s round trip) and answered, a test notification and a
    reply notification received by a stand-in push service and decrypted.
  - Not verified: anything on a real iPhone (Tailscale isn't installed
    yet): Apple's push service accepting the notifications, the Home Screen
    app, the microphone in iOS Safari, the service worker (the in-app test
    browser doesn't allow service workers at all, checked with a bare test
    page), and the QR code scanned by a camera (it reads back exactly with
    an independent decoder in the tests).
- Next: install Tailscale on the PC and iPhone, pair, and check the four
  unverified items on the phone itself.
