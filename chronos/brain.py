"""The brain: one warm Claude Code session for the whole voice line.

A single ClaudeSDKClient stays connected, so there is no process spawn or
context reload per turn. Partial-message streaming means each sentence is
handed to the mouth the moment it completes; Chronos starts talking while
the rest of the thought is still forming.

The session runs in the project root, so CLAUDE.md there (who Chronos is)
loads exactly as it does in a typed `claude` session. Same agent, two doors.
"""
from __future__ import annotations

import asyncio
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

from chronos import activity, risk, tools
from chronos.config import BROWSER_NOTE, ROOT, STATE_DIR, VOICE_DISCIPLINE
from chronos.gate import READ_ONLY
from chronos.log import log
from chronos.speech import SentenceStream
from chronos.trail import Trail

SESSION_FILE = STATE_DIR / "session.txt"


class Brain:
    def __init__(self, cfg: dict, can_use_tool=None):
        self.cfg = cfg
        self.model = cfg["model"]
        self.effort = cfg.get("effort") or None
        self._can_use_tool = can_use_tool
        self.trail = Trail()             # where this conversation's web addresses came from
        self._client: ClaudeSDKClient | None = None
        self.session_id: str | None = None
        # True while a query's response hasn't been read through its
        # ResultMessage, i.e. the shared message pipe may hold leftovers.
        self._dirty = False
        self.turns = 0
        self.cost = 0.0

    # ---- lifecycle -----------------------------------------------------------
    def _options(self, resume: str | None) -> ClaudeAgentOptions:
        dirs = [d for d in [self.cfg["vault_dir"], *self.cfg.get("extra_dirs", [])]
                if d and not _within(d, ROOT)]
        # Your real Chrome (Claude in Chrome) only when switched on in Settings;
        # said explicitly either way, so a Claude Code default can't turn it on.
        chrome = bool(self.cfg.get("chrome_browser"))
        prompt = VOICE_DISCIPLINE + (BROWSER_NOTE if chrome else "")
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
            allowed_tools=sorted(pre_allowed()),
            mcp_servers={"chronos": tools.server_config()},
            # The action log sees every tool that actually ran, including the
            # pre-approved read-only ones that never reach the gate.
            hooks={"PreToolUse": [HookMatcher(hooks=[self._route])],
                   "PostToolUse": [HookMatcher(hooks=[_ran, self._searched])],
                   "PostToolUseFailure": [HookMatcher(hooks=[_ran])]},
            add_dirs=dirs,
            resume=resume,
            stderr=lambda line: log(f"[cli] {line.rstrip()}"),
        )

    async def _route(self, data, tool_use_id, context) -> dict:
        return await _route(data, tool_use_id, context, vault_dir=self.cfg["vault_dir"], trail=self.trail)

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
                log(f"[brain] resumed session {resume[:8]}")
                return True
            except Exception as e:
                # a stale saved session must never brick the launch
                log(f"[brain] resume failed ({str(e)[:120]}); starting fresh")
                await self._safe_disconnect()
                try:                     # forget it, or every launch retries the dead session
                    if SESSION_FILE.read_text(encoding="utf-8").strip() == resume:
                        SESSION_FILE.unlink()
                except OSError:
                    pass
        self._client = ClaudeSDKClient(options=self._options(None))
        await self._client.connect()
        log("[brain] connected (fresh session)")
        return False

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
                    break
            return n

        try:
            n = await asyncio.wait_for(drain(), timeout)
            log(f"[brain] drained interrupted turn ({n} stale messages)")
            self._dirty = False
        except Exception:
            log("[brain] stream desynced; rebuilding the session")
            await self.restart()

    def _note_result(self, msg) -> None:
        sid = getattr(msg, "session_id", None)
        if sid:
            self.session_id = sid
            try:
                STATE_DIR.mkdir(parents=True, exist_ok=True)
                SESSION_FILE.write_text(sid, encoding="utf-8")
            except OSError:
                pass
        try:
            self.cost += float(getattr(msg, "total_cost_usd", 0) or 0)
        except (TypeError, ValueError):
            pass

    async def ask(self, text: str) -> AsyncIterator[tuple[str, object]]:
        """One turn. Yields ("say", sentence), ("tool", name), ("error", msg),
        and finally ("done", ResultMessage)."""
        assert self._client is not None, "brain not started"
        self._dirty = True
        await self._client.query(text)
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


def pre_allowed() -> set[str]:
    return set(READ_ONLY) | set(tools.TOOL_NAMES)


async def _route(data, tool_use_id, context, vault_dir: str = "", trail: Trail | None = None) -> dict:
    """Hook: Chronos's gate is the only judge. Claude Code approves a few
    tools on its own (the browser extension's tab housekeeping, for one);
    this sends every call that isn't on Chronos's pre-approved list to the
    gate instead, where risk.py decides and the action log records it. So
    does a pre-approved tool about to read something private or open an
    unfamiliar web address."""
    tool = str(data.get("tool_name", ""))
    if tool in pre_allowed():
        try:
            r = risk.classify(tool, data.get("tool_input"), vault_dir=vault_dir, trail=trail)
            if r.tier == risk.LOW:
                return {}
        except Exception as e:           # can't tell: ask
            log(f"[perm] couldn't judge {tool}: {e!r}")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                   "permissionDecisionReason": "Chronos's permission gate decides"}}


async def _ran(data, tool_use_id, context) -> dict:
    """Hook: one action-log line per tool that ran. Never blocks or changes
    anything; a logging failure must not cost a turn."""
    try:
        failed = data.get("hook_event_name") == "PostToolUseFailure"
        tool = str(data.get("tool_name", ""))
        activity.record("tool", tool=tool, summary=activity.summarize(tool, data.get("tool_input")),
                        ok=not failed, error=str(data.get("error") or "")[:300] if failed else None,
                        ms=data.get("duration_ms"), helper=bool(data.get("agent_id")))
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
