"""How this PC is doing: disk space, drives that are failing, memory, and the
graphics card's temperature.

Read from Windows on this PC and kept only for a few minutes, in memory. A
warning needs a trouble that lasts: one busy moment is a PC doing its job.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass

GB = 2**30
LASTS_S = 10 * 60                   # this long before it's a problem and not a moment
GAP_S = 5 * 60                      # no reading for this long (asleep): start counting again
DISKS_S = 9 * 60
MEMORY_FULL, MEMORY_FINE = 93, 80   # percent
HOT, COOL = 88, 80                  # degrees


# ---- readings -------------------------------------------------------------------------------

def disks() -> list[dict]:
    """This PC's own drives (not USB sticks, discs or network folders)."""
    import psutil
    out = []
    for p in psutil.disk_partitions(all=False):
        opts = p.opts.lower().split(",")
        if sys.platform == "win32" and "fixed" not in opts or "cdrom" in opts:
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except OSError:
            continue
        if u.total >= 20 * GB:                       # smaller ones are recovery partitions, meant to be full
            out.append({"name": p.mountpoint.rstrip("\\/").rstrip(":") or "main", "free": u.free, "total": u.total})
    return out[:12]


def memory() -> dict:
    import psutil
    m = psutil.virtual_memory()
    return {"percent": m.percent, "total": m.total, "free": m.available}


# what Windows calls programs, and what people call them
_NAMES = {"msedge": "Edge", "chrome": "Chrome", "firefox": "Firefox", "code": "VS Code", "msedgewebview2": "app windows (WebView)",
          "memory compression": "", "vmmem": "a virtual machine", "vmmemwsl": "Linux (WSL)", "explorer": "File Explorer",
          "python": "Python", "pythonw": "Python",
          "msmpeng": "Windows Defender", "searchhost": "Windows Search", "dwm": "the Windows desktop", "csrss": "", "svchost": "Windows services", "system": "", "registry": "", "system idle process": ""}


def _program(name) -> str:
    name = "".join(c for c in str(name or "") if c.isprintable())[:40]
    name = name[:-4] if name.lower().endswith(".exe") else name
    return _NAMES.get(name.lower(), name)


def _top(total: dict, n: int) -> list:
    return sorted(((k, v) for k, v in total.items() if k), key=lambda kv: -kv[1])[:n]


def biggest(n: int = 5) -> list[tuple[str, int]]:
    """What's using the most memory, each program's processes added up. Takes
    up to a second, so only when it's needed."""
    import psutil
    total: dict[str, int] = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        if p.info.get("memory_info"):
            name = _program(p.info["name"])
            total[name] = total.get(name, 0) + p.info["memory_info"].rss
    return _top(total, n)


def busiest(n: int = 5, over: float = 1.0) -> tuple[float, list[tuple[str, float]]]:
    """How hard the processor is working, and on what, watched for a second
    (percent of the whole processor)."""
    import psutil

    def used() -> dict:
        out = {}
        for p in psutil.process_iter(["name", "cpu_times", "create_time"]):
            t = p.info.get("cpu_times")
            if t:
                out[p.pid, p.info["create_time"]] = (_program(p.info["name"]), t.user + t.system)
        return out
    psutil.cpu_percent(None)
    a, t0 = used(), time.monotonic()
    time.sleep(over)
    whole, b, took = psutil.cpu_percent(None), used(), time.monotonic() - t0
    share: dict[str, float] = {}
    for k, (name, t) in b.items():
        if k in a:
            share[name] = share.get(name, 0) + 100 * (t - a[k][1]) / took / (psutil.cpu_count() or 1)
    return whole, _top(share, n)


_nvml = None


def graphics() -> dict | None:
    """The NVIDIA card's temperature and memory, asked of its own driver
    (nvml.dll), or None. It starts nothing on the card."""
    global _nvml
    if sys.platform != "win32" or _nvml is False:
        return None
    import ctypes
    try:
        if _nvml is None:
            lib = ctypes.WinDLL(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvml.dll"))
            if lib.nvmlInit_v2() != 0:
                raise OSError("no NVIDIA card")
            _nvml = lib

        class Mem(ctypes.Structure):
            _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]
        card, temp, mem = ctypes.c_void_p(), ctypes.c_uint(), Mem()
        if _nvml.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(card)) != 0 or \
                _nvml.nvmlDeviceGetTemperature(card, 0, ctypes.byref(temp)) != 0:
            return None
        ok = _nvml.nvmlDeviceGetMemoryInfo(card, ctypes.byref(mem)) == 0
        return {"temp": temp.value, "used": mem.used if ok else 0, "total": mem.total if ok else 0}
    except (OSError, AttributeError):
        _nvml = False
        return None


def drives() -> list[dict] | None:
    """Whether Windows thinks each drive is healthy ("Healthy", "Warning",
    "Unhealthy"), or None if it can't say. Takes a second or two: once a day."""
    if sys.platform != "win32":
        return None
    ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    try:
        p = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command",
                            "ConvertTo-Json -Compress @(Get-PhysicalDisk | ForEach-Object { @{ name = $_.FriendlyName; "
                            "health = [string]$_.HealthStatus } })"],
                           capture_output=True, text=True, timeout=40, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        rows = json.loads(p.stdout or "[]")
        rows = rows if isinstance(rows, list) else [rows]
        return [{"name": " ".join(str(r.get("name") or "a drive").split())[:60], "health": str(r.get("health") or "")} for r in rows]
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        return None


_disks: tuple[float, list] = (-1e9, [])


