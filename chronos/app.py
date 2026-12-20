"""Chronos's voice line: the loop that ties ears, brain, mouth and face.

  hold the talk key -> local transcription -> the warm Claude session
  streams its reply -> each sentence goes to the mouth as it completes,
  while the face shows listening / thinking / speaking.

Typing in the terminal or in the face is a first-class turn too. Pressing
the talk key while Chronos speaks cuts it off and listens. Reminders are
spoken when they come due. Anything that would change the world is asked
out loud first, and only an exact yes (or a click on the face) approves.
"""
from __future__ import annotations

import asyncio
import secrets
import subprocess
import sys
import threading
import time
import webbrowser

from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

from chronos import activity, checkpoint, clock, console, gate, history, risk, window
from chronos.brain import Brain, saved_session
from chronos.bus import Bus
from chronos.config import STATE_DIR, save_key
from chronos.log import log, say
from chronos.mouth import Mouth
from chronos.reminders import ReminderStore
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
        self.mouth = Mouth(cfg, self.bus, mute=mute)
        self.mouth.on_drained = self._after_speech
        from chronos import computer
        computer.ON_LOOK = self.bus.looked          # every screen picture lights the face's sign
        self.ears = None
        if not text_only:
            from chronos.ears import Ears
            self.ears = Ears(cfg, self.bus)
        self.store = ReminderStore(STATE_DIR / "reminders.json")
        self.brain = Brain(cfg, can_use_tool=self._gate)
        self.brain_ok = False
        self.server = FaceServer(self.bus, int(cfg.get("face_port") or 8790), self._from_thread)
        from chronos.api import DesktopApi
        self.server.api = DesktopApi(self)
        self.turn: asyncio.Task | None = None
        self.pending: dict | None = None
        self.confirm: tuple[str, float] | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.inbox: asyncio.Queue | None = None
        self.stopping = threading.Event()
        self._mic_gen = 0
        self.key = None
        self.app_window = app_window
        self.attentive_until = 0.0      # wake mode: follow-ups need no name until then
        self.background = False         # a silent memory checkpoint is running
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

    def speak(self, text: str, caption: bool = True) -> None:
        if caption:
            self.bus.caption("chronos", text)
            say(f"[{self.name.lower()}] {text}")
        self.mouth.say(text)

    def now(self):
        return clock.now(self.tz)

    # ---- the spoken permission gate ------------------------------------------------
    async def _gate(self, tool, tool_input, ctx):
        tool_input = tool_input or {}
        r = risk.classify(tool, tool_input, vault_dir=self.cfg["vault_dir"])
        verdict = risk.decide(r, auto=self.auto, background=self.background)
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
        if verdict == "allow":
            by = "rule" if r.tier == risk.LOW else "mode"
            log(f"[perm] {r.tier} risk, allowed by {by}: {what} | {detail[:300]}")
            activity.record("permission", decision="allowed", by=by, **entry)
            return PermissionResultAllow()
        if verdict == "deny":
            log(f"[perm] {r.tier} risk, refused in background work: {what}")
            activity.record("permission", decision="refused", by="background", **entry)
            return PermissionResultDeny(
                message="This is a background memory checkpoint with nobody here to ask, so only "
                        "memory writes and reads are allowed. Skip this step.", interrupt=False)
        log(f"[perm] {r.tier} risk ({r.reason}), asking: {what} | {detail[:400]}")
        pid = secrets.token_hex(4)
        self.pending = {"id": pid, "fut": self.loop.create_future(),
                        "asked_at": time.monotonic(), "what": what}
        self.bus.set_pending(pid, what, detail, tier=r.tier, reason=r.reason)
        self.mouth.set_ticking(False)
        self.speak(gate.ask_line(what, r))
        answer, approved = None, False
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
                    self.speak("It's on screen. Okay?")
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
        by = "click" if isinstance(answer, bool) else "voice"
        activity.record("permission", decision="approved" if approved else "denied", by=by,
                        answer=answer if isinstance(answer, str) else None, **entry)
        if approved:
            log("[perm] approved")
            return PermissionResultAllow()
        log(f"[perm] denied: {answer!r}")
        who = self.cfg.get("user_name") or "The user"
        reason = (f'Not approved. {who} said: "{answer[:400]}"' if isinstance(answer, str)
                  else "Not approved (declined on the face).")
        return PermissionResultDeny(message=reason, interrupt=False)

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

    async def run_turn(self, text: str) -> None:
        self.bus.set_state("thinking", activity="")
        self.mouth.set_ticking(True)
        stamped = f"{clock.stamp(self.now())} {text}"
        spoken: list[str] = []
        tools: list[str] = []
        cap = SpokenCaption(self.bus)
        t0 = time.time()
        finished = False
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
            finished = True
        finally:
            history.record(text, " ".join(spoken), tools, interrupted=not finished)
            self.last_activity = time.monotonic()
            self.mouth.set_ticking(False)
            self.bus.set_activity("")
            if not self.mouth.speaking and not self.pending:
                self.bus.set_state("idle")

    # ---- memory checkpoints (silent background turns) ------------------------------
    async def run_background(self, prompt: str, upto: float, n: int) -> bool:
        """One silent turn: nothing spoken, nothing captioned, nothing added
        to the conversation history. The gate refuses anything but memory."""
        self.background = True
        self.bus.set_activity("writing a memory checkpoint")
        said, ok, err = [], False, ""
        t0 = time.time()
        log(f"[checkpoint] recording {n} turn{'s' if n != 1 else ''}")
        try:
            async for kind, val in self.brain.ask(f"{clock.stamp(self.now())} {prompt}"):
                if kind == "say":
                    said.append(val)
                elif kind == "tool":
                    log(f"[checkpoint] tool {val}")
                elif kind == "error":
                    err = str(val)[:300]
                elif kind == "done":
                    ok = not err and not getattr(val, "is_error", False)
        finally:
            self.background = False
            self.bus.set_activity("")
        summary = " ".join(said)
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
            if not self._checkpoint_ready():
                continue
            since = checkpoint.last_done()
            turns = await asyncio.to_thread(checkpoint.pending, since)
            if not checkpoint.due(turns) or not self._checkpoint_ready():
                continue
            events = [e for e in await asyncio.to_thread(activity.recent, 3000)
                      if float(e.get("t") or 0) > since]
            prompt, n = checkpoint.build_prompt(turns, events)
            self.turn = asyncio.create_task(self.run_background(prompt, float(turns[-1]["t"]), n))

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
    async def handle_text(self, text: str, started_at: float | None = None) -> bool:
        """One utterance or typed line. Returns False to hang up."""
        text = (text or "").strip()
        if not text:
            return True
        self.last_activity = time.monotonic()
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
        if quit_:
            await self.cancel_turn()
            self.speak(self.cfg.get("signoff") or "Goodbye.")
            await asyncio.get_running_loop().run_in_executor(None, self.mouth.wait_done, 15)
            return False
        verb = console.match(text)
        if verb:
            return await self.run_console(verb)
        await self.cancel_turn()
        if not self.brain_ok:
            self.speak("My brain isn't connected, so right now I can only tell the time "
                       "and announce reminders you've already set.")
            return True
        self.turn = asyncio.create_task(self.run_turn(text))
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
        first = True
        while not self.stopping.is_set():
            now = self.now()
            fired = await asyncio.get_running_loop().run_in_executor(None, self.store.pop_due, now)
            if first and fired:
                self.speak("While you were away:" if len(fired) > 1 else "While you were away,")
            for rem, due in fired:
                late = (now - due).total_seconds() > 600
                line = (f"Reminder from {clock.spoken_when(due.astimezone(self.tz), now)}: {rem.text}."
                        if late else f"Reminder: {rem.text}.")
                self.bus.set_alert(rem.text)
                self.speak(line)
                log(f"[reminder] fired #{rem.id} {rem.text!r}")
            first = False
            try:
                upcoming = [{"id": r.id, "text": r.text,
                             "when": clock.spoken_when(r.due_dt.astimezone(self.tz), now),
                             "due": r.due} for r in self.store.all()[:5]]
                self.bus.set_reminders(upcoming)
            except Exception:
                pass
            await asyncio.sleep(2)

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
                    window.open_face(self.server.url, self.app_window)
                return 0
            try:
                self.server.start()
            except OSError:
                say(f"Port {self.server.port} is in use by another program. "
                    f"Change face_port in chronos.json.")
                return 2
            if self.open_browser:
                window.open_face(self.server.url, self.app_window)
            say(f"face: {self.server.url}")
        self.bus.set_state("thinking", activity="waking up")
        say("[chronos] waking up (about 20 seconds); the greeting means I'm ready.")
        # Load the voice and the ears alongside the brain. The greeting is
        # queued now and plays the instant the voice is loaded.
        t_boot = time.time()
        warming = [self.loop.run_in_executor(None, self.mouth.warm)]
        if self.ears is not None:
            warming.append(self.loop.run_in_executor(None, self._warm_ears))
        self.speak(self.greeting())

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
            self.speak("One problem: Claude Code isn't signed in on this computer, so I can't think yet. "
                       "Run claude auth login in a terminal, then start me again.")
        elif not self.brain_ok:
            self.speak("I couldn't connect to my brain. The details are in my log.")
        # Not "ready" until it can actually hear and answer out loud: talking
        # to a Chronos whose voice is still loading feels like being ignored.
        for fut in warming:
            try:
                await asyncio.wait_for(fut, 300)
            except Exception as e:
                log(f"[chronos] warm-up failed: {e!r}")
        log(f"[chronos] all systems up in {time.time() - t_boot:.1f}s")
        self.bus.set_activity("")
        if not self.mouth.speaking:
            self.bus.set_state("idle")

        tasks = [asyncio.create_task(self.reminder_loop()), asyncio.create_task(self.checkpoint_loop())]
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
                    asleep = (self.mic_mode == "wake" and not self.pending
                              and time.monotonic() > self.attentive_until
                              and not self._foreground())
                    if asleep:
                        called, rest = console.wake_split(text)
                        if not called:
                            log(f"[wake] ignored: {text[:80]!r}")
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
                elif kind == "quit":
                    await self.handle_text(f"goodbye {self.name}")
                    break
                elif kind in ("typed", "ask"):
                    if not await self.handle_text(item[1]):
                        break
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
