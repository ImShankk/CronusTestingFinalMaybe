"""Chronos's voice line: the loop that ties ears, brain, mouth and face.

  hold the talk key -> local transcription -> the warm Claude session
  streams its reply -> each sentence goes to the mouth as it completes,
  while the face shows listening / thinking / speaking.

Typing in the terminal or in the face is a first-class turn too. Pressing
the talk key while Chronos speaks cuts it off and listens. Reminders are
spoken when they come due. Anything that would change the world is asked
out loud first, and only an exact yes (or a click on the face) approves.

When the line is quiet, Chronos works on its own: memory checkpoints, and
routines (routines.py) on their schedule or when a file lands. Their results
and Chronos's follow-ups wait until you're at the computer (presence.py).

The phone app (phone.py) is another way in: what's asked on the phone is
answered on the phone, in the same voice. Reminders, follow-ups and routine
results go wherever you are: the PC if you're at it, the phone if its app is
open, otherwise a notification on the phone (if you've switched those on).
"""
from __future__ import annotations

import asyncio
import os
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime

from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

from chronos import (activity, approvals, checkpoint, clock, console, gate, history, phone, presence, risk, routines,
                     webpush, window)
from chronos import tools as chronos_tools
from chronos.brain import Brain, saved_session
from chronos.bus import Bus
from chronos.config import STATE_DIR, save_key
from chronos.log import log, say
from chronos.mouth import SYNTH_LOCK, Mouth
from chronos.reminders import FOLLOW_UP, ReminderStore
from chronos.server import FaceServer

PERMISSION_TIMEOUT_S = 90
ATTENTIVE_S = 20        # wake mode: how long after a reply follow-ups need no name
GRACE_S = 1.2           # silence mid-reply before the face says "thinking"


class SpokenCaption:
    """One reply's caption, grown as each sentence becomes AUDIBLE, so the
    words on screen follow the voice instead of racing ahead of it."""

    def __init__(self, bus):
        self.bus = bus
        self.seq = None
        self.parts: list[str] = []
        self._lock = threading.Lock()

    def heard(self, text: str) -> None:
        with self._lock:
            self.parts.append(text)
            if self.seq is None:
                self.seq = self.bus.caption("chronos", text)
            else:
                self.bus.update_caption(self.seq, " ".join(self.parts), final=True)

TOOL_LABELS = {
    "WebSearch": "searching the web", "WebFetch": "reading a web page",
    "Read": "reading", "Grep": "searching files", "Glob": "looking through files",
    "Write": "writing", "Edit": "editing", "MultiEdit": "editing",
    "Bash": "running a command", "PowerShell": "running a command",
    "Task": "sending a helper", "Agent": "sending a helper",
    "TodoWrite": "planning", "mcp__chronos__set_reminder": "setting a reminder",
    "mcp__chronos__list_reminders": "checking reminders",
    "mcp__chronos__cancel_reminder": "cancelling a reminder",
    "mcp__chronos__show_on_screen": "putting it on screen",
    "mcp__chronos__current_time": "checking the time",
    "mcp__chronos__memory_search": "searching memory",
    "mcp__chronos__list_windows": "checking your windows",
    "mcp__chronos__window": "arranging windows",
    "mcp__chronos__open_app": "opening an app",
    "mcp__chronos__open": "opening it",
    "mcp__chronos__media": "pressing a media key",
    "mcp__chronos__look_at_screen": "looking at your screen",
    "mcp__chronos__type_text": "typing",
    "mcp__chronos__press_keys": "pressing keys",
    "mcp__chronos__click": "clicking",
    "mcp__chronos__create_routine": "setting up a routine",
    "mcp__chronos__list_routines": "checking routines",
    "mcp__chronos__pause_routine": "pausing a routine",
    "mcp__chronos__cancel_routine": "cancelling a routine",
    "mcp__chronos__run_routine": "running a routine",
}

# Chronos tools each Settings switch turns off (the tool refuses too; this
# just saves asking for something that would be refused).
SWITCHED = {"mcp__chronos__look_at_screen": "screen_access"}
SWITCHED.update({f"mcp__chronos__{n}": "computer_control" for n in
                 ("list_windows", "window", "open_app", "open", "media", "type_text", "press_keys", "click")})


def tool_label(name: str) -> str:
    if name in TOOL_LABELS:
        return TOOL_LABELS[name]
    if name.startswith("mcp__claude-in-chrome__"):
        return "working in your browser"
    if name.startswith("mcp__"):
        return "using " + name.split("__")[-1].replace("_", " ")
    return "working"