def read() -> dict:
    """A quick look: well under a tenth of a second. The drives are only
    asked every few minutes, so one that's gone to sleep can stay asleep."""
    global _disks
    if time.monotonic() - _disks[0] > DISKS_S:
        _disks = (time.monotonic(), disks())
    return {"disks": _disks[1], "memory": memory(), "graphics": graphics()}


# ---- judging them ------------------------------------------------------------------------------

@dataclass
class Trouble:
    key: str                        # said once under this name
    topic: str
    text: str
    line: str
    ask: str = ""                   # what Chronos could do about it, if you say so
    urgent: bool = False
    until: float = 0.0              # after this it's no longer true


def gb(n: float) -> str:
    v = n / GB
    return f"{v:.0f}" if v >= 10 else f"{v:.1f}".removesuffix(".0")


def _short_of_space(d: dict) -> str:
    """"" or "low" or "critical"."""
    free, total = d["free"], d["total"]
    return ("critical" if free < min(3 * GB, total * 0.02) else "low" if free < min(15 * GB, total * 0.10) else "")


class Watch:
    """Remembers just enough to tell a problem from a busy moment."""

    def __init__(self):
        self._since: dict[str, float] = {}          # what's been wrong without a break, and since when
        self._last = 0.0

    def look(self, r: dict, mono: float, week: str, top=biggest) -> tuple[list[Trouble], set[str]]:
        """(what's wrong and has lasted, what's fine again). `mono` is a clock
        that only goes forward, `week` this week's name: memory and heat are
        said once a week at most, however often it happens."""
        if mono - self._last > GAP_S:
            self._since.clear()                     # it was asleep: what was true before may not be now
        self._last = mono
        bad: list[Trouble] = []
        fine: set[str] = set()

        def lasted(name: str, wrong: bool) -> bool:
            if not wrong:
                self._since.pop(name, None)
                return False
            return mono - self._since.setdefault(name, mono) >= LASTS_S

        for d in r.get("disks") or []:
            name, how = d["name"], _short_of_space(d)
            label = f"{name} drive" if len(name) == 1 else f"“{name}” drive"
            for level in ("low", "critical"):
                if lasted(f"space:{name}:{level}", how == level):
                    bad.append(Trouble(f"space:{name}:{level}", "space",
                                       f"Your {label} is {'almost completely' if level == 'critical' else 'nearly'} full: "
                                       f"{gb(d['free'])} gigabytes left out of {gb(d['total'])}.",
                                       f"{label}: {gb(d['free'])} GB free of {gb(d['total'])}",
                                       "Want me to see what's taking up the space?", level == "critical"))
            if lasted(f"room:{name}", d["free"] > 1.5 * min(15 * GB, d["total"] * 0.10)):
                fine |= {f"space:{name}:low", f"space:{name}:critical"}

        m = r.get("memory") or {}
        if m and lasted("memory", m["percent"] >= MEMORY_FULL):
            most = (top() or [("", 0)])[0]
            bad.append(Trouble(f"memory:{week}", "memory", "Your PC has been almost out of memory for ten minutes, so it may be slow."
                               + (f" {most[0]} is using the most, {gb(most[1])} gigabytes." if most[0] else ""),
                               f"Memory {m['percent']:.0f}% full" + (f"; {most[0]} is using {gb(most[1])} GB" if most[0] else "")))
        if m and m["percent"] < MEMORY_FINE:
            fine.add("memory:")
        g = r.get("graphics")
        if g and lasted("heat", g["temp"] >= HOT):
            bad.append(Trouble(f"heat:{week}", "heat", f"Your graphics card has been at {g['temp']} degrees or so for ten minutes, "
                               f"which is hotter than it should be. It may be worth checking its fans, or the dust in the case.",
                               f"Graphics card at {g['temp']}°C"))
        if g and g["temp"] < COOL:
            fine.add("heat:")
        return bad, fine

    @staticmethod
    def failing(found: list[dict] | None) -> list[Trouble]:
        return [Trouble(f"drive:{d['name']}:{d['health']}", "drives",
                        f"Windows says one of your drives, {d['name']}, isn't healthy any more. Drives like that can fail without "
                        f"warning, so I'd back up anything important on it soon.",
                        f"{d['name']}: Windows says “{d['health']}”", urgent=True)
                for d in found or [] if d["health"].lower() in ("warning", "unhealthy")]


def report(r: dict, top: list[tuple[str, int]], health: list[dict] | None, busy: tuple | None = None) -> str:
    """The same readings in words, for the conversation to read."""
    m = r["memory"]
    out = []
    if busy:
        on = ", ".join(f"{n} {v:.0f}%" for n, v in busy[1] if v >= 2)
        out.append(f"Processor: {busy[0]:.0f}% busy" + (f" (most of it {on})." if on else "."))
    if m:
        out.append(f"Memory: {m['percent']:.0f}% used of {gb(m['total'])} GB.")
    out += [f"Drive {d['name']}: {gb(d['free'])} GB free of {gb(d['total'])}" + (" (nearly full)." if _short_of_space(d) else ".")
            for d in r["disks"]]
    g = r.get("graphics")
    if g:
        out.append(f"Graphics card: {g['temp']} degrees, {gb(g['used'])} of {gb(g['total'])} GB of its memory in use.")
    if health:
        out.append("Drive health, says Windows: " + "; ".join(f"{d['name']}: {d['health'] or 'unknown'}" for d in health) + ".")
    top = [(n, b) for n, b in top if b > GB // 10]
    if top:
        out.append("Using the most memory: " + ", ".join(f"{n} {gb(b)} GB" for n, b in top) + ".")
    return "\n".join(out)
