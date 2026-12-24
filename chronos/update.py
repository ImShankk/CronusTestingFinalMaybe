"""Updates itself from GitHub, so you never have to run `git pull`.

When the desktop app starts, and every 20 minutes while it runs, Chronos
asks GitHub whether its branch has moved on. A new version is only kept if it
earns it:

  1. GitHub's own test run for that version must have passed. (If there's no
     result to be had, it waits two hours, then relies on the steps below.)
  2. Changes of your own in this folder stay in it. If the new version leaves
     those files alone, it goes in around them; if it changes other lines in
     them, both are put together, with a copy of yours on a branch,
     kept/<date>. (Only once you've left the files alone for an hour.) If you
     both changed the same lines, or you've committed something, nothing
     happens: the update waits (`held`) and Chronos says so. "Update anyway"
     (`take`) then keeps yours on such a branch and takes the new version.
  3. New packages install, if requirements.txt changed.
  4. The new code passes a self-test here, in a separate process, before
     anything restarts.
  5. The engine is restarted, silently, once you've been quiet for a few
     minutes, and has to come up and stay up.

If 3, 4 or 5 fails, Chronos goes back to the version that worked, with your
changes as they were, says so, and doesn't try that version again.
state/update.json keeps the record.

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
HELD_S = 3 * 3600                  # an update held up by your own changes this long is worth a word
LEFT_ALONE_S = 3600                # files you've changed yourself: not while you may still be at it
# Files the desktop shell itself has loaded: a change to these needs the
# whole app restarted, not just the engine.
SHELL_FILES = ("chronos/desktop.py", "chronos/__main__.py", "chronos/config.py", "chronos/log.py",
               "chronos/update.py", "chronos/window.py", "Chronos.pyw")


# ---- the record -------------------------------------------------------------------

def _record_file(root: Path) -> Path:
    return (STATE_DIR if root == ROOT else root / "state") / "update.json"


def record(root: Path = ROOT) -> dict:
    """{"status": "trying" | "good" | "undone", "from", "to", "starts", "shell",
    "bad": [versions that failed here], "seen": {version: first seen}, "checked", "why",
    "held": {"to", "files", "commits", "behind"} while your own changes are in the way,
    "kept", "left": the branch they were kept on, and the files as they were left}"""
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


def _tell(root: Path, event: str, **more) -> None:
    """...and on the Activity page."""
    if root == ROOT:
        from chronos import activity
        activity.record("update", event=event, **more)


def _git(*args: str, root: Path = ROOT, timeout: float = 60, env: dict | None = None) -> tuple[int, str]:
    git = shutil.which("git")
    if not git:
        return 127, "git isn't installed"
    try:
        p = subprocess.run([git, "-C", str(root), *args], capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace", env={**os.environ, **env} if env else None,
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


# ---- changes of your own -----------------------------------------------------------------
def _names(*args: str, root: Path) -> list[str]:
    code, out = _git(*args, "-z", root=root)
    return [n for n in out.split("\0") if n] if code == 0 else []


def _busy(root: Path) -> bool:
    """You're in the middle of a merge or the like."""
    code, folder = _git("rev-parse", "--absolute-git-dir", root=root)
    return code != 0 or any((Path(folder) / n).exists() for n in
                            ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "index.lock"))


def _yours(root: Path, up: str) -> dict:
    """What this folder has that no version on GitHub had: {"commits": how
    many, "files": [...], "clash": [those the new version changes too]}."""
    base = _git("merge-base", "HEAD", up, root=root)[1]
    files = _names("diff", "--name-only", base, root=root)
    theirs = set(_names("diff", "--name-only", base, up, root=root))
    clash = [f for f in files if f in theirs]
    new = _names("diff", "--name-only", "--diff-filter=A", base, up, root=root)      # a file of yours git doesn't know...
    clash += [f for f in new if f not in clash and (root / f).exists()]              # ...where a new one is to go
    commits = _git("rev-list", "--count", f"{up}..HEAD", root=root)[1]
    return {"commits": int(commits) if commits.isdigit() else 0, "files": files, "clash": clash}


