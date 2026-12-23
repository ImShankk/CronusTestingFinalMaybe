---
status: active
project: meta
type: index
---
# Vault Index

Chronos reads this at the start of every session. It has two jobs: **who you are** (so Chronos works the way you do) and **the map of this vault** (so anything can be found in one step). Chronos's own identity is not here; it lives in `CLAUDE.md` in the Chronos folder.

## Who I Am

[FILL IN: your name, where you live (city and timezone), what you do. Chronos: offer to interview the user and fill this in.]

## Key People

*(One line each, as they come up: **[[Name]]**, who they are to you.)*

## Projects

*(One line per project, linked to its note in `02 - Projects`.)*

## What's Active Right Now

All open work lives in one note: [[Active Priorities]]. Check it at the start of a session and verify an item's real state before acting on it.

## Personal Interests

*(Filled in as Chronos learns them.)*

## My Preferences for Working with AI

- **Short answers.** Lead with the answer. Expand only when I ask.
- **Plain language, be direct.** No hedging, no filler, no flattery.
- **Push back.** If you think I'm wrong, say so and show why. Change your mind only if my argument actually changes it.
- **Do it right the first time.** Don't park known flaws for "later".
- **Ask before you change things outside the vault**, and ask one question at a time.

## Vault Structure

```
00 - Inbox          quick captures, sorted later
01 - Daily Notes    one log per day, in month folders (10 - October 2026)
02 - Projects       one note per project, plus its folder index
03 - People         one note per person who matters to the work
04 - Resources      reference material, how-tos, saved methods
05 - Archive        finished or retired notes
Active Priorities.md   everything open right now
```

## How Memory Works (for Chronos)

This vault is your memory, and it has no size limit because you never hold all of it. Hold the current task; know where the rest is. Start here, follow the folder indexes and `[[links]]`, or search: `memory_search` covers every note and past conversation (by words and by meaning; try other words if the first miss), and Grep finds exact text. Knowing a note exists is as good as holding it. If it isn't written down, you don't know it: say so rather than guess.

## Vault Rules

### Frontmatter
Every note starts with YAML frontmatter. Infer the values; never ask for them.

```yaml
---
status: active      # active | completed | parked | idea | archived
project: chronos    # a project slug, or personal, or meta
type: reference     # index | reference | guide | plan | log
---
```

- **status**: in progress or has open items → `active`; done → `completed`; someday → `idea`; gone quiet → `parked`; in the Archive → `archived`.
- **project**: what the note serves. Daily notes → `personal`. Root files → `meta`.
- **type**: `index` (a folder map), `reference` (look-up material), `guide` (how-to), `plan` (a strategy or phased build), `log` (dated record).

### Links
Link people, projects, products and any note this one depends on, once per note, with `[[Note Name]]`. Don't link generic words.

### Folder indexes
Every folder has an index note named after it (`02 - Projects.md`) listing each note with one line. When you create, rename, move, or materially change a note, update its folder index in the same pass. A new folder gets its index and a line in **Vault Structure** above at the same time.

### Append before you create
Prefer adding to an existing note over making a new one. When you revise, replace the old text rather than keeping both versions.

### Renames
Renaming a note outside Obsidian breaks `[[links]]` to it. If you rename a file directly, find and fix every `[[old name]]` yourself.

### Daily notes
- Path: `01 - Daily Notes/NN - Month YYYY/YYYY-MM-DD.md` (month folders from the very first note).
- Create from `01 - Daily Notes/Daily Note Template.md`.
- If today's note exists, append `## Session N` and add a line to its **Index**; never overwrite.
- Timestamp each session in local time. Check the real date first.
- At the start of a session, look at the most recent daily note; if you know things it's missing, append them.
- When the user signals they're done for the day, offer to update today's note. Never suggest they stop.

### Living profile
Update **Key People**, **Personal Interests**, and **Who I Am** details (not the basic bio) quietly as you learn them, and log each change under "Profile Updates" in today's daily note. A passing mention isn't a trait. Never edit **My Preferences for Working with AI** or **Vault Rules** on your own.

### Archiving
Only when the user says so: set `status: archived`, move the note to `05 - Archive`, update both folder indexes, and confirm.

### Writing for the user
No em dashes in anything drafted for publishing (posts, emails, pages); they read as AI-written.
