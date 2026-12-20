"""The spoken permission gate: how Chronos describes what it wants out loud,
and what counts as a yes. How risky each call is lives in risk.py.

The model is not the security boundary; this file and risk.py are.
Read-only tools never reach the gate (they're pre-allowed). Writes into the
memory vault pass silently, because remembering is Chronos's job.
Everything else is asked, and only an exact yes approves; high-risk calls
are asked even after "stop asking for permission".
"""
from __future__ import annotations

import os
from urllib.parse import urlparse

from chronos import risk as risk_mod
from chronos.speech import normalize

# Pre-approved: looking, searching, reading the web, planning, and Chronos's
# own tools. Nothing here changes anything on the machine.
READ_ONLY = risk_mod.READ_ONLY

# Exact matches only. Prefixes turn "yesterday" and "yes or no" into consent.
YES = {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "go ahead", "do it",
       "go for it", "yes please", "yes go ahead", "approve", "approved",
       "allow", "allow it", "allowed", "granted", "permission granted",
       "you may", "confirmed", "affirmative", "proceed", "please do",
       "yes do it", "sounds good", "y"}
DETAILS = {"details", "detail", "what exactly", "show me", "tell me more",
           "more detail", "more details", "whats the command", "read it"}

_MEMORY_WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


def is_yes(text: str) -> bool:
    return normalize(text) in YES


def wants_details(text: str) -> bool:
    return normalize(text) in DETAILS


def _inside(path: str, root: str) -> bool:
    if not path or not root:
        return False
    try:
        p = os.path.realpath(path)
        r = os.path.realpath(root)
        return os.path.commonpath([os.path.normcase(p), os.path.normcase(r)]) == os.path.normcase(r)
    except ValueError:   # different drives on Windows
        return False


def silent_allow(tool: str, tool_input: dict, vault_dir: str) -> bool:
    """Memory writes don't need a spoken yes."""
    if tool in _MEMORY_WRITE_TOOLS:
        path = (tool_input or {}).get("file_path") or (tool_input or {}).get("notebook_path") or ""
        return _inside(path, vault_dir)
    return False


def ask_line(what: str, r: "risk_mod.Risk") -> str:
    """The spoken question. High-risk asks say why they're high-risk."""
    if r.tier == risk_mod.HIGH:
        return f"Quick check, this one {r.reason}: I want to {what}. Okay?"
    return f"Quick check: I want to {what}. Okay?"


def _name(path: str) -> str:
    return os.path.basename(str(path).rstrip("/\\")) or "a file"


def describe(tool: str, tool_input: dict) -> tuple[str, str]:
    """(what to SAY, the full literal detail for the face and the log)."""
    ti = tool_input or {}
    if tool == "Bash" or tool == "PowerShell":
        cmd = str(ti.get("command", ""))
        desc = str(ti.get("description") or "").strip().rstrip(".")
        spoken = f"run a command to {desc[0].lower() + desc[1:]}" if desc else "run a command"
        return spoken, cmd
    if tool in ("Write",):
        return f"create {_name(ti.get('file_path', ''))}", str(ti.get("file_path", ""))
    if tool in ("Edit", "MultiEdit", "NotebookEdit"):
        p = ti.get("file_path") or ti.get("notebook_path") or ""
        return f"edit {_name(p)}", str(p)
    if tool == "WebFetch":
        host = urlparse(str(ti.get("url", ""))).hostname or "a website"
        return f"open a page on {host}", str(ti.get("url", ""))
    if tool in ("Task", "Agent"):
        d = str(ti.get("description") or "a task")
        return f"send a helper agent to {d}", str(ti.get("prompt", ""))[:1500]
    if tool.startswith("mcp__"):
        parts = tool.split("__")
        server, name = (parts[1], parts[-1]) if len(parts) >= 3 else ("", tool)
        return f"use {name.replace('_', ' ')} from {server}", repr(ti)[:1500]
    return f"use the {tool} tool", repr(ti)[:1500]
