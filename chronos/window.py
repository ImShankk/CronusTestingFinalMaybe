"""Opening the face: in its own app window when asked (the --app mode of Edge
or Chrome: no tabs, no address bar, its own taskbar entry), otherwise in the
default browser."""
from __future__ import annotations

import json
import os
import subprocess
import urllib.request
import webbrowser


def _app_browser() -> str | None:
    roots = [os.environ.get(k, "") for k in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
    for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
        for root in roots:
            path = os.path.join(root, rel)
            if root and os.path.exists(path):
                return path
    return None


def open_face(url: str, app: bool = False) -> None:
    exe = _app_browser() if app else None
    if exe:
        try:
            subprocess.Popen([exe, f"--app={url}", "--window-size=1280,860"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            pass
    webbrowser.open(url)


def is_chronos(url: str) -> bool:
    """Is the thing answering on this port a running Chronos?"""
    try:
        with urllib.request.urlopen(url + "state", timeout=2) as r:
            return "captions" in json.loads(r.read())
    except Exception:
        return False
