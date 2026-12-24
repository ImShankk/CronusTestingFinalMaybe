"""The self-updater, against real throwaway git repositories."""
import os
import subprocess
import time

import pytest

from chronos import update

pytestmark = pytest.mark.skipif(update._git("--version")[0] != 0, reason="git not installed")


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


@pytest.fixture
def repos(tmp_path):
    origin, dev, pc = tmp_path / "origin.git", tmp_path / "dev", tmp_path / "pc"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(dev)], check=True, capture_output=True)
    for r in (dev,):
        git(r, "config", "user.email", "t@t"); git(r, "config", "user.name", "t")
    (dev / "a.txt").write_text("one\n")
    git(dev, "add", "."); git(dev, "commit", "-qm", "one"); git(dev, "push", "-q", "origin", "HEAD:main")
    subprocess.run(["git", "clone", "-q", str(origin), str(pc)], check=True, capture_output=True)
    git(pc, "config", "user.email", "t@t"); git(pc, "config", "user.name", "t")
    return dev, pc


def push_change(dev, name="a.txt", text="two\n"):
    (dev / name).parent.mkdir(parents=True, exist_ok=True)
    (dev / name).write_text(text)
    git(dev, "add", "."); git(dev, "commit", "-qm", "change"); git(dev, "push", "-q", "origin", "HEAD:main")


def test_up_to_date(repos):
    _, pc = repos
    assert update.check_and_pull(pc) == {"updated": False, "why": "up to date"}


def test_a_new_version_is_taken(repos):
    dev, pc = repos
    push_change(dev, "chronos/desktop.py", "x\n")
    r = update.check_and_pull(pc)
    assert r["updated"] and r["files"] == ["chronos/desktop.py"]
    assert (pc / "chronos/desktop.py").read_text() == "x\n"
    assert update.apply(r)["shell"] is True


# ---- with changes of your own in the folder ---------------------------------------------
def files(pc):
    return {p.relative_to(pc).as_posix(): p.read_text() for p in sorted(pc.rglob("*"))
            if p.is_file() and not {".git", "state"} & set(p.relative_to(pc).parts)}


