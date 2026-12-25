"""The full app's data, served by the face server under /api/ (token required,
reads included). Everything stays on this machine.

  GET  /api/history      recent conversation turns
  GET  /api/reminders    upcoming reminders       POST /api/reminders/cancel {id}
                         ...change {id, when?, text?, skip?}, and again {id, when} for one that has just gone off
  GET  /api/routines     routines + held results  POST /api/routines/pause {id, paused}
                                                  POST /api/routines/delete {id}
  GET  /api/tasks        tasks, newest first      POST /api/tasks/cancel {id}
                                                  POST /api/tasks/again {id}
  GET  /api/memory/tree  vault notes              GET  /api/memory/file?path=
                                                  POST /api/memory/file {path, text}
  GET  /api/memory/earlier?path=      what it said before each change (earlier.py)   &id= one of them
  GET  /api/settings     editable settings        POST /api/settings {key, value}
  GET  /api/voices       voices + lab results     POST /api/voice/try {voice}, /api/voice/words
  GET  /api/memory/search?q=&scope=   full-text search over notes and conversations
  GET  /api/memory/stats              the search index      POST /api/memory/reindex
  GET  /api/memory/duplicates         notes that look written twice (review only)
  GET  /api/memory/review             what's unconfirmed, out of date and newly learned (review.py)
                                      POST /api/memory/confirm {note, text, what}
  GET  /api/memory/find?about=        everything about something, to forget (forget.py; nothing is deleted)
                                      POST /api/memory/forget {find, items} or {kind, ref, text, t}
  GET  /api/memory/forgotten          what can still be put back   POST .../back {id}   POST .../erase {id}
  GET  /api/approvals                 what's allowed without asking      POST /api/approvals/drop {key}
  GET  /api/health       what's loaded and how it's doing
  GET  /api/activity     the engine log's tail
  GET  /api/moves        files moved lately       POST /api/moves/undo {id}
  GET  /api/watch        heads-ups, calendars     POST /api/watch/calendar {url, name, others}
                                                  POST /api/watch/calendar/remove {id}
                                                  POST /api/watch/check, /api/watch/set {...}
  GET  /api/watch/pc     how the PC is doing now
  GET  /api/actions      the action log: permission decisions and tools that ran
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from chronos import (about, activity, approvals, backup, calendars, clock, earlier, ears, files, forget, health, history, keys, memory, pages, plan, qr, review, routines,
                     tailscale, tasks, update, waiting, watch, words)
from chronos.config import STATE_DIR, save_key

LOG_FILE = STATE_DIR / "chronos.log"

# key: (kind, options, label, applies) ; applies: "live" or "restart"
SETTINGS = {
    "user_name": ("text", None, "What Chronos calls you", "restart"),
    "timezone": ("text", None, "Time zone (blank = this PC's)", "restart"),
    "voice": ("text", None, "Voice", "live"),
    "words": ("lines", None, "Names and words to know, one on each line. To say how one sounds: Siobhan = shi-vawn", "live"),
    "speed": ("number", [0.8, 1.5], "Speaking rate", "live"),
    "mic_mode": ("choice", ["ptt", "wake", "open"], "Microphone", "live"),
    "talk_over": ("bool", None, "Hands-free: stop and listen when I talk over it", "live"),
    "ptt_key": ("text", None, "Talk key", "restart"),
    "draw_to_ask": ("bool", None, "Hold the talk key and draw a box with the mouse to ask about that part of the screen", "live"),
    "tap_to_type": ("bool", None, "Tap the talk key twice to type, along with whatever you've selected", "live"),
    "listen_for_answers": ("bool", None, "In push to talk, listen for 8 seconds after I ask you something", "live"),
    "dictate": ("bool", None, "Hold Shift with the talk key to have what you say typed where the cursor is", "live"),
    "mic_device": ("text", None, "Which microphone (blank = Windows' own choice)", "restart"),
    "thinking_tick": ("bool", None, "Tick while thinking", "live"),
    "model": ("text", None, "Claude model", "restart"),
    "effort": ("choice", ["low", "medium", "high"], "How long it thinks", "restart"),
    "deep_model": ("text", None, "Model for \u201cthink harder\u201d (blank = same)", "restart"),
    "stt_model": ("choice", ["tiny.en", "base.en", "small.en", "medium.en"], "Speech recognition", "restart"),
    "stt_device": ("choice", ["auto", "cuda", "cpu"], "Speech recognition runs on", "restart"),
    "tts_device": ("choice", ["auto", "cuda", "cpu"], "Voice runs on", "restart"),
    "resume_last_session": ("bool", None, "Pick up the last conversation", "restart"),
    "resume_within_hours": ("number", [0, 168], "\u2026if it's newer than (hours)", "restart"),
    "checkpoint_idle_minutes": ("number", [0, 240], "Memory checkpoint after this many quiet minutes (0 = off)", "live"),
    "search_by_meaning": ("bool", None, "Search memory by meaning too, with a small model on this PC (80 MB, fetched once)", "live"),
    "keep_history_days": ("number", [0, 3650], "Delete conversations and the activity log after this many days (0 = keep them; otherwise 30 or more)", "live"),
    "backup_dir": ("text", None, "Copy the daily backup to this folder too, on another drive for example (blank = only on this one)", "live"),
    "computer_control": ("bool", None, "Let Chronos work windows, apps, the keyboard and mouse", "live"),
    "screen_access": ("bool", None, "Let Chronos look at the screen when asked", "live"),
    "chrome_browser": ("bool", None, "Let Chronos use your Chrome (Claude in Chrome extension)", "restart"),
    "tasks": ("bool", None, "Work on longer jobs in the background while you talk", "live"),
    "routines": ("bool", None, "Run routines (off pauses all of them)", "live"),
    "follow_ups": ("bool", None, "Let Chronos set follow-ups on things you said you'd do", "live"),
    "heads_ups": ("bool", None, "Let Chronos bring things up by itself (more on the Heads-ups page)", "live"),
    "day_start": ("bool", None, "Say what's on today, the first time you're here in the morning", "live"),
    "away_detection": ("bool", None, "Hold routine results and follow-ups until you're at the computer", "live"),
}
# How the Settings page puts them: under what, and in words.
SECTIONS = [
    ("You", ["user_name", "timezone", "words"]),
    ("Talking", ["voice", "speed", "mic_mode", "ptt_key", "mic_device", "talk_over", "listen_for_answers", "draw_to_ask", "tap_to_type",
                 "dictate", "thinking_tick"]),
    ("What it may do", ["computer_control", "screen_access", "chrome_browser", "tasks", "routines"]),
    ("Bringing things up", ["heads_ups", "follow_ups", "day_start", "away_detection"]),
    ("Memory", ["resume_last_session", "resume_within_hours", "checkpoint_idle_minutes", "search_by_meaning", "keep_history_days", "backup_dir"]),
    ("Under the hood", ["model", "effort", "deep_model", "stt_model", "stt_device", "tts_device"]),
]
_WHERE = {"auto": "The graphics card if it can", "cuda": "The graphics card", "cpu": "The processor"}
SAYS = {
    "mic_mode": {"ptt": "Only while I hold the talk key", "wake": "When I say its name", "open": "All the time"},
    "effort": {"low": "Briefly, for quick answers", "medium": "A bit longer", "high": "At length"},
    "stt_model": {"tiny.en": "Quickest, misses the most", "base.en": "Quick", "small.en": "Accurate (recommended)", "medium.en": "Most accurate, slower"},
    "stt_device": _WHERE, "tts_device": _WHERE,
    "ptt_key": {"right_ctrl": "Right Ctrl", "right_alt": "Right Alt", "right_shift": "Right Shift", "caps_lock": "Caps Lock", "scroll_lock": "Scroll Lock",
                "pause": "Pause", "home": "Home", "insert": "Insert", **{f"f{n}": f"F{n}" for n in (4, 6, 7, 8, 9, 10)}},
}


def voice_name(v: str) -> str:
    """bm_george: George (British man)."""
    parts = [p.strip() for p in str(v).split(",") if valid_voice(p)]
    if not parts:
        return str(v)
    who = " and ".join(p[3:].capitalize() for p in parts)
    return f"{who} ({'British' if parts[0][0] == 'b' else 'American'} {'blend' if len(parts) > 1 else 'man' if parts[0][1] == 'm' else 'woman'})"


def offers(key: str, now) -> dict[str, str]:
    """What can be picked for a setting, and how it's put. What it is now is always among it."""
    if key == "voice":
        said = {v: voice_name(v) for v in KOKORO_UK}
    elif key == "mic_device":
        said = {n: n for n in ears.mics()}
        said = {"": "The one Windows uses", **said} if said else {}
    else:
        said = dict(SAYS.get(key, {}))
    if said and now and str(now) not in said:
        said[str(now)] = voice_name(now) if key == "voice" else str(now).replace("_", " ")
    return said