def _snapshot(root: Path, also: list[str] = ()) -> str | None:
    """A commit holding this folder exactly as it is now, without touching
    it: your commits, your edits, and `also` (files git doesn't know)."""
    folder = Path(_git("rev-parse", "--absolute-git-dir", root=root)[1])
    index = folder / "chronos-index"
    env = {"GIT_INDEX_FILE": str(index)}
    try:
        shutil.copy2(folder / "index", index)             # its time too: git looks closer at files as new as its index
        when = _git("log", "-1", "--format=%cI", root=root)[1]                       # (the same folder gives the same commit)
        for args in (["add", "-u"], *([["add", "-f", "--", *also]] if also else [])):
            code, out = _git(*args, root=root, env=env)
            if code != 0:
                raise OSError(out[:200])
        code, tree = _git("write-tree", root=root, env=env)
        if code != 0:
            raise OSError(tree[:200])
        who = {f"GIT_{w}_{k}": v for w in ("AUTHOR", "COMMITTER") for k, v in
               (("NAME", "Chronos"), ("EMAIL", "chronos@localhost"), ("DATE", when))}
        code, commit = _git("commit-tree", tree, "-p", "HEAD", "-m", "Your changes, kept by Chronos before an update",
                            root=root, env=who)
        if code != 0:
            raise OSError(commit[:200])
        return commit
    except OSError as e:
        log(f"[update] couldn't keep your changes: {e}")
        return None
    finally:
        try:
            index.unlink()
        except OSError:
            pass


def _tree(what: str, root: Path) -> str:
    return _git("rev-parse", f"{what}^{{tree}}", root=root)[1]


def _together(root: Path, up: str, mine: str) -> str | None:
    """The new version with your changes in it (a tree), or None if both
    change the same lines."""
    code, out = _git("merge-tree", "--write-tree", up, mine, root=root)
    first = out.split("\n")[0].strip()
    return first if code == 0 and re.fullmatch(r"[0-9a-f]{40,64}", first) else None


def _keep_branch(root: Path, commit: str, now: float) -> str | None:
    """kept/2026-12-24-2215, and so on."""
    name = time.strftime("kept/%Y-%m-%d-%H%M", time.localtime(now))
    for n in ("", *(f"-{k}" for k in range(2, 20))):
        code, there = _git("rev-parse", "--verify", "--quiet", f"refs/heads/{name}{n}", root=root)
        if code == 0 and there == commit:
            return name + n
        if code != 0 and _git("branch", name + n, commit, root=root)[0] == 0:
            return name + n
    return None


def _put(root: Path, now: str, head: str, tree: str) -> bool:
    """From the folder as it is (kept in commit `now`) to the branch at `head`
    and the files as in `tree`; what differs between those two is an edit of
    yours. All or nothing: git checks every file before it changes one."""
    was = _git("rev-parse", "HEAD", root=root)[1]
    code, out = _git("read-tree", now, root=root)
    if code == 0:
        _git("update-index", "-q", "--refresh", root=root)
        if _git("diff-files", "--quiet", root=root)[0] != 0:         # not what was kept any more: write nothing over it
            _git("read-tree", was, root=root)
            _git("update-index", "-q", "--refresh", root=root)
            log("[update] a file was changed while I was at it, so I left everything as it is")
            return False
        code, out = _git("read-tree", "-m", "-u", now, tree, root=root)
        if code == 0:
            code, out = _git("reset", "--soft", "--quiet", head, root=root)
    if code != 0:
        log(f"[update] couldn't put the files in place: {out[:300]}")
        _git("read-tree", "--reset", "-u", now, root=root)         # as it was, also if a file was locked half-way
        _git("reset", "--soft", "--quiet", was, root=root)
        head = was
    _git("read-tree", head, root=root)
    _git("update-index", "-q", "--refresh", root=root)
    return code == 0


# ---- a new version ------------------------------------------------------------------------
def check_and_pull(root: Path = ROOT, now: float | None = None) -> dict:
    """Move to the latest version if there is one that may be tried.
    Returns {"updated": bool, "from", "to", "files": [...], "why": str}, and
    "held" if your own changes are in the way."""
    return _look(root, now, False)


def take(root: Path = ROOT, now: float | None = None) -> dict:
    """You said to update, whatever you've changed here: that's kept on a
    branch, and put back on top where it fits. As check_and_pull, with "kept"
    (the branch) and "together" (your changes are still in)."""
    return _look(root, now, True)


