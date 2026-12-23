"""How risky a tool call is. Decided here, in code, never by the model.

  low     Looking, searching, Chronos's own tools, writing notes to the
          memory vault, arranging windows, media keys. Never asked.
  medium  Local and recoverable: editing a file in your folders, running an
          ordinary command, starting a helper agent, reading one of your
          connected accounts, opening an app or a page, closing a window,
          looking at the screen, moving one file. Asked first, unless you've told Chronos to
          stop asking ("stop asking for permission").
  high    Destructive, external, or security-relevant: deleting, installing,
          downloading, sending, publishing, touching system settings,
          credentials (reading them included), or Chronos's own files and
          permission rules; running code written on the spot; typing, pressing
          keys or clicking in another app; moving several files at once; running a program file; setting
          up a routine (it acts later without asking). Always asked, in every
          mode. Nothing can switch that off from inside Chronos.

Background work (memory checkpoints, unattended routines) has nobody to ask:
only low is allowed, plus reading connected accounts for a routine that was
approved with that, and nothing that acts on the desktop.

When unsure, a call goes UP a tier, never down: a false alarm costs one
spoken "yes"; a miss can cost files. Shell commands are judged on the whole
string, so `dir; del x` is judged by its worst part.

A list of patterns can't recognise every harmful command. It is one layer:
everything it misses is still medium, so it's asked in the ordinary mode, and
approvals.py never remembers a yes to anything that could run arbitrary code.
"""
from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass
from pathlib import Path

from chronos.config import ROOT

LOW, MEDIUM, HIGH = "low", "medium", "high"

# Tools that only look. Pre-approved, unless what they'd look at is private
# or the web address is one to be careful with (brain._route sends those to
# the gate). (ToolSearch loads a tool's definition and Skill loads a skill's
# instructions: text for the model, nothing on the machine changes.)
READ_ONLY = ["Read", "Glob", "Grep", "LS", "WebSearch", "WebFetch",
             "TodoWrite", "TaskList", "TaskGet", "ToolSearch", "Skill"]

_WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
_SHELL_TOOLS = {"Bash", "PowerShell"}


@dataclass(frozen=True)
class Risk:
    tier: str
    reason: str          # a verb phrase, spoken as "this one {reason}"
    # Acts on the desktop (windows, keys, the screen): never from background
    # work, even when the tier alone would allow it.
    foreground_only: bool = False


# ---- paths -------------------------------------------------------------------

def _plain(p: str | Path) -> str:
    """~ expanded, and Windows' other ways to write the same name undone: a
    \\\\?\\ prefix, a stream suffix (".env::$DATA") and trailing dots or
    spaces ("id_rsa. ")."""
    s = os.path.expanduser(re.sub(r"^[\\/]{2}[?.][\\/](?=[A-Za-z]:)", "", str(p).strip()))
    drive, rest = (s[:2], s[2:]) if re.match(r"^[A-Za-z]:", s) else ("", s)
    head, sep, tail = re.match(r"(?s)(.*?)([\\/]?)([^\\/]*)$", rest).groups()
    if tail not in (".", ".."):
        tail = tail.split(":", 1)[0].rstrip(" .") or tail
    return drive + head + sep + tail


def _norm(p: str | Path) -> str:
    p = _plain(p)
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


# Chronos's own folder: who it is, what it may do without asking, what it has
# been allowed to do (state/), the code that enforces it, and what gets
# installed. Changing any of these could quietly widen its permissions, and a
# stray .py beside them can replace a library. Only its documents are ordinary.
_OWN_DOCS = {".md", ".txt"}
_OWN_NOT_DOCS = {"requirements.txt"}


def _guarded_dirs() -> list[Path]:
    return [ROOT / d for d in ("chronos", "state", "face", "scripts", "tests", "voicelab", "templates",
                               ".github")] + [_home() / ".claude", _home() / ".chronos"]


