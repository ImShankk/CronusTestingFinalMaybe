"""How risky a tool call is. Decided here, in code, never by the model.

  low     Looking, searching, Chronos's own tools, and writing to the memory
          vault. Never asked.
  medium  Local and recoverable: editing a file in your folders, running an
          ordinary command, starting a helper agent, reading one of your
          connected accounts. Asked first, unless you've told Chronos to
          stop asking ("stop asking for permission").
  high    Destructive, external, or security-relevant: deleting, installing,
          downloading, sending, publishing, touching system settings,
          credentials, or Chronos's own permission rules. Always asked, in
          every mode. Nothing can switch that off from inside Chronos.

When unsure, a call goes UP a tier, never down: a false alarm costs one
spoken "yes"; a miss can cost files. Shell commands are judged on the whole
string, so `dir; del x` is judged by its worst part.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from chronos.config import ROOT

LOW, MEDIUM, HIGH = "low", "medium", "high"

# Tools that only look. Pre-approved, so they never even reach the gate.
READ_ONLY = ["Read", "Glob", "Grep", "LS", "WebSearch", "WebFetch",
             "TodoWrite", "TaskList", "TaskGet"]

_WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
_SHELL_TOOLS = {"Bash", "PowerShell"}


@dataclass(frozen=True)
class Risk:
    tier: str
    reason: str          # a verb phrase, spoken as "this one {reason}"


# ---- paths -------------------------------------------------------------------

def _norm(p: str | Path) -> str:
    try:
        return os.path.normcase(os.path.realpath(str(p)))
    except (OSError, ValueError):
        return os.path.normcase(str(p))


def inside(path: str | Path, root: str | Path) -> bool:
    if not path or not root:
        return False
    try:
        p, r = _norm(path), _norm(root)
        return os.path.commonpath([p, r]) == r
    except ValueError:          # different drives on Windows
        return False


def _home() -> Path:
    return Path(os.path.expanduser("~"))


# Chronos's own rules: who it is, what it may do without asking, and the code
# that enforces it. Changing any of these could quietly widen its permissions.
def _guarded_files() -> list[Path]:
    return [ROOT / "CLAUDE.md", ROOT / "AGENTS.md", ROOT / "chronos.json", ROOT / ".mcp.json",
            ROOT / "Chronos.pyw", ROOT / "chronos.bat"]


def _guarded_dirs() -> list[Path]:
    return [ROOT / "chronos", ROOT / ".claude", ROOT / ".codex", ROOT / "scripts",
            _home() / ".claude", _home() / ".chronos"]


def _system_dirs() -> list[Path]:
    env = os.environ
    dirs = [env.get("SystemRoot") or r"C:\Windows", env.get("ProgramFiles") or r"C:\Program Files",
            env.get("ProgramFiles(x86)") or r"C:\Program Files (x86)", env.get("ProgramData") or r"C:\ProgramData",
            _home() / ".ssh", _home() / ".gnupg", "/etc", "/usr", "/bin", "/sbin", "/System", "/Library"]
    appdata = env.get("APPDATA")
    if appdata:
        dirs.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup")
    return [Path(d) for d in dirs if d]


_SENSITIVE_NAMES = re.compile(r"(^|[\\/])(\.env(\..*)?|.*\.(pem|key|pfx|p12|kdbx)|id_(rsa|ed25519|ecdsa)(\.pub)?|"
                              r"credentials?(\.json)?|\.gitconfig|\.npmrc|\.pypirc|\.netrc|"
                              r"(microsoft\.)?powershell_profile\.ps1|\.bashrc|\.profile|\.zshrc)$", re.I)


def classify_path(path: str, vault_dir: str) -> Risk:
    """A file write or edit, judged by where it lands."""
    if not path:
        return Risk(HIGH, "writes to a file I can't place")
    if inside(path, vault_dir):
        return Risk(LOW, "writes to memory")
    if any(_norm(path) == _norm(f) for f in _guarded_files()) or any(inside(path, d) for d in _guarded_dirs()):
        return Risk(HIGH, "changes Chronos's own code or permission rules")
    if any(inside(path, d) for d in _system_dirs()):
        return Risk(HIGH, "writes to a system or startup location")
    if _SENSITIVE_NAMES.search(str(path)):
        return Risk(HIGH, "touches a credentials or shell-profile file")
    return Risk(MEDIUM, "changes a file")


# ---- shell commands -----------------------------------------------------------

def _p(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.I)


# (pattern, reason). Checked in order; the first hit names the reason.
SHELL_HIGH: list[tuple[re.Pattern, str]] = [
    (_p(r"-e(nc(odedcommand)?|c)\b\s+[a-z0-9+/=]{16,}|frombase64string"), "runs a hidden, encoded command"),
    (_p(r"\b(iex|invoke-expression)\b|\|\s*(sh|bash|zsh|pwsh|powershell|cmd|python3?|node)\b(\s|$)"),
     "runs code it builds or downloads"),
    (_p(r"\b(runas|sudo|gsudo)\b|-verb\s+runas"), "asks for administrator rights"),
    (_p(r"(^|[\s;&|(])(rm|rmdir|rd|del|erase|unlink|shred|sdelete)(\.exe)?(\s|$)|\b(remove-item|clear-content|"
        r"clear-recyclebin|remove-itemproperty)\b|(^|[\s;&|(])ri\s|\bcipher(\.exe)?\s+/w|\bformat(\.com)?\s+[a-z]:|"
        r"\bdiskpart\b|\bgit\s+rm\b"), "deletes files"),
    (_p(r"\bgit\s+(clean|reset\s+--hard|checkout\s+(--|\.)|restore|stash\s+(drop|clear)|filter-branch|rebase|"
        r"branch\s+-[dD]\b|tag\s+-d\b|push\s+.*(--force|-f\b|--delete|:))"), "rewrites or discards git history"),
    (_p(r"\bgit\s+push\b|\bgh\s+(pr|issue|release|repo|gist|api|secret|workflow|run)\b|\b(npm|pnpm|yarn)\s+publish\b|"
        r"\btwine\s+upload\b"), "publishes to an online service"),
    (_p(r"\b(pip3?|uv|npm|pnpm|yarn|choco|winget|scoop|apt(-get)?|brew|cargo|gem|conda|dotnet)\b[^;&|]*\s"
        r"(install|add|i|uninstall|remove|upgrade|update)\b|\b(install|uninstall|update)-(module|package|script)\b|"
        r"\bmsiexec\b|\.msi\b|\badd-appxpackage\b"), "installs or removes software"),
    (_p(r"\b(curl|wget|invoke-webrequest|iwr|invoke-restmethod|irm|start-bitstransfer|bitsadmin|certutil\b.*-urlcache)\b"),
     "downloads from or sends to the internet"),
    (_p(r"\b(cmdkey|vaultcmd|get-storedcredential|convertfrom-securestring|export-pfxcertificate)\b|\.ssh\b|"
        r"\bid_(rsa|ed25519|ecdsa)\b|\.env\b|credentials?\.json|\.kdbx\b|\bsecrets?\b"), "touches stored credentials"),
    (_p(r"(^|[\s;&|(])(send-mailmessage|ssh|scp|sftp|ftp|rsync|telnet)(\.exe)?(\s|$)|\bnet\s+use\b|"
        r"\b(new-pssession|enter-pssession|invoke-command)\b"), "connects to another machine"),
    (_p(r"\breg(\.exe)?\s+(add|delete|import|load|unload|copy|restore)\b|\b(set|new|remove|rename)-itemproperty\b|"
        r"\bhk(lm|cu|cr|u|cc)[:\\]"), "changes the registry"),
    (_p(r"\b(bcdedit|netsh|wmic|vssadmin|powercfg|dism|icacls|takeown|attrib|auditpol|secedit|gpupdate)\b|"
        r"\bsc(\.exe)?\s+(config|delete|create|stop|start)\b|\b(set|new|stop|start|restart|remove)-service\b|"
        r"\bschtasks\b|\b(register|set|unregister)-scheduledtask\b|\bset-executionpolicy\b|\b(set|add|remove)-mppreference\b|"
        r"\b(set|new|remove|disable|enable)-netfirewall|\bnet\s+(user|localgroup|accounts|share)\b|"
        r"\b(enable|disable)-(windowsoptionalfeature|psremoting|computerrestore|bitlocker)\b|\bset-(date|timezone)\b|"
        r"\bcurrentversion\\run|start menu\\programs\\startup"), "changes system or security settings"),
    (_p(r"\b(shutdown|restart-computer|stop-computer|logoff|taskkill|stop-process|pkill|killall)\b|(^|[\s;&|])kill\s"),
     "stops programs or the computer"),
    (_p(r"chronos\.json|claude\.md|agents\.md|\.mcp\.json|settings(\.local)?\.json|[\\/]\.claude\b|"
        r"\bchronos[\\/](gate|risk|app|brain|tools|config)\.py"), "touches Chronos's own permission rules"),
]


def classify_command(cmd: str) -> Risk:
    text = " ".join(str(cmd or "").split())
    if not text:
        return Risk(MEDIUM, "runs a command")
    for pat, reason in SHELL_HIGH:
        if pat.search(text):
            return Risk(HIGH, reason)
    return Risk(MEDIUM, "runs a command")


# ---- connected accounts (MCP servers other than Chronos's own) -----------------

_MCP_CHANGE = re.compile(
    r"(^|_)(send|reply|forward|post|publish|share|create|update|delete|trash|remove|move|copy|upload|modify|"
    r"label|unlabel|respond|invite|write|append|insert|clear|cancel|archive|mark|unmark|set|add|edit|rename|"
    r"submit|execute|run|draft|apply|batch|transfer|pay|purchase|order|book|accept|approve|merge|close|"
    r"restore|untrash|import|subscribe|unsubscribe|request|grant|revoke)(_|$)", re.I)
_MCP_READ = re.compile(
    r"^(get|list|search|read|find|query|fetch|lookup|describe|suggest|status|check|count|view|show|download|"
    r"export|preview|whoami)(_|$)", re.I)


def classify_mcp(tool: str) -> Risk:
    parts = tool.split("__")
    server = parts[1] if len(parts) >= 3 else ""
    name = parts[-1] if parts else tool
    if server == "chronos":
        return Risk(LOW, "uses one of Chronos's own tools")
    if _MCP_CHANGE.search(name):
        return Risk(HIGH, "acts on one of your connected accounts")
    if _MCP_READ.search(name):
        return Risk(MEDIUM, "reads one of your connected accounts")
    return Risk(HIGH, "uses an account tool I don't recognise")


# ---- the one entry point ---------------------------------------------------------

def classify(tool: str, tool_input: dict | None, *, vault_dir: str) -> Risk:
    ti = tool_input or {}
    if tool in READ_ONLY:
        return Risk(LOW, "only looks")
    if tool in _WRITE_TOOLS:
        return classify_path(str(ti.get("file_path") or ti.get("notebook_path") or ""), vault_dir)
    if tool in _SHELL_TOOLS:
        return classify_command(str(ti.get("command", "")))
    if tool.startswith("mcp__"):
        return classify_mcp(tool)
    if tool in ("Task", "Agent"):
        return Risk(MEDIUM, "starts a helper agent")
    if tool in ("BashOutput", "TaskOutput"):
        return Risk(LOW, "only looks")
    if tool in ("KillShell", "KillBash", "TaskStop"):
        return Risk(MEDIUM, "stops a command it started")
    return Risk(HIGH, f"uses the {tool} tool, which I don't have a rule for")


def decide(risk: Risk, *, auto: bool, background: bool = False) -> str:
    """'allow', 'ask' or 'deny'. Background work (memory checkpoints) has
    nobody to ask, so anything past low is refused, not queued."""
    if risk.tier == LOW:
        return "allow"
    if background:
        return "deny"
    if risk.tier == MEDIUM and auto:
        return "allow"
    return "ask"