def _look(root: Path, now: float | None, anyway: bool) -> dict:
    r = _check_and_pull(root, time.time() if now is None else now, anyway)
    if (root / ".git").exists():
        _note(root, checked=time.time(), why=r["why"], **({} if r.get("offline") else {"held": r.get("held")}))
    return r


def _check_and_pull(root: Path, now: float, anyway: bool) -> dict:
    no = lambda why, **more: {"updated": False, "why": why, **more}
    if not (root / ".git").exists():
        return no("not a git checkout")
    up = upstream(root)
    if not up:
        return no("no branch to follow")
    remote, _, branch = up.partition("/")
    code, out = _git("fetch", "--quiet", remote, branch, root=root, timeout=60)
    if code != 0:
        return no(f"couldn't reach GitHub: {out[:200]}", offline=True)
    _, head = _git("rev-parse", "HEAD", root=root)
    _, new = _git("rev-parse", up, root=root)
    if not new or head == new:
        return no("up to date")
    yours = _yours(root, up)
    behind = _git("rev-list", "--count", f"HEAD..{up}", root=root)[1]
    if behind == "0":
        return no("up to date, with commits of your own")
    if _busy(root):
        return no("you're in the middle of a merge in this folder; waiting")
    if yours["files"] and not anyway and now - _touched(root, yours["files"]) < LEFT_ALONE_S:
        return no("you've been changing files in this folder; waiting until you've left them alone for an hour")
    mine = _snapshot(root, [f for f in yours["clash"] if f not in yours["files"]]) if yours["files"] or yours["clash"] or yours["commits"] else None
    mark = f"{new}+{_tree(mine, root)[:12]}" if mine else new              # (it may be the mix that doesn't work)
    rec = record(root)
    if mark in rec.get("bad", []) or new in rec.get("bad", []):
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
    files = _names("diff", "--name-only", head, new, root=root)
    done = {"updated": True, "from": head[:7], "to": new[:7], "files": files, "why": "updated"}
    # Not proven yet? Then the version before it is still the one to go back to.
    unproven = rec.get("status") == "trying"
    trying = dict(status="trying", to=new, mark=mark, starts=0, seen={}, kept="", left="", together=False, settled=False,
                  shell=any(f in SHELL_FILES for f in files) or bool(unproven and rec.get("shell")))
    before = {k: rec.get(k) for k in ("status", "to", "mark", "from", "kept", "left", "shell", "together", "settled")}
    if unproven and rec.get("kept"):
        return no("the last update is still being tried")       # (going back has to lead to your changes as they were)
    if yours["commits"] or yours["clash"]:
        if mine is None:
            return no("couldn't keep your changes safe, so I left everything as it is")
        both = _together(root, up, mine)
        settled = both == _tree(up, root)                       # all of yours is in the new version already
        if not (anyway or settled or both and not yours["commits"]):
            return no("your own changes here are in the way", held={
                "to": new, "commits": yours["commits"], "files": yours["clash"][:30] or yours["files"][:30],
                "behind": int(behind or 0), "fits": both is not None, "since": (rec.get("held") or {}).get("since") or now})
        if unproven:
            return no("the last update is still being tried; again in a few minutes", held=rec.get("held"))
        kept = _keep_branch(root, mine, now)
        if not kept:
            return no("couldn't keep your changes safe, so I left everything as it is")
        _note(root, **{**trying, "from": head, "kept": kept, "left": both or _tree(up, root),
                       "together": both is not None, "settled": settled})
        if not _put(root, mine, new, both or up):
            _note(root, **before)
            return no("couldn't change the files; is something using them? Everything is as it was")
        log(f"[update] {head[:7]} -> {new[:7]}; what was changed here is on the branch {kept}"
            + (" and still in place" if both else ""))
        _tell(root, "installed", version=new[:7], kept=kept)
        return {**done, "kept": kept, "together": both is not None, "settled": settled}
    _note(root, **{**trying, "from": rec["from"] if unproven else head})
    code, out = _git("merge", "--ff-only", "--quiet", up, root=root)       # (git leaves alone what you changed elsewhere)
    if code != 0:
        # A file saved with other line endings and the same words is no change
        # to `git diff`, but it is to `git merge`: put the files in place here.
        tree = _together(root, up, mine) if mine else up
        code = 0 if tree and _put(root, mine or head, new, tree) else code
    if code != 0:
        _note(root, **before)
        return no(f"couldn't update: {out[:200]}")
    log(f"[update] {head[:7]} -> {new[:7]} ({len(files)} files)")
    _tell(root, "installed", version=new[:7])
    return done