def _own_file(path: str | Path) -> bool:
    if any(inside(path, d) for d in _guarded_dirs()) or _norm(path) == _norm(_home() / ".claude.json"):
        return True
    name = os.path.basename(_norm(path)).lower()
    return inside(path, ROOT) and (name in _OWN_NOT_DOCS or os.path.splitext(name)[1] not in _OWN_DOCS)


# Files and folders that steer whoever opens a project, wherever they are:
# Claude Code reads CLAUDE.md and .claude in any folder it works in, git runs
# what's in .git, and Obsidian runs the plugins in .obsidian.
_STEERING_NAMES = {"claude.md", "claude.local.md", "agents.md", ".mcp.json"}
_STEERING_DIRS = {".git", ".claude", ".codex", ".obsidian"}
_NOTES = {".md", ".markdown", ".txt", ".canvas", ".base", ".csv"}


def _elsewhere(path: str | Path) -> bool:
    """\\\\server\\share: another machine (Windows offers it your sign-in just
    for looking), or this one by a name the rules above wouldn't recognise."""
    return bool(re.match(r"^[\\/]{2}(?![?.][\\/][A-Za-z]:)[^\\/]", str(path).strip()))


def _steers(path: str | Path) -> bool:
    for p in (_plain(path), _norm(path)):
        parts = [x.rstrip(" .") for x in re.split(r"[\\/]+", p.lower())]
        if parts[-1] in _STEERING_NAMES or _STEERING_DIRS & set(parts):
            return True
    return False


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
    if not str(path or "").strip():
        return Risk(HIGH, "writes to a file I can't place")
    if _elsewhere(path):
        return Risk(HIGH, "writes to another machine")
    if _steers(path):
        return Risk(HIGH, "changes instructions or settings that Chronos or another program follows")
    if inside(path, vault_dir):
        if os.path.splitext(_norm(path))[1].lower() in _NOTES:
            return Risk(LOW, "writes to memory")
        return Risk(MEDIUM, "puts a file that isn't a note in memory")
    if _own_file(path):
        return Risk(HIGH, "changes Chronos's own code or permission rules")
    if any(inside(path, d) for d in _system_dirs()):
        return Risk(HIGH, "writes to a system or startup location")
    if _SENSITIVE_NAMES.search(_plain(path)) or _private(path):
        return Risk(HIGH, "touches a credentials or shell-profile file")
    return Risk(MEDIUM, "changes a file")


# ---- reading private files ------------------------------------------------------

_PRIVATE_NAMES = re.compile(
    r"^(\.env(\.(?!example$|sample$|template$).*)?|.*\.(pem|key|pfx|p12|kdbx|ppk|jks|keystore)|"
    r"id_(rsa|ed25519|ecdsa|dsa)|\.?credentials?(\.(json|ya?ml|toml|ini|txt))?|\.git-credentials|\.npmrc|\.pypirc|"
    r"\.netrc|_netrc|\.pgpass|secrets?\.(json|ya?ml|toml|ini|txt|env)|(auth|access|refresh)?_?tokens?\.json|"
    r"passwords?\.(txt|csv|xlsx?|docx?|json)|login data.*|cookies(\.sqlite)?|logins\.json|key[34]\.db)$", re.I)


def _private_dirs() -> list[Path]:
    home, env = _home(), os.environ
    dirs = [home / d for d in (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".password-store")]
    dirs.append(ROOT / "state" / "forgotten")        # what you had it forget, kept a week in case you want it back
    dirs += [home / ".config" / d for d in ("gcloud", "gh")]
    roam, local = env.get("APPDATA"), env.get("LOCALAPPDATA")
    if roam:
        dirs += [Path(roam) / d for d in ("gcloud", "GitHub CLI", "Microsoft/Credentials", "Microsoft/Protect",
                                          "Microsoft/Vault", "Mozilla/Firefox/Profiles")]
    if local:
        dirs += [Path(local) / d for d in ("Microsoft/Credentials", "Microsoft/Vault", "Google/Chrome/User Data",
                                           "Microsoft/Edge/User Data", "BraveSoftware/Brave-Browser/User Data")]
    return dirs


