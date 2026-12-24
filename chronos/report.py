"""A report about a problem: one text file, to send to whoever can help.

It's made only when you ask (Health, "make a problem report", or
`chronos.bat report` when Chronos won't start), saved in your Downloads
folder and opened, so you can read it first. Nothing is sent anywhere.

It says how Chronos is doing, how it's set up and what its log says went
wrong. It leaves out what's yours: what was said, memory, reminders,
calendars, file names, your name and addresses. The log is where those could
slip in, so only lines known to be about the machinery are taken from it, and
anything quoted in them is covered.
"""
from __future__ import annotations

import getpass
import os
import platform
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from chronos import activity
from chronos.config import DEFAULTS, ROOT, STATE_DIR, load

LINES = 500
# Lines about the machinery. Everything else in the log is counted, not shown: [you], [chronos] and what's
# asked for hold words; [routine], [reminder] and [task] their names.
_SHOWN = {"backup", "ears", "mouth", "desktop", "brain", "cli", "update", "face", "page", "store", "sound", "keys", "controls", "computer",
          "pointing", "shown", "turn", "approvals", "auth", "activity", "phone", "memory", "about", "watch", "report"}
_ENGINE = re.compile(r"\[chronos\] (?:connected to Claude again|couldn't connect to Claude|brain (?:ready|failed)|warm-up failed|"
                     r"all systems up|closing quietly|FATAL|\w+ went wrong)")
_TROUBLE = re.compile(r"error|exception|traceback|failed|couldn't|can't|wouldn't|broke|\w+ went wrong", re.I)
_PRIVATE = {"user_name", "name", "vault_dir", "backup_dir", "extra_dirs", "words", "phone_host", "timezone", "mic_device"}
_PARTS = ("claude-agent-sdk", "faster-whisper", "ctranslate2", "kokoro", "torch", "numpy", "sounddevice", "onnxruntime", "pywebview",
          "pystray", "pillow", "comtypes", "pynput")

_SERVICES = ("github.com", "githubusercontent.com", "anthropic.com", "claude.ai", "huggingface.co", "pypi.org", "pythonhosted.org",
             "push.apple.com", "tailscale.com")

