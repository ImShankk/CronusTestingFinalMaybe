"""Remembered approvals: say yes once, and the same kind of thing isn't asked again.

Only medium-risk actions are remembered: reading one of your connected
accounts, running an ordinary command, editing files in a folder, opening an
app, looking at the screen. High-risk ones (sending, deleting, installing,
typing into other apps, setting up a routine) are asked every time, by
design. Background work never uses these: only you, in a conversation.

"The same kind" is deliberately specific:
  - a connected account: that account, for reading (yes to reading Gmail
    covers every Gmail read; not Calendar, and never sending)
  - a command: only a list that just looks, or that git can undo (yes to
    `git status` covers `git status`), and only when it stands alone or its
    output is sorted, filtered or cut short. Reading "*.json" isn't covered:
    that could be any file, private ones too.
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
          "get-volume", "get-psdrive", "get-computerinfo", "get-date", "ipconfig", "grep", "rg", "find", "diff", "du", "df",
          "more", "sort", "date", "uptime", "free", "ps", "uname", "netstat", "driverquery", "nvidia-smi",
          "get-ciminstance", "gcim", "get-wmiobject", "gwmi", "get-service", "gsv", "get-disk", "get-physicaldisk",
          "get-partition", "get-netadapter", "get-netipaddress", "get-nettcpconnection", "get-hotfix", "get-winevent",
          "get-eventlog", "get-command", "gcm", "get-startapps", "get-appxpackage", "get-scheduledtask", "get-counter",
          "get-timezone", "get-filehash", "get-pnpdevice", "get-printer"}
# What may follow a | : it only sorts, filters, counts or lays out what came before.
_SHAPES = {"sort-object", "sort", "select-object", "select", "where-object", "where", "measure-object", "measure",
           "group-object", "group", "format-table", "ft", "format-list", "fl", "format-wide", "out-string", "convertto-json",
           "convertto-csv", "get-unique", "select-string", "sls", "findstr", "find", "grep", "rg", "head", "tail", "wc", "cut",
           "tr", "nl", "more"}
# ...except when told to run something, or to write to a file
_NOT_ONLY = {"find": r"\s-(exec|ok|delete|fprint|fls|files0)|^find(\.exe)?\s+(/\w+\s+)*\"[^\"]*\"\s+\S",   # (Windows' own reads files)
             "sort": r"\s(-\w*o|--o|/o|--c|-S|-T)",
             "date": r"\s(-s|--set|\d|-u\s+\d)", "nvidia-smi": r"\s(?!-L\b|-q\b|--(query|format|list|help)|-i\b|\d|[\w.]+(,|$))\S",
             "tail": r"\s(-\w*f|--f|--retry)",
             # ...or to print whatever is in a whole folder, which can hold keys (Chronos's own are in state/)
             "grep": r"\s(-\w*r|--(r|deref))", "diff": r"\s(-\w*r|--r)", "findstr": r"\s/\w*s.*(\*\.(?!txt|md|csv|log|py)|\*[\s\"']|\*$)",
             "rg": r"\s(--(pre|hostname-bin|no-ignore|hidden|unrest|search-z)|-\w*[gu.z]|--i?glob|\S*\bstate\b)",
             "ps": r"\s(?!(aux|-ef|-e|-a|-f)(\s|$))\S"}
# These print what's in a file. A name with a * in it can turn out to be any file at all,
# Chronos's own keys too (st*/f*.json), so only ordinary documents may be named that way.
_READS = {"cat", "type", "head", "tail", "get-content", "gc", "select-string", "sls", "findstr", "grep", "rg", "sort", "diff", "more",
          "nl", "cut", "fc", "comm", "tac", "less", "bat", "format-hex", "get-filehash", "strings", "od", "xxd", "hexdump"}
_WILD = re.compile(r"[*?]|\[[^\]]*\]")
_DOCUMENTS = re.compile(r"^(?:[^*?\[]*[\\/])?[\w -]*\*?[\w -]*\.(?:txt|md|csv|tsv|log|py|js|ts|html|css|c|h|cpp|cs|java|rs|go|tex|srt)$", re.I)
_QUOTED = re.compile(r"\"[^\"]*\"|'[^']*'")
# The environment is where programs are handed their passwords.
_ENVIRONMENT = re.compile(r"environment|startinfo", re.I)
_LISTS_FILES = {"dir", "ls", "gci", "get-childitem", "gi", "get-item", "find", "where", "which", "tree"}
# {$_.CPU -gt 10} and @{n='MB'; e={[math]::Round($_.WS / 1MB)}}: a property and some
# sums. No brackets after a name: that would call something.
_SUM = (r"\{(?:\s|\$_\.\w+\b(?!\s*\()|\[math\]::(?:round|floor|ceiling)(?=\()|\(get-date\)\.add(?:days|hours|minutes|months)(?=\()"
        r"|\$(?:true|false|null)\b|-(?:gt|lt|ge|le|eq|ne|like|notlike|match|notmatch|and|or|not)\b|\d+(?:\.\d+)?(?:[kmgt]b)?\b"
        r"|'[\w .:*/\\-]*'|\"[\w .:*/\\-]*\"|[-+*/(),])+\}")
_SUMS = re.compile(r"@\{\s*(?:n|name|l|label)\s*=\s*(?:'[\w ()%/.-]*'|\"[\w ()%/.-]*\")\s*;\s*(?:e|expression)\s*=\s*" + _SUM +
                   r"\s*\}|" + _SUM, re.I)
_VERSION = re.compile(r"^(python3?|py|node|npm|pip3?|git|java|dotnet|cargo|rustc|go|ffmpeg|code|docker|gcc|pwsh)(\.exe)? "
                      r"(--version|-version|version)$", re.I)
VERSION = "version checks"
_GIT = {"status", "log", "diff", "show", "branch", "add", "commit", "ls-files", "blame", "rev-parse"}
# One command and its words. No new lines, chains, pipes, redirects, brackets
# or backticks: each of those can carry a second command.
_ALONE = re.compile(r"^[\w \t./\\:~*?\"'=,+@#%$-]+$")
_GIT_RUNS = re.compile(r"\s(-c|-C|-o|-O|--(output|ext-diff|textconv|exec|upload-pack|git-dir|work-tree|config-env|no-index|"
                       r"open-files-in-pager)\b)")


def _command(cmd: str) -> str | None:
    """The part of a command a yes can be remembered for, or None."""
    text = (cmd or "").strip()
    if _VERSION.match(text):
        return VERSION
    if _ENVIRONMENT.search(text):
        return None
    first, *rest = _SUMS.sub("a", text).split("|")      # (a | in quotes splits too, and then nothing matches)
    prog = _looks(first)
    if prog in _LISTS_FILES and any(re.match(r"\s*(select-string|sls)\b", r, re.I) for r in rest):
        return None                                      # PowerShell looks inside the files it's handed
    return prog if all(_looks(r, _SHAPES) for r in rest) else None


def _any_file(prog: str, text: str) -> bool:
    """Does it read whatever a name with a * in it turns out to be?"""
    if prog not in _READS or not _WILD.search(text):
        return False
    if prog in ("grep", "rg"):                          # what's in quotes is what to look for, not where
        text = _QUOTED.sub("x", text)
    words = [w.strip("\"'") for part in re.findall(r"\"[^\"]*\"|'[^']*'|[^\s\"',]+", text) for w in part.split(",")]
    return any(_WILD.search(w) and not _DOCUMENTS.match(w) for w in words)


def _looks(text: str, known: set[str] = _LOOKS) -> str | None:
    """The name of this one command, if it's one that only looks."""
    text = text.strip()
    if not _ALONE.match(text):
        return None
    words = text.split()
    prog = words[0].lower()
    if _any_file(re.sub(r"\.(exe|com)$", "", prog), text):
        return None
    if known is not _LOOKS:
        return prog if prog in known and not re.search(_NOT_ONLY.get(prog, "$^"), text, re.I) else None
    if prog in ("git", "git.exe"):
        return f"git {words[1]}" if len(words) > 1 and words[1] in _GIT and not _GIT_RUNS.search(text) else None
    prog = re.sub(r"\.(exe|com)$", "", prog)
    # a path to a program never matches: only the plain name
    return prog if prog in _LOOKS and not re.search(_NOT_ONLY.get(prog, "$^"), text, re.I) else None


def _still_good(key: str) -> bool:
    """Approvals given under the earlier, broader rules are dropped."""
    k, _, v = key.partition(":")
    if k == "cmd":
        return v in _LOOKS or v == VERSION or (v.startswith("git ") and v[4:] in _GIT)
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
        if server == "chronos" and name == "watch_page":
            host = urlsplit(str(ti.get("url") or "") if "://" in str(ti.get("url") or "") else "https://" + str(ti.get("url") or "")).hostname
            return f"web:{host}" if host else None       # like reading a page of that site
        if server == "chronos" and name == "point_at":
            return "tool:mcp__chronos__read_window"  # that's what it asks for: to read what a click brings up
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