# Chronos's own keys: the open window's, the phones', the notification key,
# and the private addresses of the calendars it watches.
def _own_keys() -> list[Path]:
    return [ROOT / "state" / n for n in ("face.json", "phone.json", "push_key.pem", "watch.json")]


def _private(path: str | Path) -> bool:
    p = _norm(path)
    return (any(_PRIVATE_NAMES.match(os.path.basename(x)) for x in (p, _plain(path).replace("\\", "/")))
            or any(inside(path, d) for d in _private_dirs())
            or any(p.startswith(_norm(k.with_suffix(""))) for k in _own_keys()))


def _aims_at_secrets(glob: str) -> bool:
    """".env*" or "*.pem", but not "*" or "*.md"."""
    hits = lambda names: any(fnmatch.fnmatch(n, glob.lower()) for n in names)
    return bool(_PRIVATE_NAMES.match(glob)) or (
        hits((".env", ".env.local", "id_rsa", "a.pem", "a.key", "credentials.json", "secrets.json"))
        and not hits(("notes.md", "main.py", "data.json", "readme")))


def classify_look(tool: str, ti: dict) -> Risk:
    """Reading and searching files. Names are never private here; contents can be."""
    secret = Risk(HIGH, "reads a file that can hold passwords or keys")
    if any(_elsewhere(str(ti.get(k) or "")) for k in ("file_path", "path", "pattern")) and tool != "Grep" or \
            tool == "Grep" and _elsewhere(str(ti.get("path") or "")):
        return Risk(HIGH, "looks at files on another machine")
    if tool == "Read":
        return secret if _private(str(ti.get("file_path") or "")) else Risk(LOW, "only looks")
    if tool == "Grep":
        path = str(ti.get("path") or ROOT)
        globs = [g.replace("\\", "/").rsplit("/", 1)[-1] for g in re.split(r"[\s,{}]+", str(ti.get("glob") or "")) if g]
        if _private(path) or any(_aims_at_secrets(g) for g in globs):
            return secret
        # its own keys are in state/, and what it was told to forget: there, only its logs and conversations.
        # A search from further up passes that folder by (.gitignore)
        if _norm(path) == _norm(ROOT / "state") and not (globs and all(
                g.lower().endswith((".jsonl", ".log", ".txt", ".md")) for g in globs)):
            return secret
        if inside(_home(), path):
            return Risk(MEDIUM, "searches inside everything in your user folder")
    return Risk(LOW, "only looks")


# ---- shell commands -----------------------------------------------------------

def _p(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.I)