TIERS = [
    {"tier": "low", "asks": "never",
     "what": "Reading, searching, the web, Chronos's own tools, writing memory notes, arranging windows, showing you where to click, "
             "media and volume keys, looking through a folder and planning how to tidy it, seeing how this PC is doing, pausing or deleting a routine, starting or stopping a background task (the task "
             "still asks for whatever it does). A web page only if a search found it, you named "
             "the site, or it's a well-known reference site."},
    {"tier": "medium", "asks": "unless you've said \u201cstop asking for permission\u201d",
     "what": "Ordinary changes: editing files in your folders, running commands, helper agents, "
             "reading your connected accounts and watched calendars, opening apps, pages and files, closing a window, "
             "looking at the screen, reading what's in a window, moving one file, opening or reading pages in your Chrome, a website it hasn't been to."},
    {"tier": "high", "asks": "always, in every mode",
     "what": "Deleting, installing, downloading, sending or publishing, system and security settings, "
             "reading or changing passwords and keys, Chronos's own files and permission rules, running code "
             "written on the spot, running a program file, typing, "
             "pressing keys or buttons or filling things in in another app, moving several files at once, clicking, typing or running code on a website, "
             "setting up a routine (it acts later on its own), and making Chronos forget something."},
]
KOKORO_UK = ["bm_george", "bm_lewis", "bm_daniel", "bm_fable", "bf_emma", "bf_isabella", "bf_alice", "bf_lily"]
TRY_LINE = "Morning. You've got a couple of things coming up today. Want me to run through them?"
STARTED = time.time()


