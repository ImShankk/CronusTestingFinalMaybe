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

## Next

Each phase starts only when it's been agreed.

| Phase | What it brings | Size, risk to what works |
|---|---|---|
| **2. Task manager** | Longer jobs run in their own session with a plan, progress, a check of the result and a cancel button, while the conversation stays free | large, high |
| **3. Better computer control and screen understanding** | Buttons and fields by name instead of by coordinates, file organising with undo, reading text off the screen locally | large, medium |
| **4. Proactive help** | Schedule changes, clashes and PC warnings, with quiet hours, daily limits and no repeats. It suggests; it doesn't act | medium, low |
| **5. Memory you control** | Review, delete and expire what it remembers; search by meaning | medium, low |
| **6. Natural voice** | Interrupting by voice, better turn-taking | medium to large, high |
| **7. Football** | Fixtures, results, comparisons and predictions, with facts kept apart from opinions | medium, low |
| **8. Camera** | "What am I holding?", one picture at a time, on request | medium, low |

## Open problems

- One thing at a time: saying something new cancels what's running, and
  routines share the conversation's session (phase 2).
- Notes, conversations and single approvals can't be deleted in the app, and
  history is never trimmed (phase 5).
- The Windows fallback voice, used only when Kokoro can't start, needs
  sturdier handling of unusual punctuation.
- Cards on the phone show raw `**bold**` marks.
- Google connections belong to the Claude account, so Chronos can't tell when
  one has expired until it tries.
- Not tested: several monitors, scaled displays, windows running as administrator.

## Decisions

- **Keep two processes** (a light desktop app and the engine). Grow inside the
  engine rather than adding services.
- **Rules in code, not in the prompt.** The model can be talked round; the
  permission gate can't.
- **When in doubt, a tier up.** An extra question costs a second.
- **Background work never asks and never acts.** It leaves a question for you.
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