def out(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


def later():
    return time.time() + 2 * 3600


LINES = "".join(f"line {i}\n" for i in range(1, 31))


@pytest.fixture
def longer(repos):
    """a.txt has room for two people to change different lines of it."""
    dev, pc = repos
    push_change(dev, "a.txt", LINES)
    assert update.check_and_pull(pc)["updated"]
    update.keep(root=pc)
    return dev, pc


def test_edits_elsewhere_dont_hold_an_update_up(repos):
    dev, pc = repos
    push_change(dev, "b.txt", "new\n")
    (pc / "a.txt").write_text("mine\n")
    (pc / "notes.txt").write_text("not git's business\n")
    r = update.check_and_pull(pc)
    assert not r["updated"] and "left them alone for an hour" in r["why"] and not update.record(pc)["held"]
    r = update.check_and_pull(pc, now=later())
    assert r["updated"] and "kept" not in r
    assert files(pc) == {"a.txt": "mine\n", "b.txt": "new\n", "notes.txt": "not git's business\n"}
    assert update.undo("test", pc) and files(pc) == {"a.txt": "mine\n", "notes.txt": "not git's business\n"}


def test_edits_to_other_lines_go_together(longer):
    dev, pc = longer
    good = out(pc, "rev-parse", "HEAD")
    push_change(dev, "a.txt", LINES.replace("line 2\n", "theirs\n"))
    (pc / "a.txt").write_text(LINES.replace("line 25\n", "mine\n"))
    r = update.check_and_pull(pc, now=later())
    assert r["updated"] and r["together"] and r["kept"].startswith("kept/20")
    both = LINES.replace("line 2\n", "theirs\n").replace("line 25\n", "mine\n")
    assert files(pc)["a.txt"] == both and out(pc, "rev-parse", "HEAD") == out(dev, "rev-parse", "HEAD")
    assert "mine" in out(pc, "show", r["kept"] + ":a.txt") and "still in" in update.your_changes(r)
    assert out(pc, "diff", "--name-only") == "a.txt" and not out(pc, "diff", "--cached", "--name-only")   # an edit, as before
    # it doesn't work after all: yours is back as it was, and that mix isn't tried again
    assert update.undo("test", pc)
    assert files(pc)["a.txt"] == LINES.replace("line 25\n", "mine\n") and out(pc, "rev-parse", "HEAD") == good
    assert "didn't work here" in update.check_and_pull(pc, now=later())["why"]
    (pc / "a.txt").write_text(LINES.replace("line 26\n", "mine\n"))             # (something else might)
    assert update.check_and_pull(pc, now=later())["updated"]


def test_an_edit_in_the_way_is_never_touched(repos):
    dev, pc = repos
    push_change(dev)
    (pc / "a.txt").write_text("mine\n")
    assert "for an hour" in update.check_and_pull(pc)["why"]
    before = out(pc, "status", "--porcelain")
    r = update.check_and_pull(pc, now=later())
    assert not r["updated"] and "in the way" in r["why"]
    held = update.record(pc)["held"]
    assert held["files"] == ["a.txt"] and not held["fits"] and held["behind"] == 1 and held["commits"] == 0
    assert files(pc) == {"a.txt": "mine\n"} and out(pc, "status", "--porcelain") == before
    assert not out(pc, "branch", "--list", "kept/*")
    assert update.in_the_way(update.record(pc)) == "1 file here has changes of your own"
    since = held["since"]
    update.check_and_pull(pc, now=later() + 3600)
    assert update.record(pc)["held"]["since"] == since                   # (held up since the first time)
    (pc / "a.txt").write_text("one\n")                                   # you put it back yourself
    assert update.check_and_pull(pc)["updated"] and not update.record(pc)["held"]


def test_update_anyway_keeps_yours_on_a_branch(repos):
    dev, pc = repos
    push_change(dev)
    (pc / "a.txt").write_text("mine\n")
    r = update.take(pc)                                                  # also within the hour: you said so
    assert r["updated"] and not r["together"] and files(pc) == {"a.txt": "two\n"}
    assert out(pc, "show", r["kept"] + ":a.txt") == "mine" and r["kept"] in update.your_changes(r)
    assert not out(pc, "status", "--porcelain", "--untracked-files=no")
    assert update.undo("test", pc) and files(pc) == {"a.txt": "mine\n"}


def test_your_commits_are_never_rewritten(repos):
    dev, pc = repos
    push_change(dev)
    (pc / "b.txt").write_text("local\n")
    git(pc, "add", "."); git(pc, "commit", "-qm", "local")
    mine = out(pc, "rev-parse", "HEAD")
    r = update.check_and_pull(pc, now=later())
    assert not r["updated"] and update.in_the_way(update.record(pc)) == "this folder has 1 commit of your own"
    assert out(pc, "rev-parse", "HEAD") == mine
    r = update.take(pc)
    assert r["updated"] and r["together"] and files(pc) == {"a.txt": "two\n", "b.txt": "local\n"}
    assert out(pc, "merge-base", r["kept"], mine) == mine                # the commit itself is on the branch
    assert update.undo("test", pc)
    assert out(pc, "rev-parse", "HEAD") == mine and files(pc) == {"a.txt": "one\n", "b.txt": "local\n"}


def test_your_own_commit_with_nothing_new_is_up_to_date(repos):
    _, pc = repos
    (pc / "a.txt").write_text("mine\n")
    git(pc, "commit", "-qam", "local")
    r = update.check_and_pull(pc)
    assert not r["updated"] and r["why"].startswith("up to date") and not update.record(pc)["held"]


def test_what_you_sent_in_yourself_isnt_in_the_way(repos):
    """The same edit made on both sides: nothing to choose between."""
    dev, pc = repos
    push_change(dev, "a.txt", "two\n")
    (pc / "a.txt").write_text("two\n")
    r = update.check_and_pull(pc, now=later())
    assert r["updated"] and not update.your_changes(r)
    assert files(pc) == {"a.txt": "two\n"} and not out(pc, "status", "--porcelain", "--untracked-files=no")


def the_same_moment(pc, text):
    """a.txt changed in the very second git last wrote it, to something just as long."""
    git(pc, "config", "core.trustctime", "false")
    a, index = pc / "a.txt", pc / ".git" / "index"
    git(pc, "update-index", "--refresh")
    was = a.stat().st_mtime_ns
    a.write_text(text)
    os.utime(a, ns=(was, was)), os.utime(index, ns=(was, was))


@pytest.mark.parametrize("mine", ["two\n", "ten\n"])
def test_an_edit_in_the_same_second_is_seen(repos, mine):
    """Git tells by the index file's own time that it has to look closer, so
    the copy the snapshot is made with needs that time too."""
    dev, pc = repos
    push_change(dev, "a.txt", "two\n")
    the_same_moment(pc, mine)
    r = update.take(pc)
    assert r["updated"] and files(pc) == {"a.txt": "two\n"} and out(pc, "show", r["kept"] + ":a.txt") == mine.strip()


def test_what_you_save_while_its_updating_is_safe(repos, monkeypatch):
    dev, pc = repos
    push_change(dev, "a.txt", "two\n")
    (pc / "a.txt").write_text("mine\n")
    keep = update._keep_branch

    def and_you_save(*a):
        (pc / "a.txt").write_text("mine, but better\n")
        return keep(*a)
    monkeypatch.setattr(update, "_keep_branch", and_you_save)
    r = update.take(pc)
    assert not r["updated"] and files(pc) == {"a.txt": "mine, but better\n"}
    monkeypatch.undo()
    r = update.take(pc)                                                      # the next time it all goes along
    assert r["updated"] and out(pc, "show", r["kept"] + ":a.txt") == "mine, but better"


@pytest.mark.parametrize("edited", [False, True])
def test_other_line_endings_arent_in_the_way(repos, edited):
    """The same words, saved the way another editor ends its lines."""
    dev, pc = repos
    push_change(dev, "b.txt", "".join(f"{n}\n" for n in range(9)))
    git(pc, "config", "core.autocrlf", "true")
    assert update.check_and_pull(pc)["updated"] and update.keep(root=pc)
    git(pc, "rm", "-q", "--cached", "a.txt"), (pc / "a.txt").unlink(), git(pc, "reset", "-q", "--hard")
    assert (pc / "a.txt").read_bytes() == b"one\r\n"
    (pc / "a.txt").write_bytes(b"one\n")
    if edited:                                                      # and an edit of yours somewhere else
        (pc / "b.txt").write_bytes((pc / "b.txt").read_bytes() + b"mine\r\n")
    push_change(dev, "a.txt", "two\n")
    r = update.check_and_pull(pc, now=later())
    assert r["updated"] and (pc / "a.txt").read_bytes() == b"two\r\n"
    assert out(pc, "diff", "--name-only") == ("b.txt" if edited else "")
    assert ((pc / "b.txt").read_bytes().endswith(b"8\r\nmine\r\n")) is edited


def test_a_file_git_doesnt_know_where_a_new_one_goes(repos):
    dev, pc = repos
    push_change(dev, "tool.py", "theirs\n")
    (pc / "tool.py").write_text("mine\n")
    r = update.check_and_pull(pc, now=later())
    assert not r["updated"] and update.record(pc)["held"]["files"] == ["tool.py"] and files(pc)["tool.py"] == "mine\n"
    r = update.take(pc)
    assert r["updated"] and files(pc)["tool.py"] == "theirs\n" and out(pc, "show", r["kept"] + ":tool.py") == "mine"
    assert update.undo("test", pc) and files(pc) == {"a.txt": "one\n", "tool.py": "mine\n"}


def test_what_you_changed_since_is_kept_too(repos):
    dev, pc = repos
    push_change(dev)
    (pc / "a.txt").write_text("mine\n")
    update.take(pc)
    (pc / "a.txt").write_text("later\n")
    assert update.undo("test", pc) and files(pc) == {"a.txt": "mine\n"}
    kept = out(pc, "branch", "--list", "kept/*", "--format=%(refname:short)").split()
    assert sorted(out(pc, "show", b + ":a.txt") for b in kept) == ["later", "mine"]


def test_in_the_middle_of_a_merge_it_waits(repos):
    dev, pc = repos
    push_change(dev)
    (pc / "a.txt").write_text("mine\n")
    git(pc, "commit", "-qam", "local")
    git(pc, "fetch", "-q")
    subprocess.run(["git", "-C", str(pc), "merge", "origin/main"], capture_output=True)
    during = files(pc)
    for go in (update.check_and_pull, update.take):
        assert "middle of a merge" in go(pc, now=later())["why"]
    assert files(pc) == during and "<<<<" in during["a.txt"]


def test_a_file_that_cant_be_changed_leaves_everything_as_it_was(longer, monkeypatch):
    dev, pc = longer
    push_change(dev, "a.txt", LINES.replace("line 2\n", "theirs\n"))
    (pc / "a.txt").write_text(LINES.replace("line 25\n", "mine\n"))
    before, head, status = files(pc), out(pc, "rev-parse", "HEAD"), out(pc, "status", "--porcelain")
    real, record = update._git, update.record(pc)
    monkeypatch.setattr(update, "_git", lambda *a, **k: (1, "unable to unlink old 'a.txt'")
                        if a[:3] == ("read-tree", "-m", "-u") else real(*a, **k))
    r = update.check_and_pull(pc, now=later())
    assert not r["updated"] and "as it was" in r["why"]
    assert (files(pc), out(pc, "rev-parse", "HEAD"), out(pc, "status", "--porcelain")) == (before, head, status)
    assert {k: update.record(pc)[k] for k in ("status", "to", "from")} == {k: record[k] for k in ("status", "to", "from")}


def test_an_older_git_leaves_it_to_you(longer, monkeypatch):
    dev, pc = longer
    push_change(dev, "a.txt", LINES.replace("line 2\n", "theirs\n"))
    (pc / "a.txt").write_text(LINES.replace("line 25\n", "mine\n"))
    real = update._git
    monkeypatch.setattr(update, "_git", lambda *a, **k: (129, "usage: git merge-tree") if a[0] == "merge-tree" else real(*a, **k))
    assert not update.check_and_pull(pc, now=later())["updated"] and update.record(pc)["held"]
    r = update.take(pc)
    assert r["updated"] and not r["together"] and "theirs" in files(pc)["a.txt"] and "mine" in out(pc, "show", r["kept"] + ":a.txt")


def test_offline_it_still_knows_what_was_in_the_way(repos):
    dev, pc = repos
    push_change(dev)
    (pc / "a.txt").write_text("mine\n")
    update.check_and_pull(pc, now=later())
    git(pc, "remote", "set-url", "origin", str(pc.parent / "gone.git"))
    assert "couldn't reach" in update.check_and_pull(pc)["why"] and update.record(pc)["held"]["files"] == ["a.txt"]


# ---- asking for it, and being told ------------------------------------------------------
def test_asked_for_once(monkeypatch, tmp_path):
    monkeypatch.setattr(update, "STATE_DIR", tmp_path / "state")
    monkeypatch.delenv("CHRONOS_DESKTOP", raising=False)
    assert not update.ask() and not update.asked()                       # nobody there to do it
    monkeypatch.setenv("CHRONOS_DESKTOP", "1")
    assert update.ask() and update.asked() and not update.asked()
    (tmp_path / "state" / "update.ask").write_text(str(time.time() - 3600))
    assert not update.asked() and not (tmp_path / "state" / "update.ask").exists()     # left over from another day


def test_an_update_held_up_for_long_is_mentioned(monkeypatch):
    now, rec = 1_798_000_000.0, {}
    monkeypatch.setattr(update, "record", lambda root=None: rec)
    assert update.waiting(now) == []
    rec["held"] = {"to": "x", "files": ["face/app.html", "face/index.html"], "commits": 0, "since": now - 3600}
    assert update.waiting(now) == []                                     # you may be at it
    rec["held"]["since"] = now - 4 * 3600
    t, = update.waiting(now)
    assert t.topic == "updates" and "2 files here have changes of your own" in t.text and "update anyway" in t.text
    assert update.waiting(now + 3600)[0].key == t.key and update.waiting(now + 8 * 86400)[0].key != t.key


def test_not_a_checkout(tmp_path):
    assert update.check_and_pull(tmp_path)["why"] == "not a git checkout"


def test_requirements_install_only_when_they_change(tmp_path, monkeypatch):
    runs = []
    monkeypatch.setattr(update, "install_requirements", lambda root: runs.append(root) or True)
    (tmp_path / "requirements.txt").write_text("numpy\n")
    stamp = tmp_path / "stamp"
    assert update.ensure_requirements(tmp_path, stamp) is True
    assert update.ensure_requirements(tmp_path, stamp) is None          # unchanged: nothing to do
    (tmp_path / "requirements.txt").write_text("numpy\ntruststore\n")
    assert update.ensure_requirements(tmp_path, stamp) is True and len(runs) == 2