# ---- asked for --------------------------------------------------------------------------
def ask() -> bool:
    """The engine passes on that you want the update now; the desktop app,
    which does the updating, looks for this every second. False: there's no
    desktop app to do it."""
    if not os.environ.get("CHRONOS_DESKTOP"):
        return False
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    (STATE_DIR / "update.ask").write_text(str(time.time()), encoding="utf-8")
    return True


def asked() -> bool:
    """...once each time it's asked."""
    file = STATE_DIR / "update.ask"
    try:
        fresh = time.time() - float(file.read_text(encoding="utf-8")) < 600     # (one from before a crash is stale)
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        fresh = False
    try:
        file.unlink()
    except OSError:
        return False
    return fresh


def your_changes(r: dict) -> str:
    """For the end of "Chronos updated itself.": what became of yours."""
    if not r.get("kept") or r.get("settled"):
        return ""
    return (" Your own changes are still in." if r.get("together") else f" Your own changes are on the branch {r['kept']}.")


def in_the_way(rec: dict) -> str:
    """What holds the update up, in words: "3 files here have changes of your own"."""
    h = rec.get("held") or {}
    n, c = len(h.get("files") or []), int(h.get("commits") or 0)
    files = f"{n}{' or more' if n == 30 else ''} file{'s' * (n != 1)} here {'have' if n != 1 else 'has'} changes of your own"
    return files if n and not c else f"this folder has {c} commit{'s' * (c != 1)} of your own" if c else "" if not h else files


def waiting(now: float) -> list:
    """For the heads-ups: an update that has been held up for a while. Once a
    week is enough to be told."""
    from chronos.health import Trouble
    rec = record()
    h = rec.get("held") or {}
    if not h or now - float(h.get("since") or now) < HELD_S:
        return []
    return [Trouble(f"update:{int(now // (7 * 86400))}", "updates",
                    f"There's an update for me, but {in_the_way(rec)}, so I left it. If you say update anyway, I'll keep "
                    "your changes on a branch first.", f"Update waiting: {in_the_way(rec)}", until=now + 7 * 86400)]


def _touched(root: Path, files: list[str]) -> float:
    """When one of these was last changed."""
    times = []
    for f in files:
        try:
            times.append((root / f).stat().st_mtime)
        except OSError:                     # deleted: its folder knows
            try:
                times.append((root / f).parent.stat().st_mtime)
            except OSError:
                pass
    return max(times, default=0.0)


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
    """Back to the last version that worked, and to your changes as they were
    if they'd been set aside. `--keep` refuses rather than lose an edit of
    yours. blame=False: not the version's fault, so it may be tried again."""
    rec = record(root)
    good = rec.get("from")
    if rec.get("status") != "trying" or not good:
        return False
    if rec.get("kept"):
        code, out = (0, "") if _unkeep(root, rec) else (1, f"see the branch {rec['kept']}")
    else:
        code, out = _git("reset", "--keep", "--quiet", good, root=root)
    if code != 0:
        log(f"[update] couldn't go back to {good[:7]}: {out[:300]}")
        return False
    bad = ([*rec.get("bad", []), rec.get("mark") or rec["to"]] if blame else rec.get("bad", []))[-20:]
    _note(root, status="undone", bad=bad, why=f"went back to {good[:7]}: {why}"[:400])
    log(f"[update] went back to {good[:7]} from {str(rec.get('to'))[:7]}: {why}")
    _tell(root, "undone", version=str(rec.get("to"))[:7], back_to=good[:7], why=why[:200])
    ensure_requirements(root)
    return True


def _unkeep(root: Path, rec: dict) -> bool:
    """Everything as it was before take()."""
    left = str(rec.get("left"))
    added = _names("diff", "--name-only", "--diff-filter=A", "HEAD", left, root=root)      # files you'd added: git doesn't
    now = _snapshot(root, [f for f in added if (root / f).exists()])                       # know them in the new version
    if now is None:
        return False
    if _tree(now, root) != left and not _keep_branch(root, now, time.time()):       # edited since: keep that too
        return False
    return _put(root, now, rec["from"], _tree(rec["kept"], root))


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
