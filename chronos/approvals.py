"""Remembered approvals: say yes once, and the same kind of thing isn't asked again.

Only medium-risk actions are remembered: reading one of your connected
accounts, running an ordinary command, editing files in a folder, opening an
app, looking at the screen. High-risk ones (sending, deleting, installing,
typing into other apps, setting up a routine) are asked every time, by
design. Background work never uses these: only you, in a conversation.

"The same kind" is deliberately specific:
  - a connected account: that account, for reading (yes to reading Gmail
    covers every Gmail read; not Calendar, and never sending)
  - a command: only a short list that just looks, or that git can undo (yes
    to `git status` covers `git status`), and only when it stands alone.
    Anything that could run other code (python, node, npm, powershell, a
    script) is asked every time: a yes to one python command says nothing
    about the next one
  - a file edit: that folder
  - opening something, or reading a web page: that app, or that website
  - closing a window: that window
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
from chronos.log import log


# Commands a yes can cover from then on: they only show something.
_LOOKS = {"dir", "ls", "gci", "get-childitem", "gi", "get-item", "tree", "test-path", "pwd", "get-location", "where",
          "which", "type", "cat", "gc", "get-content", "findstr", "select-string", "sls", "head", "tail", "wc",
          "echo", "write-output", "ver", "hostname", "whoami", "systeminfo", "tasklist", "get-process", "gps",
          "get-volume", "get-psdrive", "get-computerinfo", "get-date", "ipconfig"}
_GIT = {"status", "log", "diff", "show", "branch", "add", "commit", "ls-files", "blame", "rev-parse"}
# One command and its words. No new lines, chains, pipes, redirects, brackets
# or backticks: each of those can carry a second command.
_ALONE = re.compile(r"^[\w \t./\\:~*?\"'=,+@#%$-]+$")
_GIT_RUNS = re.compile(r"\s(-c|-C|-o|-O|--(output|ext-diff|textconv|exec|upload-pack|git-dir|work-tree|config-env|"
                       r"open-files-in-pager)\b)")


def _command(cmd: str) -> str | None:
    """The part of a command a yes can be remembered for, or None."""
    text = (cmd or "").strip()
    if not _ALONE.match(text):
        return None
    words = text.split()
    prog = words[0].lower()
    if prog in ("git", "git.exe"):
        return f"git {words[1]}" if len(words) > 1 and words[1] in _GIT and not _GIT_RUNS.search(text) else None
    prog = re.sub(r"\.(exe|com)$", "", prog)
    return prog if prog in _LOOKS else None        # a path to a program never matches: only the plain name


def _still_good(key: str) -> bool:
    """Approvals given under the earlier, broader rules are dropped."""
    k, _, v = key.partition(":")
    if k == "cmd":
        return v in _LOOKS or (v.startswith("git ") and v[4:] in _GIT)
    return key not in ("tool:mcp__chronos__window", "tool:mcp__claude-in-chrome__navigate", "tool:WebFetch")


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
            return "read:the calendars I watch" if server == "chronos" else f"read:{server}"
        if server == "chronos" and name in ("open_app", "open"):
            target = str(ti.get("name") or ti.get("app") or ti.get("target") or ti.get("url") or "").strip().lower()
            host = urlsplit(target).hostname if "://" in target else None
            return f"open:{host or target}" if (host or target) else None
        if server == "chronos" and name == "window":
            window = " ".join(str(ti.get("window") or "").lower().split())
            return f"close:{window}" if window else None
        if server == "chronos" and name in ("move_files", "undo_files"):
            return None                              # each list of files is its own question
        if server == "claude-in-chrome" and name == "navigate":
            url = str(ti.get("url") or "")
            host = urlsplit(url if "://" in url else "https://" + url).hostname
            return f"browse:{host}" if host and "." in host else f"tool:{tool}:history"
        return f"tool:{tool}"
    if tool == "WebFetch":
        host = urlsplit(str(ti.get("url") or "")).hostname
        return f"web:{host}" if host else None
    if tool in ("Bash", "PowerShell"):
        what = _command(str(ti.get("command", "")))
        return f"cmd:{what}" if what else None
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = str(ti.get("file_path") or ti.get("notebook_path") or "")
        if not path:
            return None
        return "edit:" + os.path.dirname(risk._norm(path))
    if tool == "ReadMcpResourceTool":
        return f"read:{ti.get('server') or 'resource'}"
    return f"tool:{tool}"


def describe(key: str) -> str:
    """A remembered approval in plain words."""
    k, _, v = key.partition(":")
    if v == "mcp__chronos__read_window":
        return "reading what's in a window"
    return {"read": f"reading {v.replace('claude_ai_', '').replace('_', ' ')}",
            "cmd": f"running {v}", "edit": f"editing files in {v}", "open": f"opening {v}",
            "close": f"closing {v}", "web": f"reading pages on {v}", "browse": f"opening {v} in your browser",
            "tool": f"using {v.split('__')[-1].replace('_', ' ')}"}.get(k, key)


class Approvals:
    def __init__(self, path: Path):
        self.path = Path(path)

    def _read(self, to_change: bool = False) -> dict:
        """Unreadable means nothing is approved. But never write that back
        (to_change): the file may only be busy."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (FileNotFoundError, ValueError):
            return {}
        except OSError:
            if to_change:
                raise
            return {}

    def has(self, key: str | None) -> bool:
        return bool(key) and key in self._read()

    def add(self, key: str | None, what: str = "") -> None:
        if not key:
            return
        try:
            data = self._read(to_change=True)
            if key in data:
                return
            data[key] = {"since": time.time(), "first": what[:200]}
            self._save(data)
        except OSError as e:                 # it'll simply ask again
            log(f"[approvals] couldn't save: {e!r}")

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def all(self) -> dict:
        return self._read()

    def drop(self, key: str) -> bool:
        """Ask about this one again."""
        data = self._read(to_change=True)
        if key not in data:
            return False
        del data[key]
        self._save(data)
        return True

    def tidy(self) -> int:
        """Drop approvals the current rules wouldn't have given."""
        try:
            data = self._read(to_change=True)
            keep = {k: v for k, v in data.items() if _still_good(k)}
            if len(keep) < len(data):
                self._save(keep)
            return len(data) - len(keep)
        except OSError as e:                 # has() still goes by the current rules
            log(f"[approvals] couldn't tidy: {e!r}")
            return 0

    def clear(self) -> int:
        n = len(self._read())
        try:
            self.path.unlink()
        except OSError:
            pass
        return n
