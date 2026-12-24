"""The brain: one warm Claude Code session for the whole voice line.

A single ClaudeSDKClient stays connected, so there is no process spawn or
context reload per turn. Partial-message streaming means each sentence is
handed to the mouth the moment it completes; Chronos starts talking while
the rest of the thought is still forming.

The session runs in the project root, so CLAUDE.md there (who Chronos is)
loads exactly as it does in a typed `claude` session. Same agent, two doors.

Tasks and unattended routines each get a Brain of their own (tasks.py), so
the conversation stays free while they work, and what they read stays out of
it. Such a session has its own permissions, its own trail of what it has
read, and never becomes the conversation picked up at the next launch.
"""
from __future__ import annotations

import asyncio
import re
import time
import warnings
from collections.abc import AsyncIterator
from pathlib import Path

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, HookMatcher

try:
    from claude_agent_sdk import CanUseToolShadowedWarning
    # Pre-allowing read-only tools so they skip the spoken gate is the point.
    warnings.filterwarnings("ignore", category=CanUseToolShadowedWarning)
except ImportError:
    pass

from chronos import activity, gate, howtos, loops, plan, review, risk, tools
from chronos.config import BROWSER_NOTE, ROOT, STATE_DIR, VOICE_DISCIPLINE
from chronos.gate import READ_ONLY
from chronos.log import log
from chronos.speech import SentenceStream
from chronos.trail import Trail

SESSION_FILE = STATE_DIR / "session.txt"


class SessionEnded(RuntimeError):
    """Claude Code's process went away."""


