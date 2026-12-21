"""Remembered approvals: say yes once, and the same kind of thing isn't asked again.

Only medium-risk actions are remembered: reading one of your connected
accounts, running an ordinary command, editing files in a folder, opening an
app, looking at the screen. High-risk ones (sending, deleting, installing,
typing into other apps, setting up a routine) are asked every time, by
design. Background work never uses these: only you, in a conversation.

"The same kind" is deliberately specific:
  - a connected account: that account, for reading (yes to reading Gmail
    covers every Gmail read; not Calendar, and never sending)
  - a command: that program (yes to `git status` covers git; not `npm`)
  - a file edit: that folder
  - opening something: that app, or that website
  - anything else: that tool
They're kept in state/approvals.json. Say "forget my approvals" to clear
them; every remembered allow is in Activity as "remembered".
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from chronos import risk


def _program(command: str) -> str:
    """The program a shell command runs first: `git status` -> git."""
    text = (command or "").strip()
    text = re.sub(r"^(?:&\s*|\.\s+|cmd(?:\.exe)?\s+/c\s+)", "", text, flags=re.I)
    m = re.match(r'\s*(?:"([^"]+)"|\'([^\']+)\'|(\S+))', text)
    if not m:
        return ""
    word = (m.group(1) or m.group(2) or m.group(3) or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    return re.sub(r"\.(exe|cmd|bat|com|ps1)$", "", word)


def kind(tool: str, tool_input: dict | None, r: risk.Risk) -> str | None:
    """What counts as "the same thing" for this call, or None when it
    can never be remembered."""
    if r.tier != risk.MEDIUM:
        return None
    ti = tool_input or {}
    if tool.startswith("mcp__"):
        parts = tool.split("__")
        server, name = (parts[1], parts[-1]) if len(parts) >= 3 else ("", tool)
        if r.reason == risk.ACCOUNT_READ:
            return f"read:{server}"
        if server == "chronos" and name in ("open_app", "open"):
            target = str(ti.get("name") or ti.get("app") or ti.get("target") or ti.get("url") or "").strip().lower()
            host = urlsplit(target).hostname if "://" in target else None
            return f"open:{host or target}" if (host or target) else None
        return f"tool:{tool}"
    if tool in ("Bash", "PowerShell"):
        prog = _program(str(ti.get("command", "")))
        if not prog or (";" in ti.get("command", "") or "&&" in ti.get("command", "") or "|" in ti.get("command", "")):
            # a chain of commands is judged as a whole each time
            return None
        return f"cmd:{prog}"
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = str(ti.get("file_path") or ti.get("notebook_path") or "")
        if not path:
            return None
        return "edit:" + os.path.normcase(os.path.dirname(os.path.abspath(path)))
    if tool == "ReadMcpResourceTool":
        return f"read:{ti.get('server') or 'resource'}"
    return f"tool:{tool}"


def describe(key: str) -> str:
    """A remembered approval in plain words."""
    k, _, v = key.partition(":")
    return {"read": f"reading {v.replace('claude_ai_', '').replace('_', ' ')}",
            "cmd": f"running {v}", "edit": f"editing files in {v}", "open": f"opening {v}",
            "tool": f"using {v.split('__')[-1].replace('_', ' ')}"}.get(k, key)


class Approvals:
    def __init__(self, path: Path):
        self.path = Path(path)

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def has(self, key: str | None) -> bool:
        return bool(key) and key in self._read()

    def add(self, key: str | None, what: str = "") -> None:
        if not key:
            return
        data = self._read()
        if key in data:
            return
        data[key] = {"since": time.time(), "first": what[:200]}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def all(self) -> dict:
        return self._read()

    def clear(self) -> int:
        n = len(self._read())
        try:
            self.path.unlink()
        except OSError:
            pass
        return n
