# Troubleshooting

Written for Chronos to read when something breaks (and for you, if you're curious). Start with `chronos.bat doctor`; it checks every part and names the one that's failing. The detailed log is `state/chronos.log`; when started without a console, startup output also goes to `state/chronos.out`. `chronos.bat report` puts the parts of all that that don't hold anyone's words into one text file, for sending to somebody who can help.

## "I can't reach my brain" / "sign-in has expired"

The voice line runs Claude Code through the Agent SDK, which uses the Claude Code CLI's sign-in (separate from the Claude desktop app's). That sign-in can expire every few weeks, and `claude auth status` still says `"loggedIn": true` when it has: the doctor's live check is the reliable test.

Quick fix: run `claude auth login` in a terminal, finish in the browser, then ask Chronos again. It picks up the new sign-in by itself; there's no need to restart it.

Lasting fix: create a long-lived token for always-on use and give it to Chronos through your user environment (never put it in a file in this folder):

1. In a terminal: `claude setup-token`, sign in, copy the token it prints.
2. Windows Settings > System > About > Advanced system settings > Environment Variables > under *User variables*, New: name `CLAUDE_CODE_OAUTH_TOKEN`, value the token.
3. Start Chronos from a fresh window (programs only see new variables when they start).

The token is long enough that terminals wrap it, and copying it often picks up a line break. Chronos removes stray whitespace from its own copy at startup, but other programs using Claude Code won't; to clean the saved value, run this in PowerShell (it never shows the token):

```powershell
[Environment]::SetEnvironmentVariable("CLAUDE_CODE_OAUTH_TOKEN", ([Environment]::GetEnvironmentVariable("CLAUDE_CODE_OAUTH_TOKEN","User") -replace '\s',''), "User")
```

While that variable is set, Claude Code uses it instead of your normal sign-in: if the doctor says the token was rejected, run `claude setup-token` again and re-save it, or delete the variable to fall back to `claude auth login`.

## Chronos doesn't appear when I start it

It's starting: the companion appears in the bottom-right corner within a few seconds and the greeting comes after about 15 seconds of loading. If it started at login, it's in the tray only: click the Chronos icon by the clock (it may be under the ^ overflow arrow). If it's already running, starting it again brings its windows back.

If nothing appears at all, a dialog explains why; the details are in `state/chronos.log` (lines starting `[desktop]` are the app, the rest the engine) and `state/chronos.out`. `chronos.bat console` starts the engine with a console so you can watch, and `chronos.bat browser` starts it without the desktop app, which tells you whether the problem is the app or the engine.

## The desktop app opens a blank or white window

The window is Microsoft Edge WebView2. It's part of Windows 11; on Windows 10 install the "Evergreen" WebView2 runtime from Microsoft. A white window that stays white means the engine isn't serving yet or crashed: wait 15 seconds, then check `state/chronos.log`.

## "The engine keeps stopping"

The app restarts a crashed engine up to three times in two minutes, then stops trying and says so. The cause is in `state/chronos.log` just before each `[desktop] engine exited with code ...` line. Run `chronos.bat doctor`, fix what it reports, then **Restart engine** in the tray menu.

## Launch at login doesn't work

The tick in the tray menu writes `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\Chronos`, pointing at `Chronos.pyw` in this folder. If you moved the folder, untick and tick it again. Task Manager > Startup apps must show Chronos as Enabled.

## Usage limit

"I've hit the plan's usage limit": the Claude plan's window is spent. It says when it resets, if Claude gave a time. Health shows how much is used, and Chronos mentions it once at 90%. `quick mode` (effort low) uses less.

## "I can't reach Claude" / the internet went away

Chronos says so after about five seconds instead of leaving you waiting, and keeps trying for a while. When the connection is back, ask again. If it wasn't connected at launch, it tries by itself every five minutes, and whenever you ask it something. The clock, reminders, heads-ups and "stop" don't need Claude and carry on.

## It doesn't hear me

1. `chronos.bat doctor`: the microphone line names the input in use.
2. Wrong mic (a headset grabbed the default)? Pin one by name in `chronos.json`: `"mic_device": "USB Audio"` (part of the name is enough). List inputs with `%USERPROFILE%\.chronos\venv\Scripts\python -m sounddevice`.
3. Windows privacy: Settings > Privacy & security > Microphone > allow desktop apps.
4. The talk key does nothing? Some keyboards send Right Ctrl oddly; switch **Talk key** in Settings to `f9` or `scroll_lock`. If the name in `chronos.json` isn't a key, Chronos uses Right Ctrl and a card says so.
5. It hears nothing in short presses: hold the key for the whole sentence; presses under 0.3s are ignored on purpose.

