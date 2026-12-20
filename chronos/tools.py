"""Chronos's own tools, served over MCP.

Claude Code already brings the hands (files, shell, web). These are the few
things only Chronos can do: keep time, hold reminders, put something on the
face for you to read instead of hear, and search its own memory.

One implementation, two doors: `python -m chronos mcp` serves them over stdio
(registered in .mcp.json, so typed `claude` sessions get them too), and the
voice session connects to the same server.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Annotated

from claude_agent_sdk import ToolAnnotations, create_sdk_mcp_server, tool

from chronos import clock
from chronos.config import STATE_DIR, load
from chronos.reminders import RecurrenceError, ReminderStore

CFG = load()
TZ = clock.zone(CFG.get("timezone"))
STORE = ReminderStore(STATE_DIR / "reminders.json")
FACE_FILE = STATE_DIR / "face.json"


def _text(msg: str, error: bool = False) -> dict:
    out = {"content": [{"type": "text", "text": msg}]}
    if error:
        out["is_error"] = True
    return out


@tool("current_time", "The exact local date, time and timezone right now.",
      {}, annotations=ToolAnnotations(readOnlyHint=True))
async def current_time(args):
    now = clock.now(TZ)
    return _text(f"{now.strftime('%A, %B')} {now.day}, {now.year}, "
                 f"{clock.spoken_time(now)} {now.strftime('%Z')} "
                 f"(ISO {now.isoformat(timespec='minutes')}, zone {CFG.get('timezone') or 'system local'})")


@tool("set_reminder",
      "Schedule a spoken reminder. Chronos says it out loud when it comes due "
      "(or at the next launch if the voice line is off). Asking twice for the "
      "same reminder is safe; it won't double-book.",
      {"text": Annotated[str, "What to remind them about, phrased as you'll say it, e.g. 'stretch and drink water'"],
       "when": Annotated[str, "Local ISO 8601 time like 2026-10-23T17:30, or relative like 'in 20 minutes' / '+1h30m'"],
       "repeat": Annotated[str, "Optional: daily, hourly, weekdays, weekly:monday,friday, every:30m. Empty for once."]})
async def set_reminder(args):
    now = clock.now(TZ)
    try:
        due = clock.parse_when(args.get("when", ""), now)
        rem, created = STORE.add(args.get("text", ""), due, args.get("repeat") or None, now=now)
    except (ValueError, RecurrenceError, TimeoutError) as e:
        return _text(f"Couldn't set it: {e}", error=True)
    when = clock.spoken_when(rem.due_dt.astimezone(TZ), now)
    rep = f", repeating {rem.repeat}" if rem.repeat else ""
    verb = "Set" if created else "Already had it"
    return _text(f"{verb}: reminder #{rem.id} '{rem.text}' {when}{rep}.")


@tool("list_reminders", "Every scheduled reminder, soonest first.",
      {}, annotations=ToolAnnotations(readOnlyHint=True))
async def list_reminders(args):
    now = clock.now(TZ)
    items = STORE.all()
    if not items:
        return _text("No reminders scheduled.")
    lines = [f"#{r.id} '{r.text}' {clock.spoken_when(r.due_dt.astimezone(TZ), now)}"
             + (f" (repeats {r.repeat})" if r.repeat else "") for r in items]
    return _text("\n".join(lines))


@tool("cancel_reminder", "Cancel one reminder by its number.",
      {"id": Annotated[int, "The reminder number from list_reminders"]})
async def cancel_reminder(args):
    try:
        gone = STORE.cancel(int(args.get("id")))
    except (TypeError, ValueError, TimeoutError) as e:
        return _text(f"Couldn't cancel: {e}", error=True)
    if not gone:
        return _text("No reminder with that number.", error=True)
    return _text(f"Cancelled #{gone.id} '{gone.text}'.")


def post_to_face(path: str, payload: dict, timeout: float = 3.0) -> bool:
    """Talk to the running face server, if there is one."""
    try:
        info = json.loads(FACE_FILE.read_text(encoding="utf-8"))
        req = urllib.request.Request(
            f"http://127.0.0.1:{int(info['port'])}{path}",
            data=json.dumps(payload).encode(), method="POST",
            headers={"Content-Type": "application/json",
                     "X-Chronos-Token": info["token"]})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return 200 <= r.status < 300
    except (OSError, ValueError, KeyError, urllib.error.URLError):
        return False


@tool("show_on_screen",
      "Put text on Chronos's face for the person to READ: code, a link, a "
      "table, steps, figures, anything that is bad to hear. Plain text or "
      "light markdown. Then just say it's on screen.",
      {"title": Annotated[str, "A short heading"],
       "text": Annotated[str, "The content to display"]})
async def show_on_screen(args):
    ok = post_to_face("/card", {"title": str(args.get("title", ""))[:120],
                                "text": str(args.get("text", ""))[:6000]})
    if ok:
        return _text("Shown on the face.")
    return _text("The face isn't open right now, so nothing was shown. "
                 "Give the content in your reply instead.", error=True)


@tool("memory_search",
      "Search long-term memory: every note in the vault and every past voice conversation. "
      "Use it before answering anything about earlier decisions, people, projects, preferences "
      "or what was said before, and before creating a note, so you update the existing one "
      "instead of writing a duplicate. It is keyword search with stemming, not meaning-based: "
      "if the first try finds nothing, try other words or a name. Each result says which note or "
      "conversation it came from; Read that file for the full context. If nothing matches, say "
      "it isn't in memory. Never fill the gap with a guess.",
      {"type": "object",
       "properties": {
           "query": {"type": "string", "description": "Words to look for, e.g. 'voice engine decision' or a "
                                                      "person's name. Put an exact phrase in double quotes."},
           "scope": {"type": "string", "enum": ["all", "notes", "conversations"],
                     "description": "Where to look (default all)"},
           "limit": {"type": "integer", "minimum": 1, "maximum": 15, "description": "Results to return (default 8)"}},
       "required": ["query"]},
      annotations=ToolAnnotations(readOnlyHint=True))
async def memory_search(args):
    import asyncio

    from chronos import memory
    query = str(args.get("query", "")).strip()
    if not query:
        return _text("Give me some words to search for.", error=True)
    index = memory.index_for(CFG["vault_dir"])
    try:
        hits = await asyncio.to_thread(index.search, query, int(args.get("limit") or 8),
                                       str(args.get("scope") or "all"))
    except Exception as e:                     # a broken cache must never break the turn
        return _text(f"Memory search failed ({e}); search the vault with Grep instead.", error=True)
    if not hits:
        return _text(f"Nothing in memory matches {query!r}. Try other words before concluding it isn't there.")
    return _text(f"{len(hits)} match{'es' if len(hits) != 1 else ''} for {query!r}, best first:\n"
                 + memory.format_hits(hits))


ALL_TOOLS = [current_time, set_reminder, list_reminders, cancel_reminder, show_on_screen, memory_search]
TOOL_NAMES = [f"mcp__chronos__{t.name}" for t in ALL_TOOLS]


def server_config():
    return create_sdk_mcp_server(name="chronos", version="1.0.0", tools=ALL_TOOLS)


def serve_stdio() -> None:
    """`python -m chronos mcp`: the same tools for any MCP client."""
    import anyio
    from mcp.server.stdio import stdio_server

    from chronos import log
    log.QUIET = True
    server = server_config()["instance"]

    async def main():
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(main)
