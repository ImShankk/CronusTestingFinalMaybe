"""The self-updater, against real throwaway git repositories."""
import subprocess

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


def test_local_edits_are_never_touched(repos):
    dev, pc = repos
    push_change(dev)
    (pc / "a.txt").write_text("mine\n")
    r = update.check_and_pull(pc)
    assert not r["updated"] and "edits of its own" in r["why"]
    assert (pc / "a.txt").read_text() == "mine\n"


def test_local_commits_are_never_rewritten(repos):
    dev, pc = repos
    push_change(dev)
    (pc / "b.txt").write_text("local\n")
    git(pc, "add", "."); git(pc, "commit", "-qm", "local")
    r = update.check_and_pull(pc)
    assert not r["updated"] and "own commits" in r["why"]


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