class Brain:
    """`side` is for a session beside the conversation:
      note      its system prompt addition, instead of the voice one
      server    its own copy of Chronos's tools (tools.server_config)
      allowed   which tools never reach the gate
      accounts  whether it gets your connected accounts and Chrome at all
      label     whose work it is, for the action log
      on_ran    called with (tool, input, error) after each tool
      max_turns how many rounds of tools it may use
      effort    how hard it thinks"""

    def __init__(self, cfg: dict, can_use_tool=None, side: dict | None = None):
        self.cfg = cfg
        self.side = side
        self.model = cfg["model"]
        self.effort = (side or {}).get("effort") or cfg.get("effort") or None
        self._can_use_tool = can_use_tool
        self.trail = Trail()             # where this conversation's web addresses came from
        self.learned = review.Watch(cfg["vault_dir"])    # what it writes to memory, and from what
        self.loops = loops.Loops()       # notices when it's going round in circles
        self.doing = ""                  # set for a turn that isn't conversation ("checkpoint")
        self._outside = ""               # what it has read from outside in this turn
        self._client: ClaudeSDKClient | None = None
        self.session_id: str | None = None
        # True while a query's response hasn't been read through its
        # ResultMessage, i.e. the shared message pipe may hold leftovers.
        self._dirty = False
        self.turns = 0
        self.cost = 0.0
        self.limit_until = 0.0           # when the plan's limit resets, once it's been hit

    # ---- lifecycle -----------------------------------------------------------
    def _options(self, resume: str | None) -> ClaudeAgentOptions:
        dirs = [d for d in [self.cfg["vault_dir"], *self.cfg.get("extra_dirs", [])]
                if d and not _within(d, ROOT)]
        # Your real Chrome (Claude in Chrome) only when switched on in Settings;
        # said explicitly either way, so a Claude Code default can't turn it on.
        side = self.side or {}
        accounts = side.get("accounts", True)
        chrome = bool(self.cfg.get("chrome_browser")) and accounts
        prompt = side.get("note", VOICE_DISCIPLINE) + howtos.index(self.cfg["vault_dir"]) + (BROWSER_NOTE if chrome else "")
        return ClaudeAgentOptions(
            cwd=str(ROOT),
            model=self.model,
            effort=self.effort,
            system_prompt={"type": "preset", "preset": "claude_code",
                           "append": prompt},
            extra_args={"chrome": None} if chrome else {"no-chrome": None},
            include_partial_messages=True,
            # "default" routes every gated call to our spoken gate; auto-approve
            # lives in the gate itself so it can flip live without reconnecting.
            permission_mode="default",
            can_use_tool=self._can_use_tool,
            allowed_tools=sorted(self.allowed),
            # In conversation Claude knows all of Chronos's own tools from the
            # start. Looking one up first costs about a second each, and a
            # task or a routine has nobody waiting.
            mcp_servers={"chronos": side.get("server") or {**tools.server_config(), "alwaysLoad": True}},
            strict_mcp_config=not accounts,      # nothing but Chronos's own tools
            max_turns=side.get("max_turns"),
            # The action log sees every tool that actually ran, including the
            # pre-approved read-only ones that never reach the gate.
            hooks={"PreToolUse": [HookMatcher(hooks=[self._route])],
                   "PostToolUse": [HookMatcher(hooks=[self._ran, self._searched])],
                   "PostToolUseFailure": [HookMatcher(hooks=[self._ran])]},
            add_dirs=dirs,
            resume=resume,
            stderr=lambda line: log(f"[cli] {line.rstrip()}"),
        )

    @property
    def allowed(self) -> set[str]:
        return (self.side or {}).get("allowed") or pre_allowed()

    async def _route(self, data, tool_use_id, context) -> dict:
        try:
            tool, ti = str(data.get("tool_name", "")), data.get("tool_input") or {}
            stuck = self.loops.before(tool, ti)
            if stuck:
                what = gate.describe(tool, ti)[0]
                log(f"[brain] going round in circles, so it was stopped: {tool.split('__')[-1]}")
                activity.record("permission", tool=tool, decision="refused", by="loop", what=what,
                                task=(self.side or {}).get("label") or None)
                return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                               "permissionDecisionReason": stuck}}
        except Exception as e:
            log(f"[brain] couldn't tell whether it's going in circles: {e!r}")
        try:
            self.learned.before(str(tool_use_id), str(data.get("tool_name", "")), data.get("tool_input"))
        except Exception as e:
            log(f"[memory] couldn't look at the note first: {e!r}")
        return await _route(data, tool_use_id, context, vault_dir=self.cfg["vault_dir"], trail=self.trail,
                            allowed=self.allowed)

    async def _ran(self, data, tool_use_id, context) -> dict:
        """Hook: note what ran, and whether it brought in words from outside."""
        side = self.side or {}
        await _ran(data, tool_use_id, context, label=side.get("label", ""))
        try:
            tool, ti = str(data.get("tool_name", "")), data.get("tool_input") or {}
            self.loops.after(tool, ti, data.get("error") or data.get("tool_response"),
                             failed=data.get("hook_event_name") == "PostToolUseFailure")
            if risk.outside(tool, ti, self.cfg["vault_dir"]):
                self._outside = tool
                self.trail.outside = self.trail.outside or tool
            # a checkpoint or a task sums up all of its session; a turn of talk, only what it has just read
            self.learned.after(str(tool_use_id), by=side.get("label") or self.doing or "conversation",
                               outside=self._outside or (self.trail.outside if side or self.doing else ""))
            if side.get("on_ran"):
                failed = data.get("hook_event_name") == "PostToolUseFailure"
                side["on_ran"](tool, ti, (str(data.get("error") or "it failed")[:200]) if failed else "")
        except Exception as e:
            log(f"[brain] couldn't note what ran: {e!r}")
            self.trail.outside = self.trail.outside or "?"       # can't tell: be careful
        return {}

    async def _searched(self, data, tool_use_id, context) -> dict:
        """Hook: pages a web search returned can be opened without asking."""
        if data.get("tool_name") == "WebSearch":
            self.trail.searched(data.get("tool_input"), data.get("tool_response"))
        return {}

    async def start(self, resume: str | None = None) -> bool:
        """Connect. Returns True if an earlier conversation was resumed."""
        if resume:
            try:
                self._client = ClaudeSDKClient(options=self._options(resume))
                await self._client.connect()
                self.session_id = resume
                self.trail.resumed = True
                log(f"[brain] resumed session {resume[:8]}")
                return True
            except Exception as e:
                # a stale saved session must never brick the launch
                log(f"[brain] resume failed ({str(e)[:120]}); starting fresh")
                await self._safe_disconnect()
                try:                     # forget it, or every launch retries the dead session
                    if self.side is None and SESSION_FILE.read_text(encoding="utf-8").strip() == resume:
                        SESSION_FILE.unlink()
                except OSError:
                    pass
        self._client = ClaudeSDKClient(options=self._options(None))
        await self._client.connect()
        log("[brain] connected (fresh session)")
        return False

    async def ready(self, timeout: float = 20.0) -> None:
        """Wait for your connected accounts. A new session starts while they're
        still connecting, and one that looks at your calendar in its first
        breath would find no calendar there."""
        end = time.monotonic() + timeout
        while self._client is not None and time.monotonic() < end:
            try:
                status = await self._client.get_mcp_status()
            except Exception as e:
                log(f"[brain] can't tell which accounts are connected: {e!r}")
                return
            if not any(s.get("status") == "pending" for s in status.get("mcpServers") or []):
                return
            await asyncio.sleep(0.5)
        log("[brain] some connected accounts are still connecting; starting without them")

    async def _safe_disconnect(self) -> None:
        if self._client is not None:
            try:
                await asyncio.wait_for(self._client.disconnect(), 10)
            except Exception:
                pass
        self._client = None

    async def stop(self) -> None:
        await self._safe_disconnect()

    async def restart(self, *, fresh: bool = False) -> None:
        """Reconnect with the current settings. fresh=True drops the
        conversation; otherwise it picks up exactly where it was."""
        sid = None if fresh else self.session_id
        await self._safe_disconnect()
        self._dirty = False
        if fresh:
            self.session_id = None
            self.trail.reset()
            try:
                if self.side is None:
                    SESSION_FILE.unlink()
            except OSError:
                pass
        await self.start(sid)

    async def set_effort(self, effort: str, model: str | None = None) -> None:
        """Change depth (and optionally the model) mid-conversation; the
        session is resumed, so nothing said so far is lost."""
        self.effort = effort
        if model:
            self.model = model
        await self.restart()

    # ---- turns -----------------------------------------------------------------
    async def interrupt(self) -> None:
        if self._client is not None:
            try:
                await asyncio.wait_for(self._client.interrupt(), 5)
            except Exception:
                pass

    async def reset(self, timeout: float = 8.0) -> None:
        """Re-align the message pipe after an interrupted turn.

        The client has ONE message stream, and receive_response() stops at the
        first ResultMessage it sees; nothing pairs a query with its answer. A
        turn abandoned mid-stream leaves its tail (including its
        ResultMessage) buffered, so the next question would read the dead
        turn's ending and every answer after it would be one turn late. So:
        interrupt, then drain through the stale ResultMessage. If that can't
        be done, rebuild the session (resumed) rather than run desynced."""
        if self._client is None or not self._dirty:
            return
        await self.interrupt()

        async def drain() -> int:
            n = 0
            async for msg in self._client.receive_response():
                n += 1
                if type(msg).__name__ == "ResultMessage":
                    self._note_result(msg)
                    return n
            raise SessionEnded                # its process is gone: there's no ending to wait for

        try:
            n = await asyncio.wait_for(drain(), timeout)
            log(f"[brain] drained interrupted turn ({n} stale messages)")
            self._dirty = False
        except Exception as e:
            log(f"[brain] stream desynced ({type(e).__name__}); rebuilding the session")
            await self.restart()

    def _note_result(self, msg) -> None:
        sid = getattr(msg, "session_id", None)
        if sid:
            self.session_id = sid
        if sid and self.side is None:
            try:
                STATE_DIR.mkdir(parents=True, exist_ok=True)
                SESSION_FILE.write_text(sid, encoding="utf-8")
            except OSError:
                pass
        try:
            self.cost += float(getattr(msg, "total_cost_usd", 0) or 0)
        except (TypeError, ValueError):
            pass

    async def ask(self, text: str, along=None) -> AsyncIterator[tuple[str, object]]:
        """One turn. `along`: what you showed with it (shown.Shown). Yields ("say", sentence), ("tool", name), ("error", msg),
        ("retry", (why, how many times)) while Claude can't be reached, and
        finally ("done", ResultMessage).

        Claude Code's own process can die: the PC ran out of memory, or it
        crashed while nobody was talking. If that shows before anything has
        been said or done, it's started again and asked once more; halfway
        through, asking again could do something twice, so it's an error."""
        for again in (False, True):
            began = False
            try:
                async for item in self._ask(text, along):
                    began = began or item[0] in ("say", "tool", "done")
                    yield item
                return
            except Exception as e:
                if began or again:
                    raise
                log(f"[brain] the session had died ({str(e)[:120]!r}); starting it again")
                await self.restart()

    async def _ask(self, text: str, along=None) -> AsyncIterator[tuple[str, object]]:
        if self._client is None:
            raise SessionEnded("not connected")
        self._dirty, self._outside = True, ""
        self.loops.fresh()
        if along is None:
            await self._client.query(text)
        else:                                    # it may hold a page's or an email's words
            self._outside = "what you showed it"
            self.trail.outside = self.trail.outside or self._outside

            async def message():
                yield along.message(text)
            await self._client.query(message())
        stream = SentenceStream()
        saw_delta = False
        errored = False
        async for msg in self._client.receive_response():
            kind = type(msg).__name__
            if kind == "StreamEvent":
                if getattr(msg, "parent_tool_use_id", None):
                    continue      # a helper agent's inner monologue: not ours to speak
                ev = getattr(msg, "event", None) or {}
                et = ev.get("type")
                if et == "message_start":
                    saw_delta = False
                elif et == "content_block_delta":
                    d = ev.get("delta") or {}
                    if d.get("type") == "text_delta":
                        saw_delta = True
                        for s in stream.feed(d.get("text", "")):
                            yield "say", s
                elif et == "content_block_start":
                    block = ev.get("content_block") or {}
                    if block.get("type") in ("tool_use", "server_tool_use", "mcp_tool_use"):
                        tail = stream.flush()
                        if tail:
                            yield "say", tail
                        yield "tool", block.get("name", "")
                elif et == "content_block_stop":
                    # End of a text block (often right before a tool call):
                    # flush now, or the "one sec, checking" line would sit
                    # silent through the whole tool run.
                    tail = stream.flush()
                    if tail:
                        yield "say", tail
            elif kind == "AssistantMessage":
                if getattr(msg, "parent_tool_use_id", None):
                    continue
                err = getattr(msg, "error", None)
                if err:
                    # the CLI reports failures (auth, rate limits) as assistant
                    # text too; never read that aloud raw
                    texts = [getattr(b, "text", "") for b in getattr(msg, "content", []) or []]
                    errored = True
                    yield "error", " ".join(t for t in texts if t) or str(err)
                    continue
                if not saw_delta:
                    # complete messages with no deltas (slash-command replies)
                    for block in getattr(msg, "content", []) or []:
                        t = getattr(block, "text", None)
                        if t:
                            for s in stream.feed(t + " "):
                                yield "say", s
                    tail = stream.flush()
                    if tail:
                        yield "say", tail
            elif kind == "SystemMessage":
                data = getattr(msg, "data", None) or {}
                if data.get("subtype") == "api_retry":
                    yield "retry", (_RETRYING.get(str(data.get("error")), "offline" if not data.get("error_status")
                                                  else "busy"), int(data.get("attempt") or 0))
            elif kind == "RateLimitEvent":
                info = getattr(msg, "rate_limit_info", None)
                plan.note(info)
                if getattr(info, "status", "") == "rejected":
                    self.limit_until = float(getattr(info, "resets_at", None) or 0)
            elif kind == "ResultMessage":
                self._dirty = False
                self.turns += 1
                self._note_result(msg)
                tail = stream.flush()
                if tail:
                    yield "say", tail
                if getattr(msg, "is_error", False) and not errored:
                    yield "error", str(getattr(msg, "result", "") or getattr(msg, "subtype", "error"))
                yield "done", msg
                return
        raise SessionEnded("Claude Code stopped before it had finished")