## It mishears me

Raise `stt_model` to `medium.en` (more accurate; on the GPU it stays fast). Speak after the key is fully down. Every utterance is logged with its length and level (`[ears] 2.1s heard in 0.15s (level 0.031)`); "near-silence" lines mean the mic is too quiet or the wrong one: pin `mic_device`, or raise the mic level in Windows Sound settings. A clear attempt that produces no words gets "Sorry, I didn't catch that."

If it's one name or word it keeps getting wrong, say so ("Ngozi, with an N") or add it under Settings › Names and words to know. People with a note under People are listened for already. If a name on the list now turns up instead of a common one that sounds like it, take it off, or say "take Aoife off your list of words".

## It says a name wrong

Say how it sounds: "it's pronounced shi-vawn". It's used from the next sentence on, and kept under Settings › Names and words to know as `Siobhan = shi-vawn`. Change the spelling after the `=` until **Hear them** sounds right: short pieces with dashes work best. A name written with a capital is only matched with one, so "Mark" doesn't change the verb. Permission questions always say the word as it's written.

## "whisper on cuda unavailable" / the voice runs on the CPU

`chronos.bat doctor` shows where the voice and hearing run. Both use the NVIDIA card through the GPU build of PyTorch; if it says cpu, PyTorch is the CPU build. Fix: re-run `setup.bat` (it detects the card and installs the GPU build), or directly: `%USERPROFILE%\.chronos\venv\Scripts\python -m pip install --force-reinstall --no-deps "torch<2.16" --index-url https://download.pytorch.org/whl/cu126` with Chronos closed (Windows can't replace files that are in use). Newer PyTorch versions don't have a build for this card, which is why the version is held back.

If a game or another program has filled the graphics card's memory, Chronos moves its hearing or voice to the processor and carries on, a little slower. It goes back to the card at the next start.

## No voice / robotic voice

- No sound at all: check the Windows default output device; `chronos.bat doctor` prints the speaker in use.
- Sounds like the Windows narrator: Kokoro failed to load and the fallback took over; the reason is in `state/chronos.log` (`[mouth] kokoro failed`). Usually a broken install: re-run `setup.bat`.
- Don't like the voice: `chronos.bat voices`, then set `"voice"` in `chronos.json`. The first letter must match the accent (`b` British, `a` American).

## Slow replies

The time to first word is roughly: transcription + Claude's first sentence (1 to 4 seconds; more if it reads files first) + rendering the first clause of speech. On the GPU, transcription and speech take a fraction of a second each; on the CPU about a second each. To cut it: keep `effort` at `low`; make sure `chronos.bat doctor` shows both on cuda. Long tool work (web research) takes as long as it takes; Chronos should say a short line before starting it.

## The face says "Chronos is resting"

The face lost the voice line: Chronos isn't running or crashed. Start it again.

## A window says "Chronos needs reopening"

That window doesn't have this launch's key, so it can't show or do anything. It happens once after an update that changes the desktop app, and whenever you open Chronos's address in a browser yourself. Quit Chronos from its icon by the clock, then start it again.

## An update went wrong

Chronos normally notices and goes back by itself; **Health › Updates** in the full window (and lines starting `[update]` in `state/chronos.log`) say what happened. To go back by hand, in the Chronos folder:

```
git log --oneline -5
git reset --keep THE_VERSION_THAT_WORKED
```

It would then update again, so also set `"auto_update": false` in `chronos.json` until there's a fix.

If **Health** says a new version is waiting because files here have changes of your own, you both changed the same lines. **Update, and keep my changes** takes the new version and keeps yours on a branch; to see them again, `git diff main kept/THE_DATE` in the Chronos folder, and to throw them away, `git branch -D kept/THE_DATE`.

## A card says a file was damaged

The list it names was put back from its second copy, and the damaged file is kept next to it in `state/` as `.damaged.json`. Check that nothing's missing. If it keeps happening, check the disk (`chkdsk`).

## A window is off the screen, or the wrong size

Windows open where you left them. One that was on a monitor that's no longer there comes back onto the main screen. To start afresh, quit Chronos and delete `state/desktop.json`.

## "Chronos already seems to be running"

Another copy holds the face port, usually one started with `chronos.bat browser` or `console` while the desktop app runs (or the other way round). Quit one of them. If none is visible, a hidden one is still running: `Get-Process pythonw` and stop the one from `.chronos\venv`, or reboot. (The desktop app can't leave one behind: its engine is closed with it.)

## Reminders didn't fire

Reminders are spoken, and sent to your phone, only while Chronos is running; missed ones are announced at the next launch. Each one that went off is in the Conversation, with its time. Inspect `state/reminders.json`; an entry that makes no sense is skipped, and the log says so. Times are in `timezone` from `chronos.json`.

A repeating reminder keeps its time by the clock on the wall, also when the clocks change. Reminders and routines from before 23 December 2026 that had slipped by an hour at a clock change put themselves right the next time they're due.

## The snooze buttons aren't there, or "snooze" did something else

The buttons are there after a reminder has gone off: for ten minutes on the companion, an hour in the full window and three hours on the phone, or until you use them on any of the three. An iPhone can't put buttons on the notification itself, so tap it and they're at the bottom of the app. They're gone after Chronos restarts; asking ("remind me again at six") still works.

"Snooze" by voice means the last reminder, within 15 minutes of it. **Tomorrow** is the same time by the clock. A repeating reminder carries on as usual: snoozing adds one extra. To leave out the next one, press **Skip next** on the Reminders page.

## Typed sessions don't have the chronos tools

`chronos.bat chat` sessions get them from `.mcp.json`. If they're missing (or the folder moved), run `%USERPROFILE%\.chronos\venv\Scripts\python scripts\register_mcp.py`, then reopen the chat. Check inside a chat with `/mcp`.

## Chronos answers a question late, or seems confused after an interruption

The brain re-aligns its message stream after every interruption, and rebuilds the session if it can't. If it still seems off, say "clear the session".

## Chronos still asks after "stop asking for permission"

By design. That phrase only covers ordinary changes (medium risk). Deleting, installing, downloading, sending, publishing, registry, system or security settings, credentials, and Chronos's own code and permission rules are high risk and are always asked; the question says why ("this one deletes files"). The tiers are fixed rules in `chronos/risk.py`. The full window's **Activity** page shows every decision, its tier, and who made it.

## It doesn't stop when I talk over it

- It's only for wake word mode and hands-free. With push to talk the microphone is closed: press the key, Esc or Stop.
- Look at **Health**, under Ears. "Once it has talked for a few seconds" means it's still learning how its own voice sounds in your room, and it starts over whenever the microphone reopens. If it stays like that through a long answer, the log says "my own voice still gets through": see the next section.
- In wake word mode, when it spoke up by itself, say its name or "stop".
- Very loud speakers next to the microphone can drown you out. Turn them down a little, or move the microphone away.

## It stops for no reason, or answers itself

- If somebody else or a television is talking, that's what it heard. Say "wake word mode".
- If it's quiet, its own voice is getting through. Look in the log for "heard my own voice". Sound effects on the speakers or microphone (Windows enhancements, a soundbar's "virtual surround") change the sound after Chronos has sent it, so switch those off first.
- To go back to how it was, turn off **Settings > Hands-free: stop and listen when I talk over it**. It then doesn't listen while it's talking.

## Chronos ignores my "yes" in hands-free mode

A yes that starts while Chronos is still talking never counts, because it could be its own voice. Let it finish asking, then say it.

When the microphone is always on, anyone or anything in the room could say "okay". So a high-risk question needs its name: "Chronos, yes". Clicking Allow, the phone, and holding the talk key work as before. For ordinary questions say "yes" or "go ahead"; "okay" and "sure" aren't clear enough.

## It asks again about something I already allowed

A yes is remembered for one folder, one app, one website, or a command that only looks at things (sorting, filtering or shortening what it shows is fine). Running code, chained commands, searching the insides of a whole folder, reading files by a pattern that could be anything (`*.json`; `*.md` or `*.txt` is fine) and everything high-risk are asked each time. Broader approvals from before December 2026 were dropped, so some questions come back once.

## Memory search misses something, or seems out of date

The index re-reads a note whenever its size or modified time changes, so edits show up on the next search. It looks for the words and for the meaning. Point at the line under the note list on the Memory page to see whether meaning is on. If it says the model is still being fetched, Chronos tries again every six hours, at a quiet moment (it needs about 90 MB of disk and a connection to amazonaws.com); restarting Chronos tries sooner. New notes are learned a minute or so after they change. A name or a plainer word still helps when it misses. To rebuild it from scratch, use **Rebuild** on the Memory page or run `chronos.bat memory reindex`. Deleting `state/memory.db` is also safe: the vault is the real memory, and the index rebuilds itself (a damaged one does too). `chronos.bat memory search WORDS` searches from a terminal.

## Memory checkpoints: none written, or one wrote something wrong

After `checkpoint_idle_minutes` (default 10) of quiet and at least three new turns, Chronos writes a summary into today's daily note. A long talk takes several in a row, oldest part first. The Activity page shows each checkpoint and its result (failed ones retry 30 minutes later). Checkpoints only ever edit the vault, so a wrong line is fixed like any note: edit it on the Memory page or in Obsidian, or press **Forget** beside it on the **Review** tab. Set `checkpoint_idle_minutes` to 0 to turn them off.

## Chronos changed or emptied a note I wanted

Open the note on the Memory page and pick from **Earlier versions**: what it said before each change in the last month, by Chronos or by you. **Save** puts it back, **Reload** returns to how it is now. A note deleted from the Memory page is under Forget instead, for a week. Changes made in Obsidian or another program aren't kept here; Obsidian has its own file recovery.

## I told it to forget something, and it still knows, or I want it back

It deletes exactly what was on the list it showed you. Something that only means the same, without the words, is listed as a "maybe" and stays unless you tick it, so look again on the **Forget** tab with another word. A reminder or a routine that mentions it stays until you cancel it. If it still seems to know, ask where from: the answer may be in your email, your calendar or a file, which forgetting doesn't touch.

To get it back, say "put back what you just forgot", or use **Put back** on the **Forget** tab within seven days. A note that changed in the meantime keeps its changes. A copy of a note may also be in Obsidian (Settings › File recovery), OneDrive or another program's backup (Chronos clears its own); clear it there too if it must be gone.

## Something it remembers is marked out of date, and it isn't

The line has an end date, like `(until 2026-08-31)`. Press **Still true** beside it on the **Review** tab, or change the date in the note.

## Chronos can't bring a window forward, or typing and clicks go nowhere

Windows blocks a normal program from typing into, clicking or focusing a window that runs as administrator (Task Manager, installers, an admin terminal). Chronos never runs as administrator and doesn't get around that protection, so do those steps yourself. Games in exclusive full screen also ignore it. If a window is on another virtual desktop, Chronos can't see it; switch to that desktop first. The Activity page's **Computer and screen** filter shows every attempt and its result.

## Holding Shift doesn't type what I say

- **Chronos answered instead.** Shift has to go down with the talk key or while you hold it, and nothing else with it. One of Chronos's own windows in front also means you're talking to Chronos.
- **Nothing appeared.** Click where the words should go first. If Windows refused, a card has your words and the reason. In a window that runs as administrator nothing can be typed.
- **Windows shows "Filter Keys" or the text jumps to the right side.** Those are Windows' own shortcuts for the **right** Shift key. Use the left one, or let go of Shift once you've started talking.
- **The keyboard's language changed.** With several keyboard layouts, Windows may use Ctrl+Shift to switch between them: Windows Settings, Time & language, Typing, Advanced keyboard settings, Input language hot keys.

Or switch it off: Settings, "Hold Shift with the talk key".

## Chronos can't find a button or field in an app

It works by the names the app gives its parts (the ones screen readers use). Some apps give none, or leave some out:

- Ask it to "read it from a picture". It then reads the words off the window with Windows' text recognition and can click on those. Icons without words can't be found this way; it can still look at the screen and click by position.
- "Windows has no text recognition for your language": Settings › Time & language › Language & region › Add a language, and add English (or yours).
- "Reading buttons and fields isn't available": a package didn't install. Close Chronos, run `setup.bat` again, and start it.
- A password field is never filled in, by design. Type it yourself.
- "The app has frozen": Windows says it isn't answering. Wait, or close it yourself (or ask Chronos to close it).

## Files I had organised aren't where I expect

**Activity › File moves** lists each batch: what went where, and what stayed and why. **Put all back** returns them. A file stays where it is if its old place has been taken by another file with the same name, or if it has been moved again since; move or rename the other one, then press it again. Chronos never deletes or overwrites a file while organising.

If it said some weren't moved, the usual reason is that they're open in another program: close it and ask again.

## A screen picture comes out black or shows the wrong thing

Some apps block screen capture (protected video, some games and graphics apps). For one window, Chronos captures the window itself, so things covering it don't matter. If that capture is blank it falls back to the screen area, and then anything on top shows too (it says so). A minimized window has nothing to capture; restore it first. To stop Chronos looking at the screen entirely, switch off **Let Chronos look at the screen** in Settings.

## The Chrome switch is on but Chronos can't use the browser

The switch applies at the next start. Chrome needs the Claude in Chrome extension installed, signed in to the same Claude account, and Chrome running. Check from a terminal with `claude --chrome`, then `/chrome`. Chronos works in the extension's own tab group, never your tabs, and asks before opening or reading a page (medium risk) and always before clicking, typing or filling in forms (high).

## A task stopped, or only did part of the job

Open **Tasks** in the Chronos window: each one keeps its plan, what it changed, and why it ended.

- **Partly done.** A step wasn't finished or couldn't be confirmed. The usual reason is that it needed something it wasn't started with (say, permission to change files), or a question nobody answered within half an hour. It says so at the end; answer it, or ask again and say what it may do ("...and you can move files").
- **Cut off.** Chronos was closed or crashed while it worked. It never starts a task again by itself, because half of it may already be done. Press **Start it again**, or say yes when Chronos asks.
- **Stopped after 20 minutes.** That's the limit for one task. Ask for a smaller piece.
- **The plan's usage limit.** Tasks use your Claude plan like everything else, and a long one uses a fair amount. `task_effort` set to `low` in `chronos.json` uses less.

"Stop" only stops what Chronos is saying or answering. To stop a task, say "cancel the task" or press **Cancel**. Whatever it had already done stays done.

The Activity page's **Tasks** filter shows every tool a task used, and every permission decision. To keep everything in the conversation instead, switch off **Work on longer jobs in the background** in Settings.

## A task wants a yes, but Chronos isn't asking

It waits for a quiet moment, so it doesn't talk over you. The question is already on screen, in the companion and on the phone, and the buttons there work right away. After three spoken tries it only stays on screen.

## A routine didn't run, or its result was never spoken

Routines only run while Chronos is running. One that runs on its own doesn't wait for a gap in the conversation, but it does wait for room if two tasks are already going; one that runs with you starts 15 seconds after you last spoke. A run missed by more than 12 hours is skipped, not run late; the **Routines** page shows each one's last run and the Activity page's **Routines** filter shows every run, skip and refusal. Check that **Run routines** is on in Settings and that the routine isn't paused.

A routine that runs on its own holds its result until you're at the computer, judged by Windows' idle time (no key or mouse input for two minutes means you're away). Results waiting for you are listed at the top of the Routines page. If you use Chronos by voice from across the room without touching the computer, switch off **Hold routine results** in Settings and they're spoken as soon as they're ready. A routine that found nothing worth saying holds nothing; that's on purpose.

If a routine said it couldn't do something, that's the rule for routines on their own: they can read, search, use memory and set new reminders, but not change the ones you have (plus read your accounts if you allowed that), and anything else becomes a question for you. Say yes when you hear it, or set the routine up to run "with you there".

## Chronos didn't tell me something had changed

Look at **Heads-ups** › Noticed lately. If it's listed, the right-hand side says why you didn't hear it: waiting for quiet hours to end, over the daily limit, a kind you've switched off, or over before there was a good moment. If it isn't listed:

- The website may not have passed it on yet. Chronos looks every ten minutes, but some websites only refresh that address every few hours. Google Calendar and 7shifts don't say how often.
- A change is only believed on the second look, a couple of minutes later. A calendar that's suddenly empty is given six hours.
- In a calendar where "Someone else makes this one" is off, only what other people move or cancel counts, and things that overlap. To change that, stop watching it and add it again with the box ticked.
- Changes more than four weeks ahead, and overlaps more than two weeks ahead, aren't brought up.
- Nothing is said while a full-screen game, film or presentation is running, or while you're away without a phone that has notifications on. It waits.

## Chronos says it can't read my calendar

The private address was probably reset, or the calendar's owner switched sharing off. Get a fresh address (**Heads-ups** › Where to find the address), press **Stop watching** on the old one and add the new one. "That address answered, but not with a calendar" means it's the address of a web page: look for the one ending in `.ics`, or marked iCal. If it only says it couldn't reach the website, your internet or that website was down, and it tries again by itself.

## Chronos brings up too much, or at the wrong time

On the **Heads-ups** page, switch off the kinds you don't want, lower the number a day, or change the quiet hours. Or say it: "stop telling me about memory", "leave me alone until six". The switch at the top (or in Settings) turns all of it off, and then nothing is watched. Reminders, routines and task results aren't heads-ups and don't follow the quiet hours.

## A folder routine didn't fire

It reacts to new files directly in that folder (not subfolders), once a file's size has stopped changing for about 10 seconds. Files that were already there when the routine was set up don't count, and neither do half-finished downloads (`.crdownload`, `.part`, `.tmp`). Check the pattern on the Routines page (`*.pdf` won't match `.PDF.lnk` shortcuts). Watching the vault or Chronos's own `state` folder is refused, since its own notes would set it off.

## The phone app says it can't reach your PC

Chronos runs on the PC; the phone only talks to it. Check, in order: the PC is on and awake (a sleeping PC drops off the network; Windows Settings › System › Power › Sleep, "Never" when plugged in, if you need it reachable all day); Chronos is running; Tailscale is connected on both (on the iPhone, the Tailscale app's switch is on); phone access is on (`chronos.bat phone` says "on"). Run `chronos.bat phone` for all of it at once. School or work Wi-Fi occasionally blocks Tailscale; mobile data is the quick test.

## Pairing fails

The code is 8 digits, lasts 10 minutes, pairs up to three times and stops after five wrong tries: press **Pair a phone** again for a fresh one. If Safari paired but the Home Screen app asks for a code, that's iPhone keeping the two separate; type the code still showing on the PC. Make sure the link starts with `https://` and your PC's Tailscale name; the `127.0.0.1` link only works on the PC itself (it's shown while phone access is off).

## No microphone, sound or notifications on the phone

- **Microphone**: iPhone only allows it on an `https://` page, which Tailscale provides. If you said no once, allow it in iPhone Settings › Apps › Safari › Microphone (or for the Chronos app). iPhone may ask again after the app has been closed for a while.
- **After a restart**: when Chronos restarts on the PC (after an update, say), the app on the phone carries on by itself and fills in what it missed. If it looks stuck, close it from the app switcher and open it again.
- **Sound**: the speaker button in the app's top bar turns Chronos's voice on and off. Tap anywhere in the app once after opening it; iPhone only lets a page play sound after a tap.
- **Notifications**: they only work from the Home Screen app, on iOS 16.4 or newer. In the app, ⋯ › Notifications › Turn on, then Test. Also check iPhone Settings › Notifications › Chronos, and Focus modes. On the PC, Phone shows which phones have them on and the Activity page (filter: Phone) shows each one sent and what Apple's push service answered.

## Moved the folder

Run `setup.bat` again (fast when everything is installed); it re-registers the tools (Claude Code's `.mcp.json` and Codex's `.codex/config.toml`) and re-points the Desktop shortcut at the new path. The Python environment lives in `%USERPROFILE%\.chronos\venv` and doesn't move. A conversation from before the move starts fresh (Claude Code files sessions by folder); the vault carries everything that matters.

## Speech sounds too fast or too slow

`speed` in `chronos.json`: 1.0 is the voice model's native pace (about 165 words a minute), 1.15 the default (about 185), 1.3 still fully intelligible (about 205). It's applied inside the voice model, so pitch doesn't change. Measure with `chronos.bat bench`.

## No sound after plugging in headphones

Chronos plays through whatever Windows' default output is, and moves within a few seconds when that changes: headphones plugged in or out, a Bluetooth headset connecting, another device picked in Windows. The microphone follows the same way, unless one is pinned with `mic_device`. While there's no speaker at all it keeps the captions going and looks again every few seconds. The log's `[mouth] audio out via ...` lines show what it's using. If it uses the wrong device, pick the right one in Windows Settings > System > Sound.