_LINE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (?:\[([a-z ]+?)(?: #?\d+)?\])?")
_WORDS = re.compile(r"\u201c[^\u201d]*\u201d?|(?<=for )(?:'[^']*'|\"[^\"]*\")|(?<=dropped )(?:'[^']*'|\"[^\"]*\")|(?<=matching )(?:'[^']*'|\"[^\"]*\")")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"\b(?:https?|webcal|wss?)://(?!127\.0\.0\.1|localhost)([^\s/\"'<>?#]+)[^\s\"'<>]*", re.I)
_TAILNET = re.compile(r"\b[\w-]+(?:\.[\w-]+)*\.ts\.net\b", re.I)
_IP = re.compile(r"(?<![\d.])(?!127\.0\.0\.1\b)(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_FILE = re.compile(r"(?<![\w~])(?:~|[A-Za-z]:|\\\\[\w.-]+)[\\/]+(?:[^\\/:*?\"'<>|\r\n]+[\\/]+)*[^\\/:*?\"'<>|\r\n,;)]*|"
                   r"(?<![\w/.:~])/(?:home|Users|mnt|media)/[^\s\"',;)]*")


def _names(cfg: dict) -> list[str]:
    try:
        login = getpass.getuser()
    except Exception:
        login = ""
    found = [login, platform.node(), str(cfg.get("user_name") or ""), *str(cfg.get("user_name") or "").split()]
    return sorted({x for x in found if len(x) > 2 and x.lower() not in ("user", "root", "admin", "chronos")}, key=len, reverse=True)


def _link(m) -> str:
    """Chronos's own services by name; anyone else's could say where you work."""
    host = m.group(1).split("@")[-1].split(":")[0].lower()
    if host.endswith(".ts.net"):
        return "[phone address]"
    return f"[link to {host}]" if host.endswith(_SERVICES) else "[link]"


def scrub(text: str, cfg: dict | None = None) -> str:
    """The same text without keys, names, addresses, and files that aren't Chronos's own."""
    cfg = cfg or {}
    t = activity.redact(text)
    for folder in {str(ROOT), str(ROOT).replace("\\", "\\\\"), ROOT.as_posix()}:
        t = re.sub(re.escape(folder) + r"(?=$|[\\/\s\"'),:;])", "<chronos>", t, flags=re.I)
    venv = {str(Path(sys.prefix)), str(Path(sys.prefix)).replace("\\", "\\\\"), str(Path(sys.base_prefix)),
            str(Path(sys.base_prefix)).replace("\\", "\\\\")} - {"/usr", "/"}
    for folder in sorted(venv, key=len, reverse=True):
        t = re.sub(re.escape(folder) + r"(?=$|[\\/\s\"'),:;])", "<python>", t, flags=re.I)
    t = _WORDS.sub("[words]", t)
    t = _EMAIL.sub("[email]", t)
    t = _URL.sub(_link, t)
    t = _TAILNET.sub("[phone address]", t)
    t = _IP.sub("[address]", t)
    t = _FILE.sub("[a file]", t)
    for name in _names(cfg):
        t = re.sub(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", "[name]", t, flags=re.I)
    return t


def from_log(text: str, cfg: dict | None = None, most: int = LINES) -> str:
    """The lines of a log that are about the machinery. What's left out is counted."""
    out, left, keep = [], 0, False

    def told():
        nonlocal left
        if left:
            out.append(f"    ({left} line{'s' * (left != 1)} about what was said and done, left out)")
            left = 0
    for line in text.splitlines():
        m = _LINE.match(line)
        if m:
            tag, rest = m.group(2) or "", line[m.end(1) + 1:]
            keep = tag in _SHOWN or bool(_ENGINE.match(rest))
            if not keep and tag in ("perm", "task", "routine", "reminder", "checkpoint", "words", "tool", "console") and _TROUBLE.search(rest):
                err = re.search(r"\b([A-Z]\w*(?:Error|Exception|Timeout)\w*)\(?", rest)
                told()
                out.append(f"{m.group(1)} [{tag}] " + (f"something went wrong ({err.group(1)})" if err else "something didn't work"))
                keep = bool(err)
                continue
        if keep:
            told()
            out.append(line[:600])
        else:
            left += 1
    told()
    return scrub("\n".join(out[-most:]), cfg)


def _tail(path: Path, size: int = 400_000) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            start = max(0, f.tell() - size)
            f.seek(start)
            text = f.read().decode("utf-8", "replace")
        return text.split("\n", 1)[-1] if start else text
    except OSError:
        return ""


def _settings(cfg: dict) -> str:
    out = []
    for k in sorted(cfg):
        if cfg[k] == DEFAULTS.get(k):
            continue
        v = "(set)" if k in _PRIVATE or k not in DEFAULTS else scrub(str(cfg[k]), cfg)[:120]
        out.append(f"{k}: {v}")
    return "\n".join(out) or "all as they came"


def _versions() -> str:
    from importlib.metadata import PackageNotFoundError, version
    out = [f"Python {sys.version.split()[0]}", f"{platform.system()} {platform.release()} {platform.version()}"]
    for p in _PARTS:
        try:
            out.append(f"{p} {version(p)}")
        except PackageNotFoundError:
            out.append(f"{p}: not installed")
    return "\n".join(out)


def _updates() -> str:
    from chronos import update
    rec = update.record()
    out = [f"version {update.version()[:12] or 'unknown'}"]
    out += [f"{k}: {rec[k]}" for k in ("status", "why", "to", "good", "settled") if rec.get(k)]
    if rec.get("checked"):
        out.append(f"checked: {datetime.fromtimestamp(float(rec['checked'])):%Y-%m-%d %H:%M}")
    if rec.get("held"):
        out.append(f"waiting, because these were changed here: {', '.join(map(str, rec['held'].get('files') or []))[:600]}")
    return "\n".join(out)


def _flat(h, pad: str = "") -> list[str]:
    out = []
    for k, v in h.items():
        if isinstance(v, dict):
            out += [f"{pad}{k}:"] + _flat(v, pad + "  ")
        elif k not in ("recent_problems",):
            out.append(f"{pad}{k}: {round(v, 2) if isinstance(v, float) else v}")
    return out


def make(health: dict | None = None) -> str:
    """The report, ready to read. `health`: what the Health page shows, when Chronos is running."""
    cfg = load()
    parts = [("Updates", _updates), ("How it's doing", lambda: "\n".join(_flat(health)) if health else "Chronos wasn't running."),
             ("Settings that were changed", lambda: _settings(cfg)), ("Versions", _versions),
             ("The log", lambda: from_log(_tail(STATE_DIR / "chronos.log.1", 100_000) + _tail(STATE_DIR / "chronos.log"), cfg)),
             ("What it printed", lambda: from_log(_tail(STATE_DIR / "chronos.out", 60_000), cfg, 120))]
    out = [f"Chronos problem report, {datetime.now():%Y-%m-%d %H:%M}",
           "Made on this PC because it was asked for. It hasn't been sent anywhere.",
           "Left out: what was said, memory, reminders, calendars, names, addresses and file names.",
           "Have a look through before you send it."]
    for title, fn in parts:
        try:
            body = fn()
        except Exception as e:                      # a report about a problem mustn't stop at one
            body = f"(couldn't be read: {type(e).__name__})"
        out += ["", f"== {title} ==", scrub(body, cfg).strip() or "(nothing)"]
    return "\n".join(out) + "\n"


def folder() -> Path:
    """Downloads, wherever it's been moved to."""
    if sys.platform == "win32":
        import ctypes
        import uuid
        try:
            where = ctypes.c_wchar_p()
            which = uuid.UUID("{374DE290-123F-4565-9164-39C4925E467B}").bytes_le
            if ctypes.windll.shell32.SHGetKnownFolderPath(which, 0, None, ctypes.byref(where)) == 0 and where.value:
                got = Path(where.value)
                ctypes.windll.ole32.CoTaskMemFree(where)
                if got.is_dir():
                    return got
        except Exception:
            pass
    d = Path.home() / "Downloads"
    return d if d.is_dir() else STATE_DIR


def save(health: dict | None = None, show: bool = True) -> Path:
    """Make it, put it in Downloads, and open it to be read."""
    path = folder() / f"Chronos report {time.strftime('%Y-%m-%d %H%M%S')}.txt"
    path.write_text(make(health), encoding="utf-8")
    if show and sys.platform == "win32":
        try:
            os.startfile(path)                      # noqa: S606 (our own text file)
        except OSError:
            pass
    return path
