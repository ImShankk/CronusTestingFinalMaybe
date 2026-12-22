"""Updates itself from GitHub, so you never have to run `git pull`.

When the desktop app starts, and every 20 minutes while it runs, Chronos
asks GitHub whether its branch has moved on. A new version is only kept if it
earns it:

  1. GitHub's own test run for that version must have passed. (If there's no
     result to be had, it waits two hours, then relies on the steps below.)
  2. This folder must have no edits of its own. It is only ever fast-forwarded:
     never a merge, never a rewrite, and local work is left exactly as it is.
  3. New packages install, if requirements.txt changed.
  4. The new code passes a self-test here, in a separate process, before
     anything restarts.
  5. The engine is restarted, silently, once you've been quiet for a few
     minutes, and has to come up and stay up.

If 3, 4 or 5 fails, Chronos goes back to the version that worked, says so,
and doesn't try that version again. state/update.json keeps the record.

Switch it off with "auto_update": false in chronos.json.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from chronos.config import ROOT, STATE_DIR
from chronos.log import log

CHECK_EVERY_S = 20 * 60
NO_RESULT_WAIT_S = 2 * 3600        # how long to wait for a test result that may never come
PROBATION_S = 180                  # a new version has to stay up this long to be kept
MAX_STARTS = 3                     # launches it gets before Chronos goes back
# Files the desktop shell itself has loaded: a change to these needs the
# whole app restarted, not just the engine.
SHELL_FILES = ("chronos/desktop.py", "chronos/__main__.py", "chronos/config.py", "chronos/log.py",
               "chronos/update.py", "chronos/window.py", "Chronos.pyw")


# ---- the record -------------------------------------------------------------------

def _record_file(root: Path) -> Path:
    return (STATE_DIR if root == ROOT else root / "state") / "update.json"


def record(root: Path = ROOT) -> dict:
    """{"status": "trying" | "good" | "undone", "from", "to", "starts", "shell",
    "bad": [versions that failed here], "seen": {version: first seen}, "checked", "why"}"""
    try:
        data = json.loads(_record_file(root).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _note(root: Path, **changes) -> dict:
    data = {**record(root), **changes}
    path = _record_file(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        log(f"[update] couldn't write the update record: {e!r}")
    return data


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


def test_result(url: str, version: str, timeout: float = 10) -> str:
    """What GitHub's test run says about a version: "passed", "failed",
    "waiting", "none" (nothing to go on), or "n/a" (not on GitHub)."""
    m = re.search(r"github\.com[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url or "")
    if not m:
        return "n/a"
    from chronos.webpush import _tls
    req = urllib.request.Request(
        f"https://api.github.com/repos/{m.group(1)}/{m.group(2)}/commits/{version}/check-runs?per_page=100",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "chronos-updater"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_tls()) as r:
            runs = json.loads(r.read()).get("check_runs") or []
    except (OSError, ValueError, AttributeError) as e:         # offline, private, or asked too often
        log(f"[update] no test result from GitHub: {e!r}")
        return "none"
    if not runs:
        return "none"
    if any(r.get("conclusion") not in ("success", "neutral", "skipped", None) for r in runs):
        return "failed"
    return "passed" if all(r.get("status") == "completed" for r in runs) else "waiting"


def check_and_pull(root: Path = ROOT, now: float | None = None) -> dict:
    """Fast-forward to the latest version if there is one that may be tried.
    Returns {"updated": bool, "from", "to", "files": [...], "why": str}."""
    r = _check_and_pull(root, time.time() if now is None else now)
    if (root / ".git").exists():
        _note(root, checked=time.time(), why=r["why"])
    return r


def _check_and_pull(root: Path, now: float) -> dict:
    no = lambda why: {"updated": False, "why": why}
    if not (root / ".git").exists():
        return no("not a git checkout")
    up = upstream(root)
    if not up:
        return no("no branch to follow")
    remote, _, branch = up.partition("/")
    code, out = _git("fetch", "--quiet", remote, branch, root=root, timeout=60)
    if code != 0:
        return no(f"couldn't reach GitHub: {out[:200]}")
    _, head = _git("rev-parse", "HEAD", root=root)
    _, new = _git("rev-parse", up, root=root)
    if not new or head == new:
        return no("up to date")
    if _git("merge-base", "--is-ancestor", "HEAD", up, root=root)[0] != 0:
        return no("this folder has its own commits; leaving it alone")
    code, dirty = _git("status", "--porcelain", "--untracked-files=no", root=root)
    if code != 0 or dirty:
        return no("this folder has edits of its own; leaving it alone")
    rec = record(root)
    if new in rec.get("bad", []):
        return no(f"{new[:7]} didn't work here; waiting for a newer version")
    _, url = _git("remote", "get-url", remote, root=root)
    tests = test_result(url, new)
    if tests == "failed":
        return no(f"{new[:7]} failed its tests; waiting for a newer version")
    if tests == "waiting":
        return no(f"{new[:7]} is still being tested")
    if tests == "none":
        first = float(rec.get("seen", {}).get(new) or now)
        _note(root, seen={new: first})
        if now - first < NO_RESULT_WAIT_S:
            return no(f"{new[:7]} has no test result yet")
        log(f"[update] {new[:7]} still has no test result; relying on the self-test")
    _, names = _git("diff", "--name-only", head, new, root=root)
    files = [n for n in names.splitlines() if n]
    # Not proven yet? Then the version before it is still the one to go back to.
    unproven = rec.get("status") == "trying"
    _note(root, status="trying", to=new, starts=0, seen={}, **{"from": rec["from"] if unproven else head},
          shell=any(f in SHELL_FILES for f in files) or bool(unproven and rec.get("shell")))
    code, out = _git("merge", "--ff-only", "--quiet", up, root=root)
    if code != 0:
        _note(root, status=rec.get("status", "good"), to=rec.get("to"), **{"from": rec.get("from")})
        return no(f"couldn't update: {out[:200]}")
    log(f"[update] {head[:7]} -> {new[:7]} ({len(files)} files)")
    return {"updated": True, "from": head[:7], "to": new[:7], "files": files, "why": "updated"}


# ---- trying it, keeping it, going back ------------------------------------------------

def _python() -> str:
    exe = Path(sys.executable)
    return str(exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe)


def self_test(root: Path = ROOT, timeout: float = 120) -> tuple[bool, str]:
    """Does the code in this folder load, and do its safety rules hold? In a
    separate process, so a broken version can't take this one with it."""
    try:
        p = subprocess.run([_python(), "-m", "chronos", "selftest"], cwd=str(root), capture_output=True, text=True,
                           timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"the self-test didn't finish: {e!r}"[:300]
    return p.returncode == 0, "" if p.returncode == 0 else (p.stderr or p.stdout).strip()[-400:]


def undo(why: str, root: Path = ROOT, blame: bool = True) -> bool:
    """Back to the last version that worked. `--keep` refuses rather than
    lose an edit of yours. blame=False: not the version's fault, so it may be
    tried again."""
    rec = record(root)
    good = rec.get("from")
    if rec.get("status") != "trying" or not good:
        return False
    code, out = _git("reset", "--keep", "--quiet", good, root=root)
    if code != 0:
        log(f"[update] couldn't go back to {good[:7]}: {out[:300]}")
        return False
    bad = ([*rec.get("bad", []), rec["to"]] if blame else rec.get("bad", []))[-20:]
    _note(root, status="undone", bad=bad, why=f"went back to {good[:7]}: {why}"[:400])
    log(f"[update] went back to {good[:7]} from {str(rec.get('to'))[:7]}: {why}")
    ensure_requirements(root)
    return True


def keep(shell_version: str | None = None, root: Path = ROOT) -> bool:
    """The new version came up and stayed up. If the app's own files changed,
    only an app running them can vouch for that part."""
    rec = record(root)
    if rec.get("status") != "trying":
        return False
    if rec.get("shell") and shell_version != rec.get("to"):
        return False
    _note(root, status="good", starts=0, why="updated")
    log(f"[update] keeping {str(rec.get('to'))[:7]}")
    return True


def starting(root: Path = ROOT) -> bool:
    """Called first thing at every launch of the app. A version that has been
    launched this often without once staying up is undone here. True: it was,
    so start again."""
    rec = record(root)
    if rec.get("status") != "trying":
        return False
    starts = int(rec.get("starts") or 0) + 1
    if starts > MAX_STARTS:
        return undo("it never stayed up", root)
    _note(root, starts=starts)
    return False


def closed_normally(root: Path = ROOT) -> None:
    """You quit before the new version had proved itself: that isn't a failure."""
    if record(root).get("status") == "trying":
        _note(root, starts=0)


def version(root: Path = ROOT) -> str:
    return _git("rev-parse", "HEAD", root=root)[1] if (root / ".git").exists() else ""


def install_requirements(root: Path = ROOT) -> bool:
    """New packages, into the Python Chronos runs on."""
    try:
        p = subprocess.run([_python(), "-m", "pip", "install", "--quiet", "-r", str(root / "requirements.txt")],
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
    """After check_and_pull took a new version: install its packages and
    self-test it. If either fails, go back and say so ("updated": False).
    Adds "shell": True when the app itself must restart to pick it up."""
    files = result.get("files") or []
    if "requirements.txt" in files and ensure_requirements(root) is False:
        undo("its packages wouldn't install", root, blame=False)
        return dict(result, updated=False, why="its packages wouldn't install; still on the old version")
    ok, why = self_test(root)
    if not ok:
        log(f"[update] self-test failed: {why}")
        undo(f"it failed the self-test: {(why.splitlines() or [''])[0][:160]}", root)
        return dict(result, updated=False, undone=True, why="the new version failed its self-test")
    return dict(result, shell=any(f in SHELL_FILES for f in files))