class ApiError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


def valid_voice(v: str) -> bool:
    parts = [p.strip() for p in str(v).split(",") if p.strip()]
    return 0 < len(parts) <= 3 and all(len(p) <= 24 and p[:1] in "ab" and p[1:2] in "fm" and p[2:3] == "_"
                                       and p[3:].isalpha() for p in parts) and len({p[0] for p in parts}) == 1


def coerce(key: str, value):
    if key not in SETTINGS:
        raise ApiError(400, f"{key} can't be changed here")
    kind, opts, _, _ = SETTINGS[key]
    if kind == "bool":
        if not isinstance(value, bool):
            raise ApiError(400, "expected true or false")
        return value
    if kind == "number":
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise ApiError(400, "expected a number")
        if not opts[0] <= v <= opts[1]:
            raise ApiError(400, f"between {opts[0]} and {opts[1]}")
        if key == "keep_history_days" and 0 < v < forget.LEAST_DAYS:
            raise ApiError(400, f"0 to keep everything, or at least {forget.LEAST_DAYS} days")
        return round(v, 2)
    if kind == "lines":
        try:
            return words.clean(value if isinstance(value, (str, list)) else "")
        except ValueError as e:
            raise ApiError(400, str(e))
    v = str(value).strip()[:200]
    if kind == "choice" and v not in opts:
        raise ApiError(400, f"one of {', '.join(opts)}")
    if key == "voice" and not valid_voice(v):
        raise ApiError(400, "a Kokoro voice like bm_george, or up to three of one accent joined by commas")
    if key == "timezone" and not clock.known(v):
        raise ApiError(400, "not a time zone I know; they look like Europe/London or America/New_York")
    if key == "backup_dir":
        try:
            return backup.check_folder(v)
        except ValueError as e:
            raise ApiError(400, str(e))
    if key == "ptt_key":
        try:
            keys.resolve(v)
        except ValueError:
            raise ApiError(400, "not a key I know; try right_ctrl, right_alt, f9, home or scroll_lock")
        except Exception:                    # the keyboard can't be reached just now: take their word for it
            pass
        return v or "right_ctrl"
    return v


def vault_path(vault: Path, rel: str) -> Path:
    """A note inside the vault, never outside it (no .., no absolute paths)."""
    root = vault.resolve()
    p = (root / str(rel)).resolve()
    if p != root and root not in p.parents:
        raise ApiError(403, "outside the vault")
    if p.suffix.lower() != ".md":
        raise ApiError(400, "notes only (.md)")
    return p


