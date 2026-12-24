import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _private_files() -> dict:
    """Your settings and everything in state/, as they are now."""
    files = [ROOT / "chronos.json", *(ROOT / "state").rglob("*")]
    return {str(f): (f.stat().st_mtime_ns, f.stat().st_size) for f in files
            if f.is_file() and not f.name.startswith(("chronos.log", "memory.db"))}


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    """A test that fails shows what Chronos wrote in its log."""
    out = yield
    if out.excinfo:
        from chronos import log
        if log._file and not log._file.closed:
            log._file.flush()
            said = Path(log._file.name).read_text(encoding="utf-8").splitlines()[-60:]
            item.add_report_section("call", "Chronos's log", "\n".join(said))


@pytest.fixture(autouse=True, scope="session")
def your_files_are_never_touched():
    """The suite may run on a PC where Chronos is in use: a test that writes
    to the real settings or state is a failure, not a side effect. (One used
    to switch everyone's routines off.) Set CHRONOS_LIVE=1 to run it while
    Chronos itself is running and writing there."""
    import os
    before = _private_files()
    yield
    if not os.environ.get("CHRONOS_LIVE"):
        assert _private_files() == before, "a test changed your real chronos.json or state/"


@pytest.fixture(autouse=True)
def private_log(tmp_path, monkeypatch):
    """Tests log to a temp file, never into Chronos's real state/chronos.log
    (Chronos reads that log to diagnose itself)."""
    from chronos import (activity, backup, brain, calendars, checkpoint, computer, config, controls, earlier, files, forget, health, history,
                         lists, log, meaning, memory, pages, plan, review, today, tools, watch, words)
    monkeypatch.setattr(plan, "USED", {})
    # settings come from (and are saved to) a temp file, never your chronos.json
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "private" / "chronos.json")
    (tmp_path / "private").mkdir()
    # an app built in one test must not leave its screen hook for the next
    monkeypatch.setattr(computer, "ON_LOOK", None)
    monkeypatch.setattr(computer, "_last_view", None)
    monkeypatch.setattr(tools, "MANAGER", None)
    for name, value in (("_said", {}), ("_find", None), ("ON_CHANGE", None)):
        monkeypatch.setattr(words, name, value)
    # what's been read, planned and moved is this test's own
    monkeypatch.setattr(controls, "_readings", {})
    monkeypatch.setattr(controls, "_asked", {})
    monkeypatch.setattr(files, "_plans", {})
    monkeypatch.setattr(files, "LOG", files.MoveLog(tmp_path / "private" / "moves.json"))

    # nothing is fetched, and this computer's own troubles are nobody's test
    def no_calendar(url, timeout=0):
        raise calendars.CalendarError("tests don't fetch anything")
    monkeypatch.setattr(calendars, "fetch", no_calendar)
    monkeypatch.setattr(health, "read", lambda: {"disks": [], "memory": {}, "graphics": None})
    monkeypatch.setattr(health, "drives", lambda: None)
    monkeypatch.setattr(tools, "HEADS", watch.Heads(tmp_path / "private" / "watch.json"))
    monkeypatch.setattr(tools, "WATCHER", None)
    monkeypatch.setattr(tools, "PAGES", pages.Pages(tmp_path / "private" / "pages.json"))

    def no_page(url, timeout=0):
        raise pages.PageError("tests don't fetch anything")
    monkeypatch.setattr(pages, "fetch", no_page)
    monkeypatch.setattr(tools, "LISTS", lists.Lists(tmp_path / "private" / "lists.json"))
    # what's on today is only said in the tests about it, whatever time it is when these are run
    monkeypatch.setattr(today, "FILE", tmp_path / "private" / "today.json")
    for name, at in (("STATE_DIR", ""), ("FOLDER", "backups"), ("RECORD", "backups.json"), ("LEARNED", "learned.jsonl")):
        monkeypatch.setattr(backup, name, tmp_path / "private" / at)
    monkeypatch.setattr(backup, "WHO", [tmp_path / "private" / "CLAUDE.md"])
    monkeypatch.setattr(today, "FROM", 24)

    def no_claude(*a, **k):
        raise AssertionError("a test tried to start a real Claude session")
    monkeypatch.setattr(brain, "ClaudeSDKClient", no_claude)
    monkeypatch.setattr(log, "_file", open(tmp_path / "test.log", "a", encoding="utf-8"))
    monkeypatch.setattr(log, "QUIET", True)
    monkeypatch.setattr(log, "STATE_DIR", tmp_path / "private")        # what rewrite() changes
    # ...and record conversations in a temp folder, never the real history
    monkeypatch.setattr(history, "HIST_DIR", tmp_path / "conversations")
    # ...and the action log, the memory index and checkpoint state likewise
    monkeypatch.setattr(activity, "ACT_DIR", tmp_path / "activity")
    monkeypatch.setattr(memory, "DB_PATH", tmp_path / "memory.db")
    monkeypatch.setattr(memory, "_DEFAULT", {})
    monkeypatch.setattr(checkpoint, "STATE_FILE", tmp_path / "checkpoint.json")
    # ...and what's been learned or forgotten; and Claude Code's own records are never looked at
    monkeypatch.setattr(review, "LOG", review.Learned(tmp_path / "private" / "learned.jsonl"))
    monkeypatch.setattr(forget, "FOLDER", tmp_path / "private" / "forgotten")
    monkeypatch.setattr(forget, "_finds", {})
    monkeypatch.setattr(earlier, "FOLDER", tmp_path / "private" / "earlier")
    monkeypatch.setattr(forget, "_claude_home", lambda: tmp_path / "claude")

    # the search model is 80 MB: ordinary tests search by words, or use a pretend one
    def no_download(self, timeout=0):
        raise meaning.MeaningError("tests don't download anything")
    monkeypatch.setattr(meaning.Meaning, "fetch", no_download)
    monkeypatch.setattr(meaning, "FOLDER", tmp_path / "models")
    yield
    # an app that was made but never run leaves its voices waiting for work, 200 times a second each
    for t in threading.enumerate():
        target = getattr(t, "_target", None)            # (it loses this as it ends)
        if t.name in ("mouth-play", "phone-voice") and target:
            target.__self__._stop.set()
    log._file.close()