# (pattern, reason). Checked in order; the first hit names the reason.
SHELL_HIGH: list[tuple[re.Pattern, str]] = [
    (_p(r"-e(nc(odedcommand)?|c)\b\s+[a-z0-9+/=]{16,}|frombase64string"), "runs a hidden, encoded command"),
    (_p(r"\b(iex|invoke-expression)\b|\|\s*(sh|bash|zsh|pwsh|powershell|cmd|python3?|node)\b(\s|$)|"
        r"(^|[\s;|{(])[&.]\s*[$(]|\badd-type\b|\bnew-object\b[^;|]*(\bnet\.|\bcom\b|-com)|"
        r"\b(mshta|rundll32|regsvr32|cscript|wscript|msbuild|installutil|invoke-(wmi|cim)method)\b"),
     "runs code it builds or downloads"),
    # code written on the spot: python -c "...", node -e "...", perl -ne, a script fed in with <
    (_p(r"\b(python[\d.]*|pythonw|py|node|deno|bun|ruby|perl|php|lua)(\.exe)?\b[\"']?"
        r"([^;&|]*\s-([a-z]{0,3}[cer]|p|-eval|-print)?(?=[\s'\"=]|$)|[^;&|]*<|\s+eval\b)"),
     "runs code written on the spot"),
    # a command name broken up so it isn't recognisable: re`move-item, r''m, d^el
    (_p(r"[a-z]`[a-z]|[a-z](''|\"\")[a-z]|[a-z]\^[a-z]"), "hides what it runs"),
    (_p(r"\[(system\.)?(?!io\.path\])(io|net|reflection|diagnostics|runtime|activator|appdomain|scriptblock|"
        r"management|microsoft\.win32|security)[\w.]*\]\s*::"), "works on files or programs through raw .NET code"),
    (_p(r"\b(runas|sudo|gsudo)\b|-verb\s+runas"), "asks for administrator rights"),
    (_p(r"(^|[\s;&|(])(rm|rmdir|rd|del|erase|unlink|shred|sdelete)(\.exe)?(\s|$)|\b(remove-item|clear-content|"
        r"clear-recyclebin|remove-itemproperty)\b|(^|[\s;&|(])ri\s|\bcipher(\.exe)?\s+/w|\bformat(\.com)?\s+[a-z]:|"
        r"\bdiskpart\b|\bgit\s+rm\b|\bfind\b[^;|]*\s-delete\b|\brobocopy\b[^;|]*\s/(mir|purge|move?)\b|"
        r"\b(truncate|rimraf)\s|\bdd\s[^;|]*\bof="), "deletes files"),
    (_p(r"\bgit\s+(clean|reset\s+--hard|checkout\s+(--|\.)|restore|stash\s+(drop|clear)|filter-branch|rebase|"
        r"branch\s+-[dD]\b|tag\s+-d\b|push\s+.*(--force|-f\b|--delete|:)|(checkout|switch)\s+(-f\b|--force|"
        r"--discard-changes)|update-ref|reflog\s+(expire|delete)|gc\s+.*--prune)"), "rewrites or discards git history"),
    (_p(r"\bgit(\.exe)?\s+(-\S+\s+)*(config|submodule)\b|\bgit(\.exe)?\s+([^;|]*\s)?(-c\s|--(exec-path|upload-pack|"
        r"receive-pack|config-env|exec)\b)"), "changes how git behaves"),
    (_p(r"\bgit\s+push\b|\bgh\s+(pr|issue|release|repo|gist|api|secret|workflow|run|auth|variable|ssh-key)\b|"
        r"\b(npm|pnpm|yarn)\s+publish\b|\btwine\s+upload\b|(^|[\s;&|(])(aws|az|gcloud|gsutil|azcopy|rclone|kubectl|"
        r"terraform|vercel|netlify|heroku|firebase|wrangler|flyctl)(\.exe|\.cmd)?\s"), "publishes to an online service"),
    (_p(r"\b(start|start-process|saps|explorer|msedge|chrome|firefox|brave|xdg-open)(\.exe)?\b[^;|]*\bhttps?:"),
     "sends a web address from a command"),
    (_p(r"\b(pip3?|uv|npm|pnpm|yarn|choco|winget|scoop|apt(-get)?|brew|cargo|gem|conda|dotnet)\b[^;&|]*\s"
        r"(install|add|i|uninstall|remove|upgrade|update)\b|\b(install|uninstall|update)-(module|package|script)\b|"
        r"\bmsiexec\b|\.msi\b|\badd-appxpackage\b"), "installs or removes software"),
    (_p(r"\b(curl|wget|invoke-webrequest|iwr|invoke-restmethod|irm|start-bitstransfer|bitsadmin|certutil\b.*-urlcache)\b"),
     "downloads from or sends to the internet"),
    (_p(r"\b(cmdkey|vaultcmd|get-storedcredential|convertfrom-securestring|export-pfxcertificate)\b|\.ssh\b|"
        r"\bid_(rsa|ed25519|ecdsa)\b|\.env\b|credentials?\.json|\.kdbx\b|\bsecrets?\b|\.(aws|azure|kube|gnupg|docker)\b|"
        r"\.(netrc|npmrc|pypirc|pgpass|git-credentials|pem|pfx|p12|ppk)\b|\blogin data\b|\blogins\.json|\buser data\b|"
        r"(\benv:|[$%])\{?\w*(token|password|passwd|api_?key|credential)|"
        r"\b(get-childitem|gci|dir|ls|get-item|gi|cat|gc)\s+[\"']?env:|^\s*(env|set|printenv)\s*$|[;&|]\s*(env|set|printenv)\s*($|[;&|])"),
     "touches stored credentials"),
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
    (_p(r"chronos\.json|claude(\.local)?\.md|agents\.md|\.mcp\.json|settings(\.local)?\.json|(^|[\s\"'\\/])\.claude\b|"
        r"\bchronos[\\/]\w+\.py|\b(gate|risk|approvals|trail|brain|tasks|update|desktop|server|phone|controls|files)\.py\b|"
        r"(^|[\s\"'=\\/])(state|face)[\\/]|\b(approvals|routines|tasks|phone|face|moves)\.json|\bpush_key\b|\brequirements\.txt|"
        r"(^|[\s\"'\\/])\.git[\\/]|\.obsidian\b"), "touches Chronos's own permission rules"),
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

# The one medium-risk kind a routine can be allowed to do on its own (routines.py).
ACCOUNT_READ = "reads one of your connected accounts"

_MCP_CHANGE = re.compile(
    r"(^|_)(send|reply|forward|post|publish|share|create|update|delete|trash|remove|move|copy|upload|modify|"
    r"label|unlabel|respond|invite|write|append|insert|clear|cancel|archive|mark|unmark|set|add|edit|rename|"
    r"submit|execute|run|draft|apply|batch|transfer|pay|purchase|order|book|accept|approve|merge|close|"
    r"restore|untrash|import|subscribe|unsubscribe|request|grant|revoke)(_|$)", re.I)
_MCP_READ = re.compile(
    r"^(get|list|search|read|find|query|fetch|lookup|describe|suggest|status|check|count|view|show|download|"
    r"export|preview|whoami)(_|$)", re.I)


def changes_account(tool: str) -> bool:
    """Whether a connected account's tool changes something there."""
    return tool.startswith("mcp__") and bool(_MCP_CHANGE.search(tool.split("__")[-1]))


# ---- Chronos's own tools, including its hands on the computer ---------------------

_CHRONOS_LOW = {"current_time", "set_reminder", "list_reminders", "cancel_reminder", "show_on_screen",
                "memory_search", "list_windows",
                # routines: looking at them, pausing, deleting, or running one now
                # (its steps are then judged one by one like any other turn's)
                "list_routines", "pause_routine", "cancel_routine", "run_routine",
                # tasks: starting one grants it nothing (each of its steps is
                # judged on its own, tasks.judge), and stopping one is always safe
                "start_task", "list_tasks", "cancel_task", "update_plan", "mark_step",
                # files: seeing what's in a folder, and working out a plan that
                # moves nothing (move_files is the one that's asked)
                "list_folder", "plan_files",
                # how this PC is doing (it only looks), and what Chronos may
                # bring up by itself (being quieter is always safe)
                "computer_health", "heads_ups",
                # memory: seeing what's new or doubtful in it, and finding
                # everything about something (forget is the one that's asked)
                "review_memory", "find_to_forget"}
_PROGRAM_FILE = re.compile(r"\.(exe|com|bat|cmd|ps1|psm1|psd1|vbs|vbe|js|jse|wsf|wsh|hta|msi|msp|msc|scr|pif|"
                           r"cpl|jar|py|pyw|lnk|url|reg|inf|scf|appref-ms|application|gadget|ws|sys|dll)$", re.I)


def classify_open(ti: dict) -> Risk:
    """Opening a link or a file, judged by what it is."""
    from chronos import computer
    target = str(ti.get("target") or "").strip()
    if not target:
        return Risk(HIGH, "opens something I can't identify", True)
    if computer.is_url(target):
        scheme = target.split(":", 1)[0].lower()
        if scheme in ("http", "https"):
            return Risk(MEDIUM, "opens a web page", True)
        if scheme == "mailto":
            return Risk(MEDIUM, "starts an email (nothing is sent by itself)", True)
        if scheme == "ms-settings":
            return Risk(MEDIUM, "opens a Settings page", True)
        return Risk(HIGH, "opens a kind of link I don't have a rule for", True)
    path = computer.resolve_path(target)
    if ti.get("reveal"):
        return Risk(LOW, "shows a file in File Explorer", True)
    if _PROGRAM_FILE.search(path.name):
        return Risk(HIGH, "runs a program file", True)
    if path.is_dir():
        return Risk(LOW, "opens a folder", True)
    return Risk(MEDIUM, "opens a file", True)


def classify_chronos(name: str, ti: dict) -> Risk:
    if name in _CHRONOS_LOW:
        return Risk(LOW, "uses one of Chronos's own tools")
    if name == "create_routine":
        return Risk(HIGH, "sets up something that runs on its own later")
    if name == "window":
        if str(ti.get("action") or "focus").lower() == "close":
            return Risk(MEDIUM, "closes a window (the app can still ask to save)", True)
        return Risk(LOW, "arranges your windows", True)
    if name == "media":
        return Risk(LOW, "presses a media or volume key", True)
    if name == "open_app":
        return Risk(MEDIUM, "opens an app", True)
    if name == "open":
        return classify_open(ti)
    if name == "look_at_screen":
        return Risk(MEDIUM, "looks at your screen, and the picture goes to Claude", True)
    if name == "read_window":
        return Risk(MEDIUM, "reads what's in a window, and the words go to Claude", True)
    if name == "use_window":
        return Risk(HIGH, "presses or fills in things in another app", True)
    if name == "move_files":
        from chronos import files
        return Risk(MEDIUM, "moves a file") if files.one_file(ti.get("plan")) else Risk(HIGH, "moves several files at once")
    if name == "undo_files":
        return Risk(MEDIUM, "puts files back where they were")
    if name == "read_calendar":
        return Risk(MEDIUM, ACCOUNT_READ)
    if name == "forget":
        return Risk(HIGH, "deletes things from memory")
    if name == "put_back_forgotten":
        return Risk(HIGH, "brings back something you had it forget")
    if name == "type_text":
        return Risk(HIGH, "types into another app", True)
    if name == "press_keys":
        return Risk(HIGH, "presses keys in another app", True)
    if name == "click":
        return Risk(HIGH, "clicks in another app", True)
    return Risk(HIGH, f"uses a Chronos tool ({name}) I don't have a rule for")


# ---- your real Chrome, through the Claude in Chrome extension ------------------------
# It is signed in as you, so reading a page is like reading a connected
# account (medium) and acting on one is like acting on it (high).

# Its tab tools only ever touch the extension's own tab group, never yours.
_CHROME_LOW = {"list_connected_browsers", "tabs_context_mcp", "shortcuts_list", "tabs_create_mcp",
               "tabs_close_mcp"}
_CHROME_MEDIUM = {"navigate": "opens a page in your browser",
                  "read_page": "reads a page in your browser, signed in as you",
                  "get_page_text": "reads a page in your browser, signed in as you",
                  "find": "reads a page in your browser, signed in as you",
                  "read_console_messages": "reads a page's activity in your browser",
                  "read_network_requests": "reads a page's activity in your browser",
                  "resize_window": "resizes your browser window",
                  "select_browser": "picks which of your browsers to use",
                  "switch_browser": "picks which of your browsers to use",
                  "gif_creator": "records the browser tab it's working in"}
_CHROME_LOOK = {"screenshot", "scroll", "scroll_to", "zoom", "wait", "hover"}


def classify_chrome(name: str, ti: dict) -> Risk:
    if name in _CHROME_LOW:
        return Risk(LOW, "manages its own tabs in your browser", True)
    if name in _CHROME_MEDIUM:
        return Risk(MEDIUM, _CHROME_MEDIUM[name], True)
    if name == "computer" and str(ti.get("action") or "") in _CHROME_LOOK:
        return Risk(MEDIUM, "looks at a page in your browser, signed in as you", True)
    if name in ("computer", "form_input"):
        return Risk(HIGH, "clicks or types on a website, signed in as you", True)
    if name == "javascript_tool":
        return Risk(HIGH, "runs code on a website, signed in as you", True)
    if name in ("file_upload", "upload_image"):
        return Risk(HIGH, "uploads something from your PC to a website", True)
    return Risk(HIGH, "acts in your browser in a way I don't have a rule for", True)


def classify_mcp(tool: str, ti: dict | None = None) -> Risk:
    parts = tool.split("__")
    server = parts[1] if len(parts) >= 3 else ""
    name = parts[-1] if parts else tool
    if server == "chronos":
        return classify_chronos(name, ti or {})
    if server == "claude-in-chrome":
        return classify_chrome(name, ti or {})
    if _MCP_CHANGE.search(name):
        return Risk(HIGH, "acts on one of your connected accounts")
    if _MCP_READ.search(name):
        return Risk(MEDIUM, ACCOUNT_READ)
    return Risk(HIGH, "uses an account tool I don't recognise")


# ---- the one entry point ---------------------------------------------------------

def classify(tool: str, tool_input: dict | None, *, vault_dir: str, trail=None) -> Risk:
    """`trail` (trail.py) knows which web addresses this conversation came by
    honestly; without one, every address is new."""
    ti = tool_input or {}
    if tool == "WebFetch":
        from chronos.trail import Trail
        return (trail or Trail()).judge(str(ti.get("url") or ""))
    if tool in READ_ONLY:
        return classify_look(tool, ti)
    if tool in _WRITE_TOOLS:
        return classify_path(str(ti.get("file_path") or ti.get("notebook_path") or ""), vault_dir)
    if tool in _SHELL_TOOLS:
        return classify_command(str(ti.get("command", "")))
    if tool.startswith("mcp__"):
        return classify_mcp(tool, ti)
    if tool in ("Task", "Agent"):
        return Risk(MEDIUM, "starts a helper agent")
    if tool in ("BashOutput", "TaskOutput", "ListMcpResourcesTool"):
        return Risk(LOW, "only looks")
    if tool == "ReadMcpResourceTool":
        return Risk(MEDIUM, ACCOUNT_READ)
    if tool in ("KillShell", "KillBash", "TaskStop"):
        return Risk(MEDIUM, "stops a command it started")
    return Risk(HIGH, f"uses the {tool} tool, which I don't have a rule for")


def outside(tool: str, tool_input: dict | None, vault_dir: str) -> bool:
    """Does this tool's result hold words from outside: a page, an email, a
    document, the screen, a command's output? They could be trying to give
    orders, so a task that has read some is held to stricter rules from then
    on (tasks.judge). Your notes and Chronos's own lists don't count."""
    ti = tool_input or {}
    if tool in ("Read", "Grep", "NotebookRead"):
        path = str(ti.get("file_path") or ti.get("notebook_path") or ti.get("path") or "")
        return not (path and inside(Path(os.path.expanduser(path)), vault_dir))
    if tool.startswith("mcp__chronos__"):
        return tool.split("__")[-1] in ("look_at_screen", "list_windows", "read_window", "use_window",
                                        "list_folder", "plan_files",       # a downloaded file's name is anyone's words
                                        "read_calendar", "computer_health")
    return tool.startswith("mcp__") or tool in _SHELL_TOOLS or tool in (
        "WebSearch", "WebFetch", "ReadMcpResourceTool", "Task", "Agent", "BashOutput", "TaskOutput")


def decide(risk: Risk, *, auto: bool, background: bool = False) -> str:
    """'allow', 'ask' or 'deny'. Background work (memory checkpoints,
    unattended routines) has nobody to ask, so anything past low is refused,
    not queued, and so is anything that acts on the desktop. (A routine's one
    possible grant is checked by the caller: routines.granted.)"""
    if background and (risk.tier != LOW or risk.foreground_only):
        return "deny"
    if risk.tier == LOW:
        return "allow"
    if risk.tier == MEDIUM and auto:
        return "allow"
    return "ask"