class DesktopApi:
    def __init__(self, app):
        self.app = app
        self._running: str | None = None

    @property
    def vault(self) -> Path:
        return Path(self.app.cfg.get("vault_dir") or "vault")

    @property
    def index(self) -> memory.MemoryIndex:
        return memory.index_for(self.vault)

    # ---- reads ---------------------------------------------------------------
    def get(self, path: str, q: dict):
        if path == "/api/history" and q.get("day"):
            days, day = history.days(), str(q["day"])
            return {"turns": history.on(day), "day": day, "before": max((d for d in days if d < day), default=""),
                    "after": min((d for d in days if d > day), default="")}
        if path == "/api/history":
            return {"turns": history.recent(min(int(q.get("limit", 200)), 1000))}
        if path == "/api/reminders":
            return {"reminders": [self._reminder(r) for r in self.app.store.all()]}
        if path == "/api/lists":
            return self.app.lists.page(self.app.now())
        if path == "/api/routines":
            return {"routines": [self._routine(r) for r in self.app.routines.all()],
                    "held": [{k: n.get(k) for k in ("id", "t", "name", "text")} for n in self.app.routines.notices()],
                    "on": bool(self.app.cfg.get("routines", True))}
        if path == "/api/tasks":
            m = self.app.tasks
            return {"tasks": [m.public(t) for t in reversed(m.all())], "on": bool(self.app.cfg.get("tasks", True)),
                    "needs": tasks.NEEDS}
        if path == "/api/memory/tree":
            return {"notes": self._tree()}
        if path == "/api/memory/file":
            p = vault_path(self.vault, q.get("path", ""))
            if not p.exists():
                raise ApiError(404, "no such note")
            return {"path": q.get("path"), "text": p.read_text(encoding="utf-8", errors="replace"),
                    "mtime": p.stat().st_mtime}
        if path == "/api/memory/earlier":
            rel = vault_path(self.vault, q.get("path", "")).relative_to(self.vault.resolve()).as_posix()
            if not q.get("id"):
                return {"earlier": earlier.of(rel)}
            text = earlier.read(rel, str(q["id"]))
            if text is None:
                raise ApiError(404, "that copy is gone")
            return {"text": text}
        if path == "/api/settings":
            cfg = self.app.cfg
            return {"settings": [{"key": k, "kind": s[0], "options": s[1], "label": s[2], "applies": s[3], "says": offers(k, cfg.get(k)),
                                  "value": words.lines() if k == "words" else cfg.get(k)} for k, s in SETTINGS.items()],
                    "sections": SECTIONS,
                    "permissions": cfg.get("permission_mode", "ask"), "tiers": TIERS}
        if path == "/api/memory/search":
            q_text = str(q.get("q", "")).strip()[:300]
            if not q_text:
                return {"hits": []}
            hits = self.index.search(q_text, limit=min(int(q.get("limit", 20)), 30), scope=q.get("scope", "all"))
            return {"hits": [dict(h, snippet=str(h["snippet"] or "")) for h in hits]}
        if path == "/api/memory/stats":
            return self.index.stats()
        if path == "/api/memory/duplicates":
            return {"pairs": self.index.duplicates()}
        if path == "/api/memory/review":
            return review.look(self.vault, float(q.get("days") or review.DAYS))
        if path == "/api/memory/find":
            try:
                f = forget.find(self.index, str(q.get("about", "")), tasks=self.app.tasks.store,
                                others=forget.mentions(self.app.store.all(), self.app.routines.all(), self.app.lists.all(), self.app.web.all()))
            except forget.ForgetError as e:
                raise ApiError(400, str(e))
            return {"find": f.id, "also": f.also, "more": f.more, "about": f.about,
                    "things": [{"i": i, "kind": c.kind, "where": c.where, "text": c.shown(400), "sure": c.sure}
                               for i, c in enumerate(f.things, 1)]}
        if path == "/api/memory/forgotten":
            return {"forgotten": forget.recent()}
        if path == "/api/backups":
            return backup.page(str(self.app.cfg.get("backup_dir") or ""), self.app.now())
        if path == "/api/backups/look":
            return self._backup_look(str(q.get("name", "")))
        if path == "/api/approvals":
            return {"approvals": [{"key": k, "what": approvals.describe(k), "since": v.get("since")}
                                  for k, v in self.app.approvals.all().items() if isinstance(v, dict)]}
        if path == "/api/actions":
            return {"events": activity.recent(min(int(q.get("limit", 400)), 3000))}
        if path == "/api/moves":
            return {"moves": files.recent()}
        if path == "/api/watch":
            return self._watch()
        if path == "/api/watch/pc":
            r = health.read()
            return dict(r, top=health.biggest(), health=self.app.watcher.health,
                        disks=[dict(d, short=bool(health._short_of_space(d))) for d in r["disks"]])
        if path == "/api/voices":
            return self._voices()
        if path == "/api/phone":
            return self._phone()
        if path == "/api/health":
            return self._health()
        if path == "/api/news":
            return {"unseen": about.unseen(), "all": about.entries()}
        if path == "/api/activity":
            n = min(int(q.get("lines", 300)), 2000)
            try:
                lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
            except OSError:
                lines = []
            return {"lines": lines}
        raise ApiError(404, "not found")

    # ---- changes ---------------------------------------------------------------
    def post(self, path: str, data: dict):
        app = self.app
        if path.startswith("/api/phone/"):
            return self._phone_post(path, data)
        if path.startswith("/api/watch/"):
            return self._watch_post(path, data)
        if path == "/api/news/seen":
            about.seen()
            return {}
        if path.startswith("/api/backups/"):
            return self._backups_post(path, data)
        if path == "/api/report":
            from chronos import report
            return {"name": report.save(self._health()).name}
        if path == "/api/update/now":
            if not update.ask():
                raise ApiError(409, "only the desktop app updates Chronos; open it from the shortcut")
            activity.record("update", event="asked for", by="app")
            return {}
        if path == "/api/reminders/cancel":
            r = app.store.cancel(int(data.get("id", 0)))
            if r is None:
                raise ApiError(404, "no such reminder")
            return {"cancelled": r.id}       # the reminder loop republishes within 2 s
        if path == "/api/reminders/again":       # one that has just gone off: again later, or done
            try:
                at = app.put_off(int(data.get("id", 0)), str(data.get("when") or ""), "app")
            except LookupError as e:
                raise ApiError(404, str(e.args[0]))
            except ValueError as e:
                raise ApiError(400, str(e))
            return {"when": clock.spoken_when(at, app.now()) if at else ""}
        if path == "/api/lists":
            try:
                return app.change_list(data, "app")
            except LookupError as e:
                raise ApiError(404, str(e.args[0]))
            except (ValueError, TypeError) as e:
                raise ApiError(400, str(e))
        if path == "/api/reminders/change":
            now = app.now()
            when = str(data.get("when") or "").strip()
            try:
                r = app.store.change(int(data.get("id", 0)), now=now,
                                     text=str(data["text"]) if data.get("text") is not None else None, due=clock.parse_when(when, now) if when else None, skip=bool(data.get("skip")),
                                     later=0 if when else int(data.get("later") or 0))
            except ValueError as e:
                raise ApiError(400, str(e))
            if r is None:
                raise ApiError(404, "no such reminder")
            return self._reminder(r)
        if path == "/api/routines/pause":
            # pausing is always safe; resuming restores one you approved when it was set up
            paused = bool(data.get("paused", True))
            r = app.routines.set_enabled(int(data.get("id", 0)), not paused, app.now())
            if r is None:
                raise ApiError(404, "no such routine (a one-off whose time passed while paused is removed)")
            activity.record("routine", event="paused" if paused else "resumed", id=r.id, name=r.name, by="app")
            return {"id": r.id, "enabled": r.enabled}
        if path == "/api/routines/delete":
            r = app.routines.remove(int(data.get("id", 0)))
            if r is None:
                raise ApiError(404, "no such routine")
            activity.record("routine", event="deleted", id=r.id, name=r.name, by="app")
            return {"deleted": r.id}
        if path == "/api/tasks/cancel":      # a task, or the routine running on its own ("r3")
            wid = str(data.get("id", ""))
            if wid not in [str(w["id"]) for w in app.bus.snapshot()["tasks"]]:
                raise ApiError(404, "that isn't running any more")
            app._from_thread("work_stop", wid, "app")
            return {"stopping": wid}
        if path == "/api/tasks/again":
            tid = int(data.get("id", 0))
            old = next((t for t in app.tasks.all() if t.id == tid), None)
            if old is None or old.status in tasks.ACTIVE:
                raise ApiError(404, "no finished task with that number")
            if not app.brain_ok:
                raise ApiError(409, "Chronos isn't connected to Claude right now")
            app._from_thread("task_again", tid)
            return {"starting": tid}
        if path == "/api/moves/undo":
            mid = int(data.get("id", 0))
            if mid < 1:
                raise ApiError(400, "which move?")
            try:
                said = files.undo(mid)
            except files.FilesError as e:
                raise ApiError(409, str(e))
            activity.record("files", event="put back", id=mid, result=said, by="app")
            return {"said": said}
        if path == "/api/memory/file":
            p = vault_path(self.vault, data.get("path", ""))
            text = str(data.get("text", ""))
            if len(text) > 2_000_000:
                raise ApiError(400, "too large")
            if p.exists() and data.get("mtime") and abs(p.stat().st_mtime - float(data["mtime"])) > 0.001:
                raise ApiError(409, "the note changed since you opened it; reload it first")
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp, was = p.with_suffix(".md.tmp"), earlier.text_of(p)
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, p)
            earlier.keep(self.vault, p, was, "you")
            activity.record("memory_edit", path=str(data.get("path")), by="app")
            return {"saved": data.get("path"), "mtime": p.stat().st_mtime}
        if path.startswith("/api/memory/forg"):
            return self._forget(path, data)
        if path == "/api/memory/confirm":
            p, what = vault_path(self.vault, data.get("note", "")), str(data.get("what", ""))
            if what not in ("unsure", "over") or not str(data.get("text", "")).strip() or not p.exists():
                raise ApiError(400, "which line?")
            if not review.confirm(self.vault, p.relative_to(self.vault.resolve()).as_posix(), str(data["text"]), what):
                raise ApiError(409, "the note has changed since; reload the page")
            activity.record("memory", event="confirmed", note=str(data["note"]), by="app")
            return {"confirmed": True}
        if path == "/api/approvals/drop":
            key = str(data.get("key", ""))
            if not app.approvals.drop(key):
                raise ApiError(404, "that isn't remembered any more")
            activity.record("permission_mode", mode="forgot approvals", by="app", count=1, what=approvals.describe(key))
            return {"dropped": key}
        if path == "/api/memory/reindex":
            r = self.index.rebuild()
            return dict(r, **self.index.stats())
        if path == "/api/settings":
            key = str(data.get("key", ""))
            value = coerce(key, data.get("value"))
            return {"key": key, "value": value, "applied": "live" if self._change(key, value) else "restart"}
        if path == "/api/voice/words":           # hear how the ones you've taught it sound
            taught = [w for w, said in map(words.split, words.lines()) if said][:12]
            if not taught:
                raise ApiError(400, "write how one sounds first, like Siobhan = shi-vawn")
            app.mouth.stop()
            app.mouth.say(", ".join(taught) + ".", to="pc")
            return {"saying": len(taught)}
        if path == "/api/voice/try":
            voice = coerce("voice", data.get("voice"))
            if not self._set_voice(voice):
                raise ApiError(409, "the voice engine isn't ready yet")
            app.mouth.stop()
            app.mouth.say(TRY_LINE)
            return {"trying": voice}
        raise ApiError(404, "not found")

    # ---- backups (backup.py) --------------------------------------------------------------
    def _change(self, key: str, value) -> bool:
        """Keep a setting (already checked). Whether it works from now on, or after a restart."""
        if key == "words":
            words.keep(value)
            return True
        save_key(key, value)
        self.app.cfg[key] = value
        return self._apply(key, value)

    def _stores(self) -> tuple:
        return self.app.store, self.app.routines, self.app.lists

    def _backup_look(self, name: str) -> dict:
        app, now = self.app, self.app.now()
        try:
            b = backup.find(name, str(app.cfg.get("backup_dir") or ""))
            p = backup.compare(b, self.vault, self._stores(), now, app.cfg)
        except backup.BackupError as e:
            raise ApiError(404, str(e))
        days = [f"{datetime.fromisoformat(d):%d %B %Y}".lstrip("0") for d, _ in p.days]
        return {**backup.shown(b, "", now), "parts": [
            {"key": "memory", "label": backup.PARTS["memory"], "items": [{"id": n, "text": n.removesuffix(".md"), "how": h} for n, h in p.notes]},
            {"key": "day", "label": backup.PARTS["day"], "items": [{"text": said} for _, _, said in p.things]},
            {"key": "talk", "label": backup.PARTS["talk"], "items": [{"text": d} for d in days]},
            {"key": "settings", "label": backup.PARTS["settings"],
             "items": [{"text": SETTINGS[k][2] if k in SETTINGS else k} for k in p.settings] + [{"text": n} for n in p.who]}]}

    def _backups_post(self, path: str, data: dict) -> dict:
        app, folder = self.app, str(self.app.cfg.get("backup_dir") or "")
        try:
            if path == "/api/backups/make":
                said = backup.now_please(self.vault, folder, app.now())
                activity.record("backup", event="made", by="app")
                return {"said": said}
            if path == "/api/backups/open":
                backup.FOLDER.mkdir(parents=True, exist_ok=True)
                os.startfile(str(backup.FOLDER))                # noqa: S606 (our own folder)
                return {}
            if path == "/api/backups/put_back":
                only = data.get("only")
                out = backup.put_back(backup.find(str(data.get("name", "")), folder), data.get("parts") or [], vault=self.vault,
                                      stores=self._stores(), now=app.now(), cfg=app.cfg,
                                      only=[str(x) for x in only] if isinstance(only, list) else None)
                later = [k for k, v in out["settings"].items() if not self._change(k, v)] if out["settings"] else []
                app.on_put_back(out)
                return {"said": out["said"], "restart": bool(later) or out["who"]}
        except backup.BackupError as e:
            raise ApiError(409, str(e))
        except AttributeError:
            raise ApiError(409, f"the folder is {backup.FOLDER}")          # not Windows
        raise ApiError(404, "not found")

    # ---- forgetting (forget.py) ---------------------------------------------------------
    def _forget(self, path: str, data: dict) -> dict:
        """You clicked it, having seen exactly what goes: that's the yes."""
        app, rid = self.app, str(data.get("id", ""))
        try:
            if path == "/api/memory/forget":
                ti = {"find": data.get("find"), "items": data.get("items") or []} if data.get("find") else forget.pick(
                    self.index, str(data.get("kind", "")), str(data.get("ref", "")), text=str(data.get("text", "")),
                    t=float(data.get("t") or 0))
                done = forget.forget(self.index, ti, tasks=app.tasks.store, by="app")
                app.on_forgot(done)
                return {"said": done.said, "id": done.id, "n": done.n}
            if path == "/api/memory/forgotten/back":
                return {"said": forget.put_back(self.index, rid, tasks=app.tasks.store)}
            if path == "/api/memory/forgotten/erase":
                return {"said": forget.erase(rid)}
        except forget.ForgetError as e:
            raise ApiError(409, str(e))
        raise ApiError(404, "not found")

    # ---- heads-ups (watch.py) ----------------------------------------------------------
    def _watch(self) -> dict:
        """A calendar's address is a key to it, so only the site's name is ever shown."""
        app, now = self.app, self.app.now()
        on, p, d = bool(app.cfg.get("heads_ups", True)), app.heads.prefs(), app.heads.data()
        until = watch.quiet_until(p, now)
        feeds = []
        for f in d["feeds"]:
            ahead = sorted((e for g, e in app.heads.events(app.tz, d) if g is f and e.end > now), key=lambda e: e.start)
            feeds.append({"id": f["id"], "name": f["name"], "others": bool(f.get("others")), "ok": f.get("ok"),
                          "error": f.get("error") or "", "site": urlsplit(f["url"]).hostname or "", "n": len(ahead),
                          "next": f"{ahead[0].title}, {clock.spoken_when(ahead[0].start, now)}" if ahead else ""})
        return {"on": on, "prefs": p, "topics": [{"key": k, "label": v, "on": k not in p["muted"],
                                                  "pc": k in watch.PC} for k, v in watch.TOPICS.items()],
                "pages": [{"id": x["id"], "name": x["name"], "url": x["url"], "site": urlsplit(x["url"]).hostname.removeprefix("www."),
                           "until": pages.waits_for(x), "ok": app.watcher.page_read.get(x["id"]) or x.get("ok"), "error": x.get("error") or ""}
                          for x in app.web.all()],
                "feeds": feeds, "notices": app.heads.listed(now, on),
                "quiet_until": clock.spoken_when(until, now) if until else ""}

    def _watch_post(self, path: str, data: dict) -> dict:
        app = self.app
        try:
            if path == "/api/watch/calendar":
                f = app.heads.add_feed(str(data.get("url") or ""), str(data.get("name") or ""), bool(data.get("others")), app.now())
                activity.record("heads_up", event="calendar added", what=f["name"], site=urlsplit(f["url"]).hostname, by="app")
                return {"id": f["id"], "name": f["name"],
                        "n": sum(g["id"] == f["id"] and e.end > app.now() for g, e in app.heads.events(app.tz))}
            if path == "/api/watch/calendar/remove":
                f = app.heads.remove_feed(int(data.get("id", 0)))
                if f is None:
                    raise ApiError(404, "no such calendar")
                activity.record("heads_up", event="calendar removed", what=f["name"], by="app")
                return {"removed": f["id"]}
            if path == "/api/watch/page/remove":
                p = app.web.remove(int(data.get("id", 0)))
                if p is None:
                    raise ApiError(404, "that page isn't being watched")
                activity.record("heads_up", event="page removed", what=p["name"], by="app")
                return {"removed": p["id"]}
            if path == "/api/watch/check":
                app.watcher.soon()
                return {"checking": True}
            if path == "/api/watch/set":
                new = {k: v for k, v in data.items() if k in watch.PREFS}
                p = app.heads.set(**new)
                what = {"quiet_from": "quiet hours", "quiet_to": "quiet hours", "limit": "the daily limit",
                        "muted": "what it brings up", "snooze": "left alone for now"}
                activity.record("heads_up", event="changed", what=", ".join(sorted({what[k] for k in new})), by="app")
                return {"prefs": p}
        except (calendars.CalendarError, ValueError, TypeError) as e:
            raise ApiError(400, str(e))
        raise ApiError(404, "not found")

    # ---- the phone ------------------------------------------------------------------
    def _phone_url(self) -> str:
        host = self.app.cfg.get("phone_host") or ""
        return f"https://{host}/m/" if host else f"http://127.0.0.1:{self.app.server.port}/m/"

    def _phone(self) -> dict:
        app = self.app
        ts = tailscale.status()
        port = app.server.port
        serving = tailscale.serving(port) if ts["running"] else None
        return {"tailscale": ts, "serving": serving, "host": app.cfg.get("phone_host") or "",
                "url": self._phone_url(), "download": tailscale.DOWNLOAD,
                "devices": [app.devices.public(d) for d in app.devices.all()],
                "pairing": app.devices.pairing(), "on_phone": app._on_phone()}

    def _phone_post(self, path: str, data: dict) -> dict:
        app = self.app
        if path == "/api/phone/setup":
            r = tailscale.serve(app.server.port)
            if r.get("ok"):
                save_key("phone_host", r["host"])
                app.cfg["phone_host"] = r["host"]
                activity.record("phone", event="access on", host=r["host"], by="app")
            return r
        if path == "/api/phone/off":
            r = tailscale.stop_serving(app.server.port)
            save_key("phone_host", "")
            app.cfg["phone_host"] = ""
            activity.record("phone", event="access off", by="app")
            return r
        if path == "/api/phone/pair":
            code = app.devices.start_pairing()
            url = f"{self._phone_url()}#pair={code}"
            activity.record("phone", event="pairing code made", by="app")
            return {"code": code, "url": url, "qr": qr.svg(url, module=6), "expires_in": 600,
                    "remote": bool(app.cfg.get("phone_host"))}
        if path == "/api/phone/pair/cancel":
            app.devices.cancel_pairing()
            return {"ok": True}
        if path == "/api/phone/remove":
            dev_id = int(data.get("id", 0))
            if not app.devices.remove(dev_id):
                raise ApiError(404, "no such phone")
            activity.record("phone", event="unpaired", id=dev_id, by="app")
            return {"removed": dev_id}
        if path == "/api/phone/test":
            dev_id = int(data.get("id", 0))
            dev = next((d for d in app.devices.all() if d["id"] == dev_id), None)
            if dev is None or not dev.get("push"):
                raise ApiError(409, "that phone hasn't switched notifications on")
            app.notify("test", app.name, "Notifications from your PC work.", only=dev_id)
            return {"sent": dev_id}
        raise ApiError(404, "not found")

    # ---- helpers -----------------------------------------------------------------
    def _apply(self, key, value) -> bool:
        app = self.app
        if key == "voice":
            return self._set_voice(value)
        if key == "speed":
            eng = app.mouth.engine
            if eng is not None and hasattr(eng, "speed"):
                eng.speed = float(value)
                return True
            return False
        if key == "mic_mode":
            if app.ears is None or app.loop is None:
                return False
            app.loop.call_soon_threadsafe(app.set_mic_mode, value)
            return True
        if key == "keep_history_days":
            app._tidied = 0.0            # at the next quiet moment, not half a day from now
            return True
        if key in ("talk_over", "search_by_meaning", "thinking_tick", "checkpoint_idle_minutes", "tasks", "routines", "follow_ups", "away_detection",
                   "computer_control", "screen_access", "heads_ups", "day_start", "backup_dir", "draw_to_ask", "tap_to_type", "dictate",
                   "listen_for_answers"):
            return True                  # read fresh from cfg each time
        return False

    def _set_voice(self, voice: str) -> bool:
        eng = self.app.mouth.engine
        if eng is None or getattr(eng, "name", "") != "kokoro":
            return False
        if getattr(eng.pipe, "lang_code", voice[0]) != voice[0]:
            return False                 # other accent: needs a restart
        eng.voice = voice
        return True

    def _reminder(self, r):
        d = {k: v for k, v in vars(r).items() if isinstance(v, (str, int, float, bool, type(None)))}
        try:
            due = r.due_dt.astimezone(self.app.tz)
            d["due_local"] = f"{due:%A}, {due:%B} {due.day}"
            d["due_edit"] = due.strftime("%Y-%m-%dT%H:%M")
            d["when"], d["at"] = clock.spoken_when(due, self.app.now()), due.timestamp()
            if r.wait_for:
                d["when"], d["due_local"] = waiting.words(r, self.app.now()), f"or {due:%a} {due.day} {due:%b}, if that hasn't happened"
            d["repeats"] = routines.describe_repeat(r.repeat) if r.repeat else ""
        except Exception:
            pass
        return d

    def _routine(self, r: routines.Routine) -> dict:
        d = r.public()
        now = self.app.now()
        d["trigger_words"] = routines.describe_trigger(r, self.app.tz, now)
        d["mode"] = "with you" if r.attended else "on its own"
        d["does"] = routines.TEMPLATES[r.template][0] if r.template in routines.TEMPLATES else ""
        if r.at_dt:
            d["next_local"] = clock.spoken_when(r.at_dt.astimezone(self.app.tz), now)
        return d

    def _tree(self):
        root = self.vault.resolve()
        notes = []
        if root.exists():
            for p in sorted(root.rglob("*.md")):
                if any(part.startswith(".") for part in p.relative_to(root).parts):
                    continue
                st = p.stat()
                notes.append({"path": p.relative_to(root).as_posix(), "size": st.st_size, "mtime": st.st_mtime})
        return notes

    def _voices(self):
        lab = []
        try:
            lab = json.loads((STATE_DIR / "voicelab" / "results.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        eng = self.app.mouth.engine
        current = getattr(eng, "voice", None) or self.app.cfg.get("voice")
        return {"names": {v: voice_name(v) for v in {*KOKORO_UK, current, *(r.get("voice") for r in lab)} if v}, "current": current, "saved": self.app.cfg.get("voice"), "speed": self.app.cfg.get("speed"),
                "engine": getattr(eng, "name", None), "kokoro": KOKORO_UK,
                "lab": [r for r in lab if not r.get("error")], "lab_page": (STATE_DIR / "voicelab" / "audition.html").exists()}

    def _version(self) -> str:
        if self._running is None:            # the version this engine started as, asked once
            self._running = update.version()[:7]
        return self._running

    def _talk_over(self) -> str:
        """Can you interrupt by talking? "" (the microphone isn't always on),
        "off", "learning" (it can't tell its own voice from yours yet), "sure"."""
        h = self.app.hands_free
        if h is None:
            return ""
        return h.state if self.app.cfg.get("talk_over", True) else "off"

    def _health(self):
        app = self.app
        eng = app.mouth.engine
        h = {"uptime_s": round(time.time() - STARTED), "pid": os.getpid(),
             "desktop": bool(os.environ.get("CHRONOS_DESKTOP")),
             "voice": {"engine": getattr(eng, "name", None), "voice": getattr(eng, "voice", None),
                       "device": getattr(eng, "device", None)},
             "ears": {"mode": app.mic_mode, "talk_over": self._talk_over(), "model": app.cfg.get("stt_model"),
                      "device": getattr(app.ears, "device_desc", None) if app.ears else None},
             "brain": {"model": app.cfg.get("model"), "effort": app.cfg.get("effort"), "ok": app.brain_ok},
             "plan": {plan.NAMES[k]: v for k, v in plan.now_used().items()},
             "permissions": app.cfg.get("permission_mode", "ask"),
             "reminders": len(app.store.all()), "routines": len(app.routines.all())}
        rec = update.record()
        h["update"] = {"version": self._version(), "status": rec.get("status") or "", "why": rec.get("why") or "",
                       "checked": rec.get("checked"), "on": bool(app.cfg.get("auto_update", True)),
                       "held": rec.get("held"), "way": update.in_the_way(rec), "kept": "" if rec.get("settled") else rec.get("kept") or "",
                       "together": bool(rec.get("together")),
                       "reopen": rec.get("status") == "trying" and bool(rec.get("shell")) and str(rec.get("to"))[:7] == self._version()}
        try:
            b = backup.page(str(app.cfg.get("backup_dir") or ""), app.now())
            h["backup"] = {**{k: b[k] for k in ("folder", "trouble")}, "kept": len(b["backups"]), "newest": (b["backups"] or [None])[0]}
        except Exception as e:
            h["backup"] = {"trouble": type(e).__name__, "kept": 0, "newest": None, "folder": ""}
        try:
            h["memory"] = self.index.stats()
        except Exception as e:
            h["memory"] = {"error": str(e)[:200]}
        try:
            torch = sys.modules.get("torch")        # there if the voice uses it: loading it takes seconds, and graphics memory
            if torch and torch.cuda.is_available():
                free, total = torch.cuda.mem_get_info()
                h["gpu"] = {"name": torch.cuda.get_device_name(0), "used_mb": round((total - free) / 2**20),
                            "total_mb": round(total / 2**20),
                            "chronos_mb": round(torch.cuda.memory_reserved() / 2**20)}
        except Exception:
            pass
        try:
            lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-400:]
            h["recent_problems"] = [l for l in lines if any(w in l.lower() for w in ("error", "failed", "traceback"))][-8:]
        except OSError:
            h["recent_problems"] = []
        return h