def pre_allowed() -> set[str]:
    return set(READ_ONLY) | set(tools.TOOL_NAMES)


_RETRYING = {"authentication_failed": "signin", "billing_error": "limit"}     # its own words for why it's trying again
_KINDS = (
    ("busy", re.compile(r"not your usage limit|overloaded|\b(500|502|503|504|529)\b|server-side issue|temporarily limiting")),
    ("signin", re.compile(r"authenticat|logged in|oauth|\blogin\b|invalid api key|\b401\b")),
    ("limit", re.compile(r"usage|hit your .*limit|limit reached|out of .*credit|credit balance")),
    ("busy", re.compile(r"rate.?limit|too many requests|\b429\b")),
    ("offline", re.compile(r"econn|enotfound|eai_again|etimedout|enetunreach|ehostunreach|getaddrinfo|fetch failed|"
                           r"connection (refused|error|reset|closed|dropped)|unable to connect|network|"
                           r"can.?t reach|timed out|socket")),
)


def trouble(msg: str) -> str:
    """What kind of failure this is: "signin", "limit" (the plan's usage
    limit), "busy" (Claude's end, and it passes), "offline" (this end) or ""
    (anything else)."""
    low = str(msg or "").lower()
    return next((kind for kind, words in _KINDS if words.search(low)), "")