def claude_logged_in() -> bool | None:
    """Ask the CLI the SDK will use whether it's signed in. None = unknown."""
    try:
        import json
        import os

        import claude_agent_sdk
        exe = os.path.join(os.path.dirname(claude_agent_sdk.__file__), "_bundled",
                           "claude.exe" if sys.platform == "win32" else "claude")
        if not os.path.exists(exe):
            return None
        out = subprocess.run([exe, "auth", "status"], capture_output=True, text=True,
                             timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return bool(json.loads(out.stdout or "{}").get("loggedIn"))
    except Exception:
        return None


class Chronos:
    def __init__(self, cfg: dict, *, text_only: bool = False, mute: bool = False,
                 open_browser: bool | None = None, app_window: bool = False):
        self.cfg = cfg
        self.name = cfg.get("name") or "Chronos"
        self.tz = clock.zone(cfg.get("timezone"))
        self.text_only = text_only
        self.auto = cfg.get("permission_mode") == "auto"
        self.mic_mode = "off" if text_only else (cfg.get("mic_mode") or "ptt")
        self.open_browser = cfg.get("open_browser", True) if open_browser is None else open_browser
        self.bus = Bus(info={"name": self.name, "user": cfg.get("user_name") or "",
                             "tz": cfg.get("timezone") or "", "model": cfg.get("model"),
                             "effort": cfg.get("effort") or "", "mic": self.mic_mode,
                             "ptt_key": cfg.get("ptt_key", ""),
                             "permissions": "auto" if self.auto else "ask"})
        pc_mouth = Mouth(cfg, self.bus, mute=mute)
        self.phone_voice = phone.PhoneVoice(self.bus, engine=lambda: pc_mouth.engine, lock=SYNTH_LOCK)
        self.mouth = phone.VoiceRouter(pc_mouth, self.phone_voice)
        self.mouth.on_drained = self._after_speech
        from chronos import computer
        computer.ON_LOOK = self.bus.looked          # every screen picture lights the face's sign
        self.ears = None
        if not text_only:
            from chronos.ears import Ears
            self.ears = Ears(cfg, self.bus)
        self.store = ReminderStore(STATE_DIR / "reminders.json")
        self.routines = routines.RoutineStore(STATE_DIR / "routines.json")
        self.routine: routines.Routine | None = None    # the unattended routine running now
        self._queue: list[dict] = []                     # routine runs waiting for Chronos to be free
        self._job: dict | None = None                    # the routine run in progress
        self._folder_sizes: dict[int, dict[str, int]] = {}
        self._folder_last: dict[int, float] = {}
        self._folder_scan_at = 0.0
        self.brain = Brain(cfg, can_use_tool=self._gate)
        self.brain_ok = False
        self.server = FaceServer(self.bus, int(cfg.get("face_port") or 8790), self._from_thread)
        from chronos.api import DesktopApi
        self.server.api = DesktopApi(self)
        self.devices = phone.Devices(STATE_DIR / "phone.json")
        self.approvals = approvals.Approvals(STATE_DIR / "approvals.json")
        dropped = self.approvals.tidy()
        if dropped:
            log(f"[perm] dropped {dropped} remembered approval(s) that covered too much; I'll ask again")
        self._ask_lock = None
        self.push_keys = webpush.Keys(STATE_DIR / "push_key.pem")
        self.server.phone = phone.PhoneApi(self)
        self.server.phone_host = lambda: self.cfg.get("phone_host") or ""
        self.phone_seen = 0.0           # the phone app's last request (monotonic)
        self.phone_visible = False      # its screen is showing Chronos
        self.phone_device = None        # which paired phone asked last
        self.last_push: dict = {}       # the push service's answer to the last notification
        self.last_via = "pc"            # where the last thing said came from
        self._phone_ears = None
        self.turn: asyncio.Task | None = None
        self.pending: dict | None = None
        self.pending_heard = False      # the last answer came from the always-on microphone
        self.confirm: tuple[str, float] | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.inbox: asyncio.Queue | None = None
        self.stopping = threading.Event()
        self._mic_gen = 0
        self.key = None
        self.app_window = app_window
        self.attentive_until = 0.0      # wake mode: follow-ups need no name until then
        self.background = False         # a silent turn (checkpoint or routine) is running
        self.last_activity = time.monotonic()
        self._ckpt_retry_at = 0.0

    # ---- plumbing --------------------------------------------------------------
    def _from_thread(self, *item) -> None:
        """Any thread (face server, key, mic, stdin) hands work to the loop."""
        if self.loop and self.inbox is not None and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.inbox.put_nowait, item)

    def _turn_running(self) -> bool:
        return self.turn is not None and not self.turn.done()

    def _foreground(self) -> bool:
        """A turn the person is waiting on (not a silent checkpoint)."""
        return self._turn_running() and not self.background

    def _after_speech(self) -> None:
        """Called by the mouth (play thread) when it falls silent."""
        if self.pending:
            self.bus.set_state("listening")
        elif self._foreground():
            # A breath between sentences isn't thinking. Only if the silence
            # lasts (a tool is running, the model is mulling) does the face
            # turn amber and the clock start ticking.
            if self.loop and not self.loop.is_closed():
                self.loop.call_soon_threadsafe(
                    lambda: self.loop.call_later(GRACE_S, self._still_silent))
        else:
            self.bus.set_state("idle")
        self.attentive_until = time.monotonic() + ATTENTIVE_S   # a reply invites a follow-up

    def _still_silent(self) -> None:
        if self.mouth.speaking or self.pending:
            return
        if self._foreground():
            self.bus.set_state("thinking")
            self.mouth.set_ticking(True)
        else:
            self.bus.set_state("idle")

    def speak(self, text: str, caption: bool = True, to: str | None = None) -> None:
        if caption:
            self.bus.caption("chronos", text)
            say(f"[{self.name.lower()}] {text}")
        self.mouth.say(text, to=to)

    def now(self):
        return clock.now(self.tz)

    # ---- the spoken permission gate ------------------------------------------------
    async def _gate(self, tool, tool_input, ctx):
        tool_input = tool_input or {}
        r = risk.classify(tool, tool_input, vault_dir=self.cfg["vault_dir"], trail=getattr(self.brain, "trail", None))
        verdict = risk.decide(r, auto=self.auto, background=self.background)
        # an unattended routine approved to read connected accounts may do
        # that one thing; nothing else is ever widened
        granted = verdict == "deny" and self.background and routines.granted(self.routine, r)
        if granted:
            verdict = "allow"
        what, detail = gate.describe(tool, tool_input)
        detail = activity.redact(detail)
        entry = dict(tool=tool, tier=r.tier, reason=r.reason, what=what, detail=detail)
        switch = SWITCHED.get(tool)
        if switch and not self.cfg.get(switch, True):
            log(f"[perm] refused, {switch} is off: {what}")
            activity.record("permission", decision="refused", by="settings", **entry)
            return PermissionResultDeny(
                message=f"The person has switched this off in Chronos's Settings ({switch}). "
                        f"Don't try another way; tell them it's off.", interrupt=False)
        key = approvals.kind(tool, tool_input, r)
        if verdict == "ask" and self.approvals.has(key):
            # you said yes to this kind of thing before
            log(f"[perm] {r.tier} risk, allowed: approved before ({key}): {what}")
            activity.record("permission", decision="allowed", by="remembered", **entry)
            return PermissionResultAllow()
        if verdict == "allow":
            by = "routine" if granted else "rule" if r.tier == risk.LOW else "mode"
            log(f"[perm] {r.tier} risk, allowed by {by}: {what} | {detail[:300]}")
            activity.record("permission", decision="allowed", by=by, **entry)
            return PermissionResultAllow()
        if verdict == "deny":
            log(f"[perm] {r.tier} risk, refused in background work: {what}")
            activity.record("permission", decision="refused", by="background", **entry)
            if tool == "WebFetch":
                return PermissionResultDeny(
                    message="With nobody here to ask, only pages from your web search results can be opened. "
                            "Search for it and open a result exactly as listed, or go without it.", interrupt=False)
            if self.routine is not None:
                return PermissionResultDeny(
                    message="This routine is running on its own with nobody here to approve that, so it "
                            "wasn't done. Don't try another way: end your reply with it as a question "
                            "(what you'd like to do and why), and it can be approved later.", interrupt=False)
            return PermissionResultDeny(
                message="This is a background memory checkpoint with nobody here to ask, so only "
                        "memory writes and reads are allowed. Skip this step.", interrupt=False)
        # one question at a time: Chronos often reaches for the same thing twice
        # at once (two emails read side by side), and once you've said yes to
        # the first, the second shouldn't ask
        if self._ask_lock is None:
            self._ask_lock = asyncio.Lock()
        async with self._ask_lock:
            if self.approvals.has(key):
                log(f"[perm] {r.tier} risk, allowed: approved just now ({key}): {what}")
                activity.record("permission", decision="allowed", by="remembered", **entry)
                return PermissionResultAllow()
            return await self._ask(r, what, detail, entry, key)

    async def _ask(self, r, what, detail, entry, key):
        log(f"[perm] {r.tier} risk ({r.reason}), asking: {what} | {detail[:400]}")
        pid = secrets.token_hex(4)
        self.pending = {"id": pid, "fut": self.loop.create_future(),
                        "asked_at": time.monotonic(), "what": what, "tier": r.tier}
        listening = self.mic_mode in ("open", "wake") and self.mouth.target == "pc"
        yes_words = f"{self.name}, yes"
        self.bus.set_pending(pid, what, detail, tier=r.tier, reason=r.reason)
        self.mouth.set_ticking(False)
        self.speak(gate.ask_line(what, r, say=yes_words if listening else "")
                   + (" A yes covers next time too." if key else ""))
        if self.mouth.target == "phone" and not self._on_phone():
            self.notify("ask", f"{self.name} needs a yes", f"Okay to {what}?", tag="ask")
        answer, approved = None, False
        self.pending_heard = False
        try:
            deadline = self.loop.time() + PERMISSION_TIMEOUT_S
            while True:
                remaining = deadline - self.loop.time()
                if remaining <= 0:
                    self.speak("No answer, so I didn't do it.")
                    activity.record("permission", decision="timed out", by="nobody", **entry)
                    return PermissionResultDeny(message="No answer within the timeout; not approved.")
                try:
                    answer = await asyncio.wait_for(asyncio.shield(self.pending["fut"]), remaining)
                except asyncio.TimeoutError:
                    continue
                if isinstance(answer, bool):           # a click on the face
                    approved = answer
                    break
                if answer == "\x00interrupt":
                    activity.record("permission", decision="interrupted", by="you", **entry)
                    return PermissionResultDeny(message="Interrupted by the user.", interrupt=False)
                if gate.wants_details(answer):
                    self.bus.card(f"Chronos wants to {what}", detail)
                    self.speak(f"It's on screen. Say \u201c{yes_words}\u201d to allow it."
                               if listening and r.tier == risk.HIGH else "It's on screen. Okay?")
                    self.pending["fut"] = self.loop.create_future()
                    self.pending["asked_at"] = time.monotonic()
                    deadline = self.loop.time() + PERMISSION_TIMEOUT_S
                    continue
                approved = gate.is_yes(answer)
                break
        finally:
            self.pending = None
            self.bus.clear_pending()
        self.bus.set_state("thinking")
        self.mouth.set_ticking(True)
        by = ("click" if isinstance(answer, bool) else "voice") + (" on the phone" if self.last_via == "phone" else "")
        activity.record("permission", decision="approved" if approved else "denied", by=by,
                        answer=answer if isinstance(answer, str) else None,
                        mic="always on" if self.pending_heard else None, **entry)
        if approved:
            log("[perm] approved" + (f"; remembered ({key})" if key else ""))
            self.approvals.add(key, what)
            return PermissionResultAllow()
        log(f"[perm] denied: {answer!r}")
        who = self.cfg.get("user_name") or "The user"
        reason = (f'Not approved. {who} said: "{answer[:400]}"' if isinstance(answer, str)
                  else "Not approved (declined on the face).")
        return PermissionResultDeny(message=reason, interrupt=False)

    def _overheard(self, text: str) -> None:
        """Something the always-on microphone picked up while a question is
        waiting. The room isn't the person: only a clear answer counts."""
        p = self.pending
        verdict, words = gate.judge_overheard(text, p["tier"], self.name)
        if verdict == "ignore":
            log("[perm] heard talk that isn't an answer; still waiting")
            return
        if verdict == "unclear":
            log("[perm] heard a yes that wasn't clearly meant for this; still waiting")
            if not p.get("hinted"):
                p["hinted"] = True
                self.speak(f"If that was for me, say \u201c{self.name}, yes\u201d.")
            return
        self.bus.caption("you", text)
        say(f"[you] {text}")
        self.last_activity = time.monotonic()
        self.pending_heard = True
        self._answer_pending({"yes": "yes", "no": words, "details": "details"}[verdict])

    def _answer_pending(self, value) -> bool:
        p = self.pending
        if p and not p["fut"].done():
            p["fut"].set_result(value)
            return True
        return False

    # ---- turns -------------------------------------------------------------------
    async def cancel_turn(self) -> None:
        self._answer_pending("\x00interrupt")
        if self._turn_running():
            self.turn.cancel()
            try:
                await self.turn
            except (asyncio.CancelledError, Exception):
                pass
        self.mouth.stop()
        self.mouth.set_ticking(False)
        if self.brain_ok:
            await self.brain.reset()

    async def run_turn(self, text: str, shown: str | None = None, source: str = "") -> bool:
        """One spoken turn. `shown` is what the history records as the
        person's side (a routine's name instead of its whole prompt)."""
        self.bus.set_state("thinking", activity="")
        self.mouth.set_ticking(True)
        stamped = f"{clock.stamp(self.now())} {text}"
        spoken: list[str] = []
        tools: list[str] = []
        cap = SpokenCaption(self.bus)
        t0 = time.time()
        finished = False
        # the tools (in this process) see where this was asked from, so a
        # reminder set on the phone rings on the phone
        dev = self.phone_device if source == "phone" else None
        chronos_tools.ORIGIN = ({"via": "phone", "device": dev, "push": self._can_notify()}
                                if source == "phone" else {"via": "pc"})
        try:
            async for kind, val in self.brain.ask(stamped):
                if kind == "say":
                    if not spoken:
                        log(f"[turn] first sentence after {time.time() - t0:.1f}s")
                    spoken.append(val)
                    self.bus.set_activity("")
                    self.mouth.set_ticking(False)
                    # every sentence goes straight to the mouth; it renders the
                    # next one while this one plays
                    self.mouth.say(val, on_start=lambda v=val: cap.heard(v))
                elif kind == "tool":
                    self.bus.set_activity(tool_label(str(val)))
                    log(f"[tool] {val}")
                    tools.append(str(val)[:200])
                    self.mouth.set_ticking(True)
                elif kind == "error":
                    self.report_error(str(val))
            if spoken:
                say(f"[{self.name.lower()}] {' '.join(spoken)}")
                if source == "phone" and not self._on_phone():
                    self.notify("reply", self.name, " ".join(spoken), tag="reply")
            finished = True
        finally:
            chronos_tools.ORIGIN = {}
            history.record(shown or text, " ".join(spoken), tools, interrupted=not finished, source=source)
            self.last_activity = time.monotonic()
            self.mouth.set_ticking(False)
            self.bus.set_activity("")
            if not self.mouth.speaking and not self.pending:
                self.bus.set_state("idle")
        return finished

    # ---- memory checkpoints (silent background turns) ------------------------------
    async def _silent(self, prompt: str, label: str, tag: str) -> tuple[bool, str, str]:
        """One silent turn: nothing spoken, nothing captioned, nothing added
        to the conversation history. Returns (ok, what it said, error)."""
        self.bus.set_activity(label)
        said, ok, err = [], False, ""
        try:
            async for kind, val in self.brain.ask(f"{clock.stamp(self.now())} {prompt}"):
                if kind == "say":
                    said.append(val)
                elif kind == "tool":
                    log(f"[{tag}] tool {val}")
                elif kind == "error":
                    err = str(val)[:300]
                elif kind == "done":
                    ok = not err and not getattr(val, "is_error", False)
        finally:
            self.bus.set_activity("")
        return ok, " ".join(said), err

    async def run_background(self, prompt: str, upto: float, n: int) -> bool:
        """A memory checkpoint. The gate refuses anything but memory."""
        self.background = True
        t0 = time.time()
        log(f"[checkpoint] recording {n} turn{'s' if n != 1 else ''}")
        try:
            ok, summary, err = await self._silent(prompt, "writing a memory checkpoint", "checkpoint")
        finally:
            self.background = False
        if len(summary) > 500:                       # keep the end (its own one-line report), whole words only
            summary = "\u2026" + summary[-500:].split(" ", 1)[-1]
        if ok:
            checkpoint.mark_done(upto, turns=n)
            self._ckpt_retry_at = 0.0
            log(f"[checkpoint] done in {time.time() - t0:.0f}s: {summary}")
        else:
            self._ckpt_retry_at = time.monotonic() + 30 * 60
            log(f"[checkpoint] failed, retrying in 30 min: {err or summary}")
        activity.record("checkpoint", turns=n, ok=ok, result=err or summary)
        return ok

    def _checkpoint_ready(self) -> bool:
        idle_min = float(self.cfg.get("checkpoint_idle_minutes", 10) or 0)
        return (idle_min > 0 and self.brain_ok and not self._turn_running() and not self.pending
                and not self.mouth.speaking and time.monotonic() >= self._ckpt_retry_at
                and time.monotonic() - self.last_activity >= idle_min * 60)

    async def checkpoint_loop(self) -> None:
        while not self.stopping.is_set():
            await asyncio.sleep(20)
            try:
                await self._checkpoint_tick()
            except Exception as e:           # it can try again later
                log(f"[checkpoint] tick failed: {e!r}")
                self._ckpt_retry_at = time.monotonic() + 600

    async def _checkpoint_tick(self) -> None:
        if not self._checkpoint_ready():
            return
        since = checkpoint.last_done()
        turns = await asyncio.to_thread(checkpoint.pending, since)
        if not checkpoint.due(turns) or not self._checkpoint_ready():
            return
        events = [e for e in await asyncio.to_thread(activity.recent, 3000)
                  if float(e.get("t") or 0) > since]
        prompt, n = checkpoint.build_prompt(turns, events, follow_ups=bool(self.cfg.get("follow_ups", True)),
                                            user=self.cfg.get("user_name") or "")
        self.turn = asyncio.create_task(self.run_background(prompt, float(turns[-1]["t"]), n))

    # ---- routines and follow-ups ------------------------------------------------------
    def _present(self) -> bool:
        """At the computer: talked to Chronos lately, or touched the keyboard
        or mouse (Windows' idle time; nothing else is read)."""
        return self._where() == "pc"

    def _on_phone(self) -> bool:
        """The phone app is open on its Chronos screen right now."""
        return self.phone_visible and time.monotonic() - self.phone_seen < phone.SEEN_S

    def phone_here(self, visible: bool) -> None:
        """Called on each of the phone app's requests (and when it's put away)."""
        self.phone_seen = time.monotonic()
        self.phone_visible = visible

    def _where(self) -> str:
        """Where you are: "pc", "phone" (the app is open) or "away"."""
        if self.last_via == "pc" and time.monotonic() - self.last_activity < presence.AWAY_AFTER_S:
            return "pc"
        idle = presence.idle_seconds() if self.cfg.get("away_detection", True) else None
        if idle is not None and presence.at_computer(idle):
            return "pc"
        if self._on_phone():
            return "phone"
        if not self.cfg.get("away_detection", True):
            return "pc"
        return "away"

    def _can_notify(self) -> bool:
        """Some paired phone has notifications on."""
        return any(d.get("push") for d in self.devices.all())

    def _push_target(self, device: int | None) -> int | None:
        """The phone a reminder was set on, if it can still be notified;
        otherwise None: every phone that can."""
        if device is not None and any(d["id"] == device and d.get("push") for d in self.devices.all()):
            return device
        return None

    def notify(self, kind: str, title: str, body: str, tag: str = "", only: int | None = None,
               fallback: str = "") -> None:
        """A notification on every paired phone that has them switched on.
        Sent from a thread; a subscription the phone has dropped is forgotten.
        If none gets through, `fallback` is said out loud on the PC instead."""
        targets = [d for d in self.devices.all() if d.get("push") and (only is None or d["id"] == only)]
        if not targets:
            if fallback:
                self.speak(fallback, caption=False, to="pc")
            return
        body = body if len(body) <= 600 else body[:597].rstrip() + "..."
        msg = {"title": title, "body": body, "tag": tag or kind, "url": "/m/"}

        def send():
            delivered = False
            for d in targets:
                reason = ""
                try:
                    status, reason = webpush.send_detailed(self.push_keys, d["push"], msg)
                except Exception as e:
                    status, reason = 0, repr(e)[:200]
                    log(f"[phone] notification to #{d['id']} failed: {e!r}")
                self.last_push = {"device": d["id"], "status": status, "reason": reason, "t": time.time()}
                if status in (404, 410):
                    self.devices.set_push(d["id"], None)
                    log(f"[phone] #{d['id']} has turned notifications off; forgot its subscription")
                activity.record("phone", event="notified", what=kind, device=d.get("name"), id=d["id"],
                                ok=200 <= status < 300, status=status, reason=reason)
                log(f"[phone] notified #{d['id']} ({kind}): {status}{' ' + reason if reason else ''}")
                delivered = delivered or 200 <= status < 300
            if fallback and not delivered and self.loop and not self.loop.is_closed():
                log(f"[phone] no phone took the {kind}; saying it on the PC")
                self.loop.call_soon_threadsafe(lambda: self.speak(fallback, caption=False, to="pc"))
        threading.Thread(target=send, name="notify", daemon=True).start()

    def phone_ears(self):
        """Speech recognition for the phone's recordings (loaded on first use
        when the PC side runs without a microphone)."""
        if self.ears is not None:
            return self.ears
        if self._phone_ears is None:
            from chronos.ears import Ears
            self._phone_ears = Ears(self.cfg, None)
        return self._phone_ears

    def _quiet(self) -> bool:
        """Nothing in progress: no turn, no question waiting, not talking."""
        return not self._turn_running() and not self.pending and not self.mouth.speaking

    def upcoming(self, now) -> list[dict]:
        """What's next, for the face's "coming up": reminders, follow-ups and
        the next run of each timed routine."""
        items = [{"id": r.id, "text": ("Follow-up: " if r.kind == FOLLOW_UP else "") + r.text,
                  "when": clock.spoken_when(r.due_dt.astimezone(self.tz), now), "due": r.due,
                  "kind": r.kind} for r in self.store.all()[:5]]
        if self.cfg.get("routines", True):
            for r in self.routines.all():
                if r.enabled and r.trigger == "time" and r.at_dt:
                    items.append({"id": f"routine-{r.id}", "text": f"Routine: {r.name}", "due": r.at,
                                  "when": clock.spoken_when(r.at_dt.astimezone(self.tz), now), "kind": "routine"})
        return sorted(items, key=lambda i: datetime.fromisoformat(i["due"]))[:5]

    def _queued(self) -> set[int]:
        return {j["id"] for j in self._queue} | ({self._job["id"]} if self._job else set())

    async def _routine_tick(self) -> None:
        now = self.now()
        mono = time.monotonic()
        if self.cfg.get("routines", True):
            items = await asyncio.to_thread(self.routines.all)
            queued = self._queued()
            for r in items:
                if not r.enabled or r.trigger != "time" or not r.at_dt or r.at_dt > now or r.id in queued:
                    continue
                if now - r.at_dt > routines.LATE_LIMIT:
                    await asyncio.to_thread(self.routines.finished, r.id, now=now, ok=False, skipped=True,
                                            result="missed by more than 12 hours, so skipped")
                    activity.record("routine", event="skipped", id=r.id, name=r.name, due=r.at)
                    log(f"[routine] #{r.id} {r.name!r} skipped: due {r.at}, too late to run")
                    continue
                self._queue.append({"id": r.id, "due": r.at, "tries": 0, "not_before": 0.0, "queued": mono})
                log(f"[routine] #{r.id} {r.name!r} due; queued")
            if mono >= self._folder_scan_at:
                self._folder_scan_at = mono + 10
                for r in items:
                    if not r.enabled or r.trigger != "folder" or r.id in queued:
                        continue
                    files = await asyncio.to_thread(routines.scan, r.folder)
                    if files is None:
                        continue
                    new = routines.new_files(r, files)
                    ready = routines.settled(new, self._folder_sizes.get(r.id, {}))
                    self._folder_sizes[r.id] = new
                    if ready and mono - self._folder_last.get(r.id, -1e9) >= routines.FOLDER_GAP_S:
                        self._folder_last[r.id] = mono
                        self._queue.append({"id": r.id, "files": [[n, new[n]] for n in ready],
                                            "present": sorted(files), "tries": 0, "not_before": 0.0,
                                            "queued": mono})
                        log(f"[routine] #{r.id} {r.name!r}: {len(ready)} new file(s); queued")
        # run one when the line is quiet (and, for one that runs with you, you're here)
        if self._queue and self.brain_ok and self._quiet() and mono - self.last_activity >= 15:
            present = self._present()
            for job in list(self._queue):
                if job["not_before"] > mono:
                    continue
                r = await asyncio.to_thread(self.routines.get, job["id"])
                if r is None or not r.enabled or not self.cfg.get("routines", True):
                    self._queue.remove(job)
                    continue
                if r.attended and not present:
                    continue
                if r.attended:
                    self.mouth.target = "pc"
                if not self._quiet():
                    break
                self._queue.remove(job)
                self._job = job
                self.turn = asyncio.create_task(self.run_routine(r, job))
                break
        # hand over what a routine found: where you are, or as a notification
        where = self._where() if self._quiet() else ""
        if where == "away" and not await asyncio.to_thread(self._can_notify):
            where = ""
        if where:
            waiting = await asyncio.to_thread(self.routines.notices)
            if waiting and self._quiet():
                n = await asyncio.to_thread(self.routines.take, waiting[0]["id"])
                if n:
                    self.deliver(n, to=where)

    async def run_routine(self, r: routines.Routine, job: dict) -> None:
        now = self.now()
        due_at = datetime.fromisoformat(job["due"]) if job.get("due") else None
        files = [tuple(f) for f in job.get("files") or []] or None
        prompt = routines.build_prompt(r, user=self.cfg.get("user_name") or "", now=now, due_at=due_at,
                                       files=files, tz=self.tz)
        t0 = time.time()
        held = False
        try:
            if r.attended:
                log(f"[routine] #{r.id} {r.name!r} running with you")
                ok, text, err = await self.run_turn(prompt, shown=f"(routine) {r.name}", source="routine"), "", ""
            else:
                log(f"[routine] #{r.id} {r.name!r} running on its own")
                before = max((c["seq"] for c in self.bus.cards), default=0)
                self.background, self.routine = True, r
                try:
                    ok, text, err = await self._silent(prompt, f"running the routine {r.name}", "routine")
                finally:
                    self.background, self.routine = False, None
                made = [c for c in list(self.bus.cards) if c["seq"] > before]
                for c in made:                          # shown again when it's handed over
                    self.bus.dismiss_card(c["seq"])
                card = {"title": made[-1]["title"], "text": made[-1]["text"]} if made else None
                if ok and routines.has_news(text):
                    await asyncio.to_thread(self.routines.hold, r, text, card)
                    held = True
        except asyncio.CancelledError:
            if r.attended:
                # you stopped it or talked over it: that's an answer, not a reason to start again
                self.routines.finished(r.id, now=self.now(), ok=False, result="stopped by you",
                                       handled=[f[0] for f in files or []], present=job.get("present"))
                activity.record("routine", event="stopped", id=r.id, name=r.name)
                log(f"[routine] #{r.id} {r.name!r} stopped")
            elif job["tries"] < 3:
                # you started talking while it worked on its own: run it again later
                job["tries"] += 1
                self._queue.insert(0, job)
                log(f"[routine] #{r.id} {r.name!r} interrupted; will run again when it's quiet")
            else:
                self.routines.finished(r.id, now=self.now(), ok=False, result="interrupted three times",
                                       handled=[f[0] for f in files or []], present=job.get("present"))
                log(f"[routine] #{r.id} {r.name!r} interrupted three times; moved on")
            raise
        finally:
            self._job = None
        if not ok and job["tries"] < 1:
            job["tries"] += 1
            job["not_before"] = time.monotonic() + 15 * 60
            self._queue.append(job)
            log(f"[routine] #{r.id} {r.name!r} failed, retrying in 15 min: {err or text}")
            activity.record("routine", event="failed", id=r.id, name=r.name, result=(err or text)[:300], retry=True)
            return
        names = [f[0] for f in files or []]
        await asyncio.to_thread(self.routines.finished, r.id, now=self.now(), ok=ok, result=err or text,
                                handled=names, present=job.get("present"))
        activity.record("routine", event="ran", id=r.id, name=r.name, ok=ok, attended=r.attended,
                        held=held, files=", ".join(names[:20]), seconds=round(time.time() - t0),
                        result=(err or text)[:500])
        log(f"[routine] #{r.id} {r.name!r} {'done' if ok else 'failed'} in {time.time() - t0:.0f}s"
            f"{', result held for you' if held else ''}")

    def deliver(self, n: dict, to: str = "pc") -> None:
        """Hand over what a routine found: spoken on the PC or the phone, or
        (to="away") sent as a notification and kept in the conversation."""
        card = n.get("card")
        if card:
            self.bus.card(card.get("title", ""), card.get("text", ""))
        if to == "away":
            self.bus.caption("chronos", n.get("text", ""))
            self.notify("routine", n.get("name") or self.name, n.get("text", ""), tag=f"routine-{n.get('routine')}")
        else:
            self.speak(n.get("text", ""), to=to)
        history.record(f"(routine) {n.get('name', '')}", n.get("text", ""), [], source="routine")
        waited = round(time.time() - float(n.get("t") or time.time()))
        activity.record("routine", event="delivered", id=n.get("routine"), name=n.get("name"), waited_s=waited,
                        via={"pc": "spoken", "phone": "spoken on the phone", "away": "notification"}[to])
        log(f"[routine] delivered {n.get('name')!r} after {waited}s ({to})")
        if to != "away":
            self.last_activity = time.monotonic()

    async def routine_loop(self) -> None:
        while not self.stopping.is_set():
            await asyncio.sleep(3)
            try:
                await self._routine_tick()
            except Exception as e:                 # a bad routine must never stop the others
                log(f"[routine] tick failed: {e!r}")

    def report_error(self, msg: str) -> None:
        log(f"[brain] error: {msg[:300]}")
        low = msg.lower()
        if "authenticat" in low or "logged in" in low or "oauth" in low or "login" in low:
            self.speak("I can't reach my brain: Claude Code's sign-in has expired. "
                       "Run claude auth login in a terminal, then start me again. "
                       "The troubleshooting guide has a fix that stops it expiring.")
        elif "rate" in low and "limit" in low or "usage" in low:
            self.speak("I've hit the plan's usage limit for now. Try me again a little later.")
        else:
            self.speak("Something went wrong on my end. The details are in my log.")

    # ---- what came in ------------------------------------------------------------
    async def handle_text(self, text: str, started_at: float | None = None, via: str = "pc") -> bool:
        """One utterance or typed line, from the PC or the phone (and answered
        there). Returns False to hang up."""
        text = (text or "").strip()
        if not text:
            return True
        self.last_activity = time.monotonic()
        self.last_via = via
        self.mouth.target = via
        self.bus.caption("you", text)
        say(f"[you] {text}")
        quit_ = console.is_quit(text, self.cfg["quit_phrases"])
        # A pending permission ask owns the next thing said, if it was said
        # after the question was asked. Speech that began earlier is the
        # person interrupting, not answering a question they never heard.
        if self.pending and not self.pending["fut"].done():
            if quit_:
                self._answer_pending("no")
            elif started_at is None or started_at >= self.pending["asked_at"]:
                self._answer_pending(text)
                return True
            else:
                self._answer_pending("\x00interrupt")
        if self.confirm:
            verb, at = self.confirm
            self.confirm = None
            if time.monotonic() - at < 120 and console.match(text) is None and \
                    text.lower().strip(" .!") in ("confirm", "confirmed", "yes confirm"):
                return await self.run_console(verb + ":confirmed")
        if quit_ and via == "phone":
            # the phone can't hang up the PC's line; it just stops this turn
            await self.cancel_turn()
            self.speak("I'll be here on the PC. Talk soon.")
            return True
        if quit_:
            await self.cancel_turn()
            self.speak(self.cfg.get("signoff") or "Goodbye.")
            await asyncio.get_running_loop().run_in_executor(None, self.mouth.wait_done, 15)
            return False
        verb = console.match(text)
        if verb:
            return await self.run_console(verb)
        await self.cancel_turn()
        if hasattr(self.brain, "trail"):
            self.brain.trail.heard(text)            # sites you name can be opened without asking
        if not self.brain_ok:
            self.speak("My brain isn't connected, so right now I can only tell the time "
                       "and announce reminders you've already set.")
            return True
        self.turn = asyncio.create_task(self.run_turn(text, source="phone" if via == "phone" else ""))
        return True

    async def run_console(self, verb: str) -> bool:
        now = self.now()
        log(f"[console] {verb}")
        if verb == "stop":
            await self.cancel_turn()
            self.bus.set_state("idle")
        elif verb == "time":
            self.speak(f"It's {clock.spoken_time(now)}.")
        elif verb == "date":
            self.speak(f"It's {now.strftime('%A, %B')} {now.day}.")
        elif verb in ("deep", "quick"):
            effort = "high" if verb == "deep" else "low"
            await self.cancel_turn()
            self.speak("Thinking harder from here." if verb == "deep" else "Quick mode.")
            model = (self.cfg.get("deep_model") or self.cfg["model"]) if verb == "deep" else self.cfg["model"]
            await self.brain.set_effort(effort, model)
            self.bus.set_info(effort=effort, model=model)
        elif verb in ("open", "ptt", "wake"):
            if self.text_only:
                self.speak("There's no microphone in text mode.")
            else:
                self.set_mic_mode(verb)
                save_key("mic_mode", self.mic_mode)
                self.speak({"open": "Hands free. I'm listening to everything.",
                            "wake": f"Wake word on. Say hey {self.name}, then talk.",
                            "ptt": f"Push to talk. Hold {self.cfg.get('ptt_key', 'the key').replace('_', ' ')} to talk."}[verb])
        elif verb == "noask":
            self.confirm = ("noask", time.monotonic())
            self.speak("That lets me make ordinary changes without asking. I'll still ask before "
                       "anything that deletes, installs, sends or touches system settings. "
                       "Say confirm to switch it on.")
        elif verb == "noask:confirmed":
            self.auto = True
            save_key("permission_mode", "auto")
            self.bus.set_info(permissions="auto")
            activity.record("permission_mode", mode="auto", by="voice")
            self.speak("Done. Ordinary changes won't need a yes; risky ones still will.")
        elif verb == "ask":
            self.auto = False
            save_key("permission_mode", "ask")
            self.bus.set_info(permissions="ask")
            activity.record("permission_mode", mode="ask", by="voice")
            self.speak("Got it. I'll ask before changing anything.")
        elif verb == "forget":
            n = self.approvals.clear()
            activity.record("permission_mode", mode="forgot approvals", by="voice", count=n)
            self.speak("Nothing was remembered." if not n else
                       f"Forgotten. I'll ask again the next time for {'that' if n == 1 else f'those {n} things'}.")
        elif verb == "clear":
            await self.cancel_turn()
            self.speak("Fresh session.")
            await self.brain.restart(fresh=True)
        elif verb == "compact":
            await self.cancel_turn()
            self.bus.set_state("thinking", activity="compacting")
            async for _ in self.brain.ask("/compact"):
                pass
            self.speak("Compacted.")
        return True

    async def reminder_loop(self) -> None:
        for store in (self.store, self.routines, self.devices):
            await asyncio.to_thread(store.back_up)
        first = True
        while not self.stopping.is_set():
            try:
                await self._reminder_tick(first)
                first = False
            except Exception as e:           # one bad moment must never stop every later reminder
                log(f"[reminder] tick failed: {e!r}")
                await asyncio.sleep(10)
            await asyncio.sleep(2)

    async def _reminder_tick(self, first: bool) -> None:
        now = self.now()
        where = self._where()
        try:
            phone_push = await asyncio.to_thread(self._can_notify)
        except OSError as e:                 # the phone list can't be read: say it here instead
            log(f"[reminder] can't tell which phones to notify: {e!r}")
            phone_push = False
        notify = where == "away" and phone_push
        hold = where == "away" and not notify    # follow-ups wait until you're back
        fired = await asyncio.get_running_loop().run_in_executor(None, self.store.pop_due, now, hold)
        plain = [f for f in fired if f[0].kind != FOLLOW_UP]
        to = "phone" if where == "phone" else "pc"
        if first and plain:
            head = ("phone" if self._on_phone() and all(r.origin == "phone" for r, _ in plain) else to)
            self.speak("While you were away:" if len(plain) > 1 else "While you were away,", to=head)
        for rem, due in fired:
            try:
                self._remind(rem, due, now=now, to=to, where=where, notify=notify, phone_push=phone_push)
            except Exception as e:           # it's been taken off the list, so it has to be said somehow
                log(f"[reminder] #{rem.id} couldn't go the usual way ({e!r}); saying it here")
                self.speak(f"Reminder: {rem.text}.", to="pc")
        try:
            self.bus.set_reminders(await asyncio.to_thread(self.upcoming, now))
        except Exception:
            pass
        await self._mention_restored()

    async def _mention_restored(self) -> None:
        for store, what in ((self.store, "reminders"), (self.routines, "routines"), (self.devices, "paired phones")):
            note = await asyncio.to_thread(store.restored)
            if note:
                self.bus.card("A file was damaged", f"The file with your {what} was damaged. " + (
                    "I put its backup copy in its place, so nothing should be missing, but it's worth a look."
                    if note.get("from_backup") else "There was no backup copy of it, so that list is empty now.") +
                    f" The damaged file is kept in Chronos's state folder as {store.path.stem}.damaged.json.")

    def _remind(self, rem, due, *, now, to: str, where: str, notify: bool, phone_push: bool) -> None:
        late = (now - due).total_seconds() > 600
        if rem.kind == FOLLOW_UP:
            line = f"Following up: {rem.text}"
            line += "" if line.endswith(("?", ".", "!")) else "."
        else:
            line = (f"Reminder from {clock.spoken_when(due.astimezone(self.tz), now)}: {rem.text}."
                    if late else f"Reminder: {rem.text}.")
        self.bus.set_alert(rem.text)
        kind = "follow-up" if rem.kind == FOLLOW_UP else "reminder"
        how = to
        if rem.origin == "phone" and rem.kind != FOLLOW_UP:
            # set on the phone: it rings on the phone, as a real
            # notification (banner, sound, lock screen) even with the
            # app open, and spoken there too if it is
            if self._on_phone():
                self.speak(line, to="phone")
                if phone_push:
                    self.notify(kind, self.name, line, tag=f"reminder-{rem.id}",
                                only=self._push_target(rem.device))
                how = "phone" + (" + notified" if phone_push else "")
            elif phone_push:
                at_pc = where == "pc"
                self.notify(kind, self.name, line, tag=f"reminder-{rem.id}",
                            only=self._push_target(rem.device), fallback="" if at_pc else line)
                if at_pc:
                    self.speak(line, to="pc")       # you're here too: say it here as well
                else:
                    self.bus.caption("chronos", line)
                how = "notified"
            else:
                self.speak(line, to="pc")
                how = "pc (phone notifications off)"
        elif notify:
            # away: a notification on the phone; a reminder is also said
            # out loud here, in case you're within earshot
            self.notify(kind, self.name, line, tag=f"reminder-{rem.id}")
            how = "notified"
            if rem.kind == FOLLOW_UP:
                self.bus.caption("chronos", line)
            else:
                self.speak(line)
        else:
            self.speak(line, to=to)
        log(f"[reminder] fired #{rem.id} {rem.kind} {rem.text!r} ({how})")

    # ---- listeners (threads) -----------------------------------------------------
    def _key_thread(self) -> None:
        while not self.stopping.is_set():
            pressed = self.key.wait_press(timeout=0.5)
            if pressed is None:
                continue
            self._from_thread("press")
            try:
                audio = self.ears.record_held(self.key.is_held)
            except Exception as e:
                log(f"[ears] recording failed: {e!r}")
                self._from_thread("mic_error", str(e))
                continue
            if audio is None:
                log("[ears] talk key tapped too briefly to record")
            self._from_thread("heard_start")
            text = self.ears.transcribe(audio) if audio is not None else ""
            dur = 0.0 if audio is None else audio.size / 16000
            self._from_thread("utterance", text, pressed, dur)

    def _open_mic_thread(self, gen: int) -> None:
        fails = 0
        while not self.stopping.is_set() and self._mic_gen == gen:
            try:
                audio = self.ears.listen_once(
                    gate=lambda: self.mouth.speaking or (self.key is not None and self.key.is_held()),
                    abort=lambda: self.stopping.is_set() or self._mic_gen != gen)
                fails = 0
            except Exception as e:
                fails += 1
                log(f"[ears] open mic failed ({fails}): {e!r}")
                if fails >= 3:
                    self._from_thread("mic_error", str(e))
                    return
                time.sleep(1)
                continue
            if audio is None or self._mic_gen != gen:
                continue
            started = time.monotonic() - audio.size / 16000
            if self.mic_mode == "open":
                self._from_thread("heard_start")
            text = self.ears.transcribe(audio)
            if text and self._mic_gen == gen:
                self._from_thread("heard", text, started)

    def set_mic_mode(self, mode: str) -> None:
        self.mic_mode = mode
        self._mic_gen += 1
        self.bus.set_info(mic=mode)
        if mode in ("open", "wake") and self.ears is not None:
            threading.Thread(target=self._open_mic_thread, args=(self._mic_gen,),
                             name="open-mic", daemon=True).start()

    def _stdin_thread(self) -> None:
        try:
            for line in sys.stdin:
                if self.stopping.is_set():
                    return
                self._from_thread("typed", line.strip())
        except (OSError, ValueError):
            pass

    # ---- main -------------------------------------------------------------------
    def greeting(self) -> str:
        now = self.now()
        g = self.cfg.get("greeting") or "Chronos online."
        user = self.cfg.get("user_name") or ""
        g = g.replace("{part_of_day}", clock.part_of_day(now)).replace("{name}", self.name)
        g = g.replace(", {user}", f", {user}" if user else "").replace("{user}", user)
        return g

    async def run(self) -> int:
        self.loop = asyncio.get_running_loop()
        self.inbox = asyncio.Queue()
        if self.cfg.get("face", True):
            if window.is_chronos(self.server.url):
                # already running: just bring its face up
                say("Chronos is already running; opening its window.")
                if self.open_browser:
                    window.ask_running("/show")      # it has the key to its own window
                return 0
            try:
                self.server.start()
            except OSError:
                say(f"Port {self.server.port} is in use by another program. "
                    f"Change face_port in chronos.json.")
                return 2
            if self.open_browser:
                window.open_face(self.server.window_url(), self.app_window)
            say(f"face: {self.server.url}")
        self.bus.set_state("thinking", activity="waking up")
        say("[chronos] waking up (about 20 seconds); the greeting means I'm ready.")
        # Load the voice and the ears alongside the brain. The greeting is
        # queued now and plays the instant the voice is loaded.
        t_boot = time.time()
        warming = [self.loop.run_in_executor(None, self.mouth.warm)]
        if self.ears is not None:
            warming.append(self.loop.run_in_executor(None, self._warm_ears))
        # Started by itself (after an update or a crash): say nothing. Problems
        # go on screen instead of out loud in an empty or sleeping room.
        quiet = bool(os.environ.pop("CHRONOS_QUIET_START", ""))
        if not quiet:
            self.speak(self.greeting())

        def trouble(text: str) -> None:
            if quiet:
                self.bus.caption("chronos", text)
                self.bus.card("Chronos needs a hand", text)
                log(f"[chronos] {text}")
            else:
                self.speak(text)

        # the login check takes seconds; don't make the brain wait for it
        login = self.loop.run_in_executor(None, claude_logged_in)
        resume = (saved_session(float(self.cfg.get("resume_within_hours") or 0))
                  if self.cfg.get("resume_last_session", True) else None)
        try:
            resumed = await asyncio.wait_for(self.brain.start(resume), 120)
            self.brain_ok = True
            log(f"[chronos] brain ready ({'resumed' if resumed else 'fresh'})")
        except Exception as e:
            log(f"[chronos] brain failed to start: {e!r}")
        if await login is False:
            self.brain_ok = False
            trouble("One problem: Claude Code isn't signed in on this computer, so I can't think yet. "
                       "Run claude auth login in a terminal, then start me again.")
        elif not self.brain_ok:
            trouble("I couldn't connect to my brain. The details are in my log.")
        # Not "ready" until it can actually hear and answer out loud: talking
        # to a Chronos whose voice is still loading feels like being ignored.
        for fut in warming:
            try:
                await asyncio.wait_for(fut, 300)
            except Exception as e:
                log(f"[chronos] warm-up failed: {e!r}")
        log(f"[chronos] all systems up in {time.time() - t_boot:.1f}s")
        self.bus.set_info(up=True)           # the desktop app keeps an update once it gets this far
        self.bus.set_activity("")
        if not self.mouth.speaking:
            self.bus.set_state("idle")

        tasks = [asyncio.create_task(self.reminder_loop()), asyncio.create_task(self.checkpoint_loop()),
                 asyncio.create_task(self.routine_loop())]
        if self.ears is not None:
            from chronos.keys import TalkKey
            try:
                self.key = TalkKey(self.cfg.get("ptt_key", "right_ctrl"))
                threading.Thread(target=self._key_thread, name="talk-key", daemon=True).start()
            except Exception as e:
                log(f"[keys] talk key unavailable: {e!r}")
            if self.mic_mode in ("open", "wake"):
                self.set_mic_mode(self.mic_mode)
        if sys.stdin and sys.stdin.isatty():
            threading.Thread(target=self._stdin_thread, name="stdin", daemon=True).start()
        hint = ("type here or in the face" if self.text_only else
                f"hold {self.cfg.get('ptt_key', 'right_ctrl')} to talk, or type")
        say(f"[chronos] ready: {hint}. Say 'goodbye {self.name.lower()}' to hang up.")

        try:
            while True:
                item = await self.inbox.get()
                kind = item[0]
                if kind == "press":
                    self.mouth.target = "pc"
                    # the key always wins: stop talking, drop the turn, listen
                    if self.mouth.speaking or self._turn_running():
                        if not self.pending:
                            await self.cancel_turn()
                        else:
                            self.mouth.stop()
                    self.bus.set_state("listening")
                elif kind == "heard_start":
                    self.bus.set_state("thinking", activity="transcribing")
                elif kind == "utterance":
                    _, text, started, dur = item
                    self.bus.set_activity("")
                    if not text:
                        if dur >= 1.0 and not self.pending:
                            # a real attempt to talk came back empty: say so,
                            # never leave the person wondering if they were heard
                            self.speak("Sorry, I didn't catch that.")
                        elif not self._foreground():
                            self.bus.set_state("idle")
                        continue
                    if not await self.handle_text(text, started):
                        break
                elif kind == "heard":            # the always-on mic
                    _, text, started = item
                    self.bus.set_activity("")
                    if self.pending and not self.pending["fut"].done():
                        if started >= self.pending["asked_at"] and not console.is_quit(text, self.cfg["quit_phrases"]):
                            self._overheard(text)
                            continue
                        if self.mic_mode == "wake" and not console.wake_split(text)[0]:
                            continue                 # room talk from before the question
                    asleep = (self.mic_mode == "wake" and not self.pending
                              and time.monotonic() > self.attentive_until
                              and not self._foreground())
                    if asleep:
                        called, rest = console.wake_split(text)
                        if not called:
                            # not meant for Chronos, so its words are never kept
                            log("[wake] heard talk without my name; ignored")
                            continue
                        if not rest:
                            self.attentive_until = time.monotonic() + ATTENTIVE_S
                            self.speak("Yes?")
                            continue
                        text = rest
                    elif self.mic_mode == "wake":
                        text = console.wake_split(text)[1] or text   # drop a redundant "Chronos,"
                    self.attentive_until = time.monotonic() + ATTENTIVE_S
                    if not await self.handle_text(text, started):
                        break
                elif kind == "show":
                    window.open_face(self.server.window_url(), True)
                elif kind == "quit":
                    if len(item) > 1 and item[1]:       # quietly: an update, or another copy taking over
                        log("[chronos] closing quietly")
                        await self.cancel_turn()
                    else:
                        await self.handle_text(f"goodbye {self.name}")
                    break
                elif kind in ("typed", "ask"):
                    if not await self.handle_text(item[1]):
                        break
                elif kind == "phone":
                    _, text, started = item
                    await self.handle_text(text, started, via="phone")
                elif kind == "permit":
                    _, pid, allow = item
                    if self.pending and self.pending["id"] == pid:
                        self._answer_pending(bool(allow))
                elif kind == "interrupt":
                    await self.cancel_turn()
                    self.bus.set_state("idle")
                elif kind == "mic_error":
                    self.speak("My microphone isn't working. Check that one is plugged in, "
                               "then tell me in the chat window.")
                    if self.mic_mode in ("open", "wake"):
                        self.set_mic_mode("ptt")
        finally:
            self.stopping.set()
            for t in tasks:
                t.cancel()
            await self.cancel_turn()
            await self.brain.stop()
            if self.key:
                self.key.stop()
            self.mouth.shutdown()
            self.server.stop()
            say("[chronos] line closed.")
        return 0

    def _warm_ears(self) -> None:
        try:
            self.ears.warm()
        except Exception as e:
            log(f"[ears] failed to load: {e!r}")
            self._from_thread("mic_error", str(e))
