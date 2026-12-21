"""Tailscale: how the phone reaches this PC from anywhere.

Tailscale (free for personal use) joins your own devices into a private
network. `tailscale serve` then gives this PC an HTTPS address on that
network only, e.g. https://desktop-name.tailnet.ts.net, and passes requests
to Chronos on 127.0.0.1. Nobody outside your Tailscale account can reach
it; Chronos never listens on any other address.

Never use `tailscale funnel` for Chronos: that would put it on the open
internet.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

DOWNLOAD = "https://tailscale.com/download"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def exe() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
        p = Path(base or "") / "Tailscale" / "tailscale.exe"
        if base and p.exists():
            return str(p)
    return None


def _run(args: list[str], timeout: float = 15) -> tuple[int, str]:
    path = exe()
    if not path:
        return 127, "Tailscale isn't installed"
    try:
        out = subprocess.run([path, *args], capture_output=True, text=True, timeout=timeout,
                             creationflags=_NO_WINDOW)
        return out.returncode, (out.stdout or "") + (out.stderr or "")
    except subprocess.TimeoutExpired as e:
        text = e.stdout or ""
        text = text.decode(errors="replace") if isinstance(text, bytes) else text
        return 124, text
    except OSError as e:
        return 126, str(e)


def status() -> dict:
    """installed, running (signed in and connected), host (this PC's
    Tailscale name), state (Tailscale's own word for it)."""
    if not exe():
        return {"installed": False, "running": False, "host": "", "state": "not installed"}
    code, out = _run(["status", "--json"])
    try:
        data = json.loads(out[out.index("{"):]) if "{" in out else {}
    except ValueError:
        data = {}
    state = str(data.get("BackendState") or ("unreachable" if code else "unknown"))
    host = str((data.get("Self") or {}).get("DNSName") or "").rstrip(".").lower()
    return {"installed": True, "running": state == "Running", "host": host, "state": state}


def serving(port: int) -> bool | None:
    """Is `tailscale serve` passing HTTPS on to Chronos? None = can't tell."""
    code, out = _run(["serve", "status", "--json"])
    if code != 0 or "{" not in out:
        return None
    try:
        data = json.loads(out[out.index("{"):])
    except ValueError:
        return None
    for site in (data.get("Web") or {}).values():
        for h in (site.get("Handlers") or {}).values():
            proxy = str(h.get("Proxy") or "")
            if proxy.rstrip("/").endswith(f":{port}"):
                return True
    return False


def serve(port: int) -> dict:
    """Turn on HTTPS for this PC on the tailnet, passed to Chronos's port.
    The first time, Tailscale may need a one-time switch in the admin console
    (HTTPS certificates and Serve); its link is returned as enable_url."""
    st = status()
    if not st["installed"]:
        return {"ok": False, "error": "Tailscale isn't installed on this PC.", "download": DOWNLOAD}
    if not st["running"]:
        return {"ok": False, "error": f"Tailscale isn't connected on this PC ({st['state']}). "
                                      f"Open Tailscale and sign in."}
    code, out = _run(["serve", "--bg", "--https=443", f"http://127.0.0.1:{port}"], timeout=25)
    m = re.search(r"https://login\.tailscale\.com/\S+", out)
    if m and code != 0:
        return {"ok": False, "enable_url": m.group(0).rstrip(".,"), "host": st["host"],
                "error": "Tailscale needs HTTPS and Serve switched on for your network (one time)."}
    if code != 0:
        return {"ok": False, "error": (out.strip() or f"tailscale serve failed ({code})")[:400]}
    return {"ok": True, "host": st["host"], "url": f"https://{st['host']}/m/"}


def stop_serving(port: int) -> dict:
    code, out = _run(["serve", "--https=443", f"http://127.0.0.1:{port}", "off"])
    return {"ok": code == 0, "output": out.strip()[:300]}
