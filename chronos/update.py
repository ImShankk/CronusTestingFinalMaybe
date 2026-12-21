"""Updates itself from GitHub, so you never have to run `git pull`.

When the desktop app starts, and every 20 minutes while it runs, Chronos
asks GitHub whether its branch has moved on. If it has, and this folder has
no edits of its own, it fast-forwards to the new version (never a merge,
never a rewrite: local work is left exactly as it is). If
requirements.txt changed, the new packages are installed into Chronos's own
Python. The engine is then restarted the next time it's idle, so nothing
you're in the middle of is cut off.

Switch it off with "auto_update": false in chronos.json.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

from chronos.config import ROOT, STATE_DIR
from chronos.log import log

CHECK_EVERY_S = 20 * 60
# Files the desktop shell itself has loaded: a change to these needs the
# whole app restarted, not just the engine.
SHELL_FILES = ("chronos/desktop.py", "chronos/__main__.py", "chronos/config.py", "chronos/log.py",
               "Chronos.pyw")


def _git(*args: str, root: Path = ROOT, timeout: float = 60) -> tuple[int, str]:
    git = shutil.which("git")
    if not git:
        return 127, "git isn't installed"
    try:
        p = subprocess.run([git, "-C", str(root), *args], capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return p.returncode, (p.stdout or p.stderr or "").strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, repr(e)


def upstream(root: Path = ROOT) -> str | None:
    """The branch this checkout follows, e.g. origin/main."""
    code, out = _git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", root=root)
    if code == 0 and out:
        return out
    code, branch = _git("rev-parse", "--abbrev-ref", "HEAD", root=root)
    if code != 0 or not branch or branch == "HEAD":
        return None
    return f"origin/{branch}"


def check_and_pull(root: Path = ROOT) -> dict:
    """Fast-forward to the latest version if there is one. Returns
    {"updated": bool, "from", "to", "files": [...], "why": str}."""
    if not (root / ".git").exists():
        return {"updated": False, "why": "not a git checkout"}
    up = upstream(root)
    if not up:
        return {"updated": False, "why": "no branch to follow"}
    remote, _, branch = up.partition("/")
    code, out = _git("fetch", "--quiet", remote, branch, root=root, timeout=60)
    if code != 0:
        return {"updated": False, "why": f"couldn't reach GitHub: {out[:200]}"}
    _, head = _git("rev-parse", "HEAD", root=root)
    _, new = _git("rev-parse", up, root=root)
    if not new or head == new:
        return {"updated": False, "why": "up to date"}
    if _git("merge-base", "--is-ancestor", "HEAD", up, root=root)[0] != 0:
        return {"updated": False, "why": "this folder has its own commits; leaving it alone"}
    code, dirty = _git("status", "--porcelain", "--untracked-files=no", root=root)
    if code != 0 or dirty:
        return {"updated": False, "why": "this folder has edits of its own; leaving it alone"}
    _, names = _git("diff", "--name-only", head, new, root=root)
    code, out = _git("merge", "--ff-only", "--quiet", up, root=root)
    if code != 0:
        return {"updated": False, "why": f"couldn't update: {out[:200]}"}
    files = [n for n in names.splitlines() if n]
    log(f"[update] {head[:7]} -> {new[:7]} ({len(files)} files)")
    return {"updated": True, "from": head[:7], "to": new[:7], "files": files, "why": "updated"}


def install_requirements(root: Path = ROOT) -> bool:
    """New packages, into the Python Chronos runs on."""
    exe = Path(sys.executable)
    py = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe
    try:
        p = subprocess.run([str(py), "-m", "pip", "install", "--quiet", "-r", str(root / "requirements.txt")],
                           capture_output=True, text=True, timeout=900,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"[update] installing packages failed: {e!r}")
        return False
    if p.returncode != 0:
        log(f"[update] installing packages failed: {(p.stderr or p.stdout)[-400:]}")
    return p.returncode == 0


def ensure_requirements(root: Path = ROOT, stamp: Path | None = None) -> bool | None:
    """Install requirements.txt if it changed since the last install here
    (however it changed: an update, or a `git pull` by hand). None: nothing
    to do."""
    stamp = stamp or STATE_DIR / "requirements.sha256"
    try:
        digest = hashlib.sha256((root / "requirements.txt").read_bytes()).hexdigest()
    except OSError:
        return None
    try:
        if stamp.read_text(encoding="utf-8").strip() == digest:
            return None
    except OSError:
        pass
    log("[update] requirements changed; installing")
    ok = install_requirements(root)
    if ok:
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(digest, encoding="utf-8")
    return ok


def apply(result: dict, root: Path = ROOT) -> dict:
    """After an update: install packages if they changed. Adds "shell": True
    when the desktop shell itself must restart to pick it up."""
    files = result.get("files") or []
    if "requirements.txt" in files:
        ensure_requirements(root)
    result["shell"] = any(f in SHELL_FILES for f in files)
    return result