async def one_turn(brain, text: str, tag: str) -> tuple[bool, str, str]:
    """One turn nobody hears. Returns (ok, its last reply, error): what it
    muttered between tools on the way isn't part of the answer."""
    said, last, ok, err = [], "", False, ""
    async for kind, val in brain.ask(text):
        if kind == "say":
            said.append(val)
        elif kind == "tool":
            last, said = " ".join(said) or last, []
            log(f"[{tag}] tool {val}")
        elif kind == "error":
            err = str(val)[:300]
        elif kind == "done":
            ok = not err and not getattr(val, "is_error", False)
    return ok, " ".join(said) or last, err


async def _route(data, tool_use_id, context, vault_dir: str = "", trail: Trail | None = None,
                 allowed: set[str] | None = None) -> dict:
    """Hook: Chronos's gate is the only judge. Claude Code approves a few
    tools on its own (the browser extension's tab housekeeping, for one);
    this sends every call that isn't on Chronos's pre-approved list to the
    gate instead, where risk.py decides and the action log records it. So
    does a pre-approved tool about to read something private or open an
    unfamiliar web address."""
    tool = str(data.get("tool_name", ""))
    if tool in (pre_allowed() if allowed is None else allowed):
        try:
            r = risk.classify(tool, data.get("tool_input"), vault_dir=vault_dir, trail=trail)
            if r.tier == risk.LOW:
                return {}
        except Exception as e:           # can't tell: ask
            log(f"[perm] couldn't judge {tool}: {e!r}")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                   "permissionDecisionReason": "Chronos's permission gate decides"}}


async def _ran(data, tool_use_id, context, label: str = "") -> dict:
    """Hook: one action-log line per tool that ran. Never blocks or changes
    anything; a logging failure must not cost a turn."""
    try:
        failed = data.get("hook_event_name") == "PostToolUseFailure"
        tool = str(data.get("tool_name", ""))
        activity.record("tool", tool=tool, summary=activity.summarize(tool, data.get("tool_input")),
                        ok=not failed, error=str(data.get("error") or "")[:300] if failed else None,
                        ms=data.get("duration_ms"), helper=bool(data.get("agent_id")), task=label or None)
    except Exception as e:
        log(f"[activity] hook failed: {e!r}")
    return {}


def _within(path: str, root: Path) -> bool:
    try:
        return Path(path).resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


def saved_session(max_age_hours: float = 0) -> str | None:
    """The last conversation's id, if it is recent enough to pick back up.
    Older than that, Chronos starts fresh and leans on the vault instead: a
    weeks-old thread is stale context, not continuity."""
    try:
        if max_age_hours and time.time() - SESSION_FILE.stat().st_mtime > max_age_hours * 3600:
            return None
        sid = SESSION_FILE.read_text(encoding="utf-8").strip()
        return sid or None
    except OSError:
        return None
