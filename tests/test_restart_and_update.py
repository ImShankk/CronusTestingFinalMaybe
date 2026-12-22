"""The desktop app looking after its engine: restarts that can't be mistaken
for goodbye, taking over from another copy, and new versions that have to
earn their place."""
import json
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from chronos import desktop, selftest, update

from test_update import git, push_change, repos  # noqa: F401  (a fixture)


# ---- the engine ------------------------------------------------------------------------
class FakeProc:
    made = []

    def __init__(self, *a, env=None, **k):
        self.pid, self.env = len(self.made) + 1, env or {}
        self._gone, self.code = threading.Event(), None
        self.made.append(self)

    def exit(self, code):
        self.code = code
        self._gone.set()

    def wait(self, timeout=None):
        if not self._gone.wait(timeout):
            raise subprocess.TimeoutExpired("chronos", timeout)
        return self.code

    def poll(self):
        return self.code

    def terminate(self):
        self.exit(1)


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setattr(FakeProc, "made", [])
    monkeypatch.setattr(desktop.subprocess, "Popen", FakeProc)
    events = []
    e = desktop.Engine(1, "token", lambda kind, detail: events.append(kind))
    e.events = events
    monkeypatch.setattr(e, "state", lambda: (time.sleep(0.01), None)[1])
    monkeypatch.setattr(e, "_wait_ready", lambda proc: None)
    e.posts = []

    def post(path, body=None, timeout=3):
        e.posts.append((path, body))
        proc = e.proc
        threading.Timer(0.002, lambda: proc.exit(0)).start()
        return True
    monkeypatch.setattr(e, "post", post)
    return e


def test_a_restart_is_never_mistaken_for_goodbye(engine):
    """Both the restart and the watching thread wait for the same exit; whichever
    wakes first, the app must stay open. (It used to close about 1 time in 6.)"""
    engine.start()
    for _ in range(60):
        engine.restart()
    time.sleep(0.1)
    assert "exited" not in engine.events and len(FakeProc.made) == 61
    # a real goodbye still closes the app
    engine.proc.exit(0)
    time.sleep(0.1)
    assert engine.events == ["exited"]


def test_restarts_nobody_asked_for_are_silent(engine):
    engine.start()
    assert "CHRONOS_QUIET_START" not in engine.proc.env
    engine.restart(quiet=True)
    assert engine.posts[-1] == ("/quit", {"quiet": True}) and engine.proc.env["CHRONOS_QUIET_START"] == "1"
    engine.restart()                                        # you pressed Restart engine: it says hello
    assert engine.posts[-1] == ("/quit", {"quiet": False}) and "CHRONOS_QUIET_START" not in engine.proc.env


def test_the_key_stays_out_of_what_is_sent(engine):
    assert engine.page("app") == "http://127.0.0.1:1/app#k=token"


def test_it_takes_over_from_another_copy(engine, monkeypatch):
    from chronos import window
    other = {"up": True}
    monkeypatch.setattr(engine, "state", lambda: {} if other["up"] else None)
    asked = []
    monkeypatch.setattr(window, "ask_running", lambda path, body=None: (asked.append((path, body)), other.update(up=False)))
    engine.start()
    assert asked == [("/quit", {"quiet": True})] and len(FakeProc.made) == 1


# ---- waiting for a quiet moment ---------------------------------------------------------
def test_an_update_waits_until_the_conversation_is_over():
    shell = desktop.Shell()
    state = {"state": "idle", "pending": None, "activity": "", "quiet_s": 200}
    shell.engine.state = lambda: state
    assert shell._engine_idle()
    for busy in ({"quiet_s": 20}, {"state": "thinking"}, {"pending": {"id": 1}}, {"activity": "running the routine"}):
        shell.engine.state = lambda: {**state, **busy}
        assert not shell._engine_idle(), busy
    shell.engine.state = lambda: None
    assert not shell._engine_idle()


def test_the_bus_knows_how_long_it_has_been_quiet():
    from chronos.bus import Bus
    b = Bus()
    b._busy_at -= 500
    assert b.snapshot()["quiet_s"] >= 499
    b.set_state("idle")
    assert b.snapshot()["quiet_s"] >= 499                   # still quiet
    b.caption("you", "hello")
    assert b.snapshot()["quiet_s"] < 5
    b._busy_at -= 500
    b.set_state("thinking")
    b.set_state("idle")
    assert b.snapshot()["quiet_s"] < 5


# ---- new versions ------------------------------------------------------------------------
@pytest.fixture
def passes(monkeypatch):
    monkeypatch.setattr(update, "self_test", lambda root, timeout=120: (True, ""))


def _head(repo):
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()


@pytest.mark.parametrize("result,taken,why", [
    ("passed", True, "updated"), ("n/a", True, "updated"),
    ("failed", False, "failed its tests"), ("waiting", False, "still being tested"), ("none", False, "no test result yet"),
])
def test_only_versions_whose_tests_passed_are_taken(repos, monkeypatch, result, taken, why):
    dev, pc = repos
    push_change(dev)
    monkeypatch.setattr(update, "test_result", lambda url, version: result)
    r = update.check_and_pull(pc)
    assert r["updated"] is taken and why in r["why"]
    assert (pc / "a.txt").read_text() == ("two\n" if taken else "one\n")


def test_with_no_result_to_be_had_it_waits_then_relies_on_the_self_test(repos, monkeypatch):
    dev, pc = repos
    push_change(dev)
    monkeypatch.setattr(update, "test_result", lambda url, version: "none")
    t = time.time()
    assert not update.check_and_pull(pc, now=t)["updated"]
    assert not update.check_and_pull(pc, now=t + 3600)["updated"]
    assert update.check_and_pull(pc, now=t + 2 * 3600 + 1)["updated"]


def test_reading_githubs_answer(monkeypatch):
    seen = []

    def answer(runs):
        class R:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def read(self): return json.dumps({"check_runs": runs}).encode()
        monkeypatch.setattr(update.urllib.request, "urlopen", lambda req, **k: (seen.append(req.full_url), R())[1])
        return update.test_result("https://github.com/Someone/Chronos.git", "abc123")
    done = {"status": "completed", "conclusion": "success"}
    assert answer([done, done]) == "passed"
    assert seen[-1].startswith("https://api.github.com/repos/Someone/Chronos/commits/abc123/check-runs")
    assert answer([done, {"status": "in_progress", "conclusion": None}]) == "waiting"
    assert answer([{"status": "in_progress", "conclusion": None}, {"status": "completed", "conclusion": "failure"}]) == "failed"
    assert answer([{"status": "completed", "conclusion": "cancelled"}]) == "failed"
    assert answer([]) == "none"
    monkeypatch.setattr(update.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    assert update.test_result("git@github.com:a/b.git", "x") == "none"
    assert update.test_result("/srv/repo.git", "x") == "n/a"


def test_a_version_that_fails_the_self_test_is_undone_and_not_tried_again(repos, monkeypatch):
    dev, pc = repos
    good = _head(pc)
    push_change(dev)
    monkeypatch.setattr(update, "self_test", lambda root, timeout=120: (False, "app doesn't load"))
    r = update.apply(update.check_and_pull(pc), pc)
    assert not r["updated"] and r["undone"] and _head(pc) == good and (pc / "a.txt").read_text() == "one\n"
    assert "didn't work here" in update.check_and_pull(pc)["why"]
    push_change(dev, text="three\n")                       # a fix: that one is tried
    monkeypatch.setattr(update, "self_test", lambda root, timeout=120: (True, ""))
    assert update.apply(update.check_and_pull(pc), pc)["updated"] and (pc / "a.txt").read_text() == "three\n"


def test_going_back_never_loses_your_edits(repos, passes):
    dev, pc = repos
    push_change(dev)
    update.apply(update.check_and_pull(pc), pc)
    (pc / "a.txt").write_text("mine\n")                    # edited since the update
    assert not update.undo("test", pc) and (pc / "a.txt").read_text() == "mine\n"


def test_packages_that_wont_install_undo_it_but_it_may_be_tried_again(repos, monkeypatch, passes):
    dev, pc = repos
    push_change(dev, "requirements.txt", "nothing\n")
    monkeypatch.setattr(update, "ensure_requirements", lambda root=None, stamp=None: False)
    r = update.apply(update.check_and_pull(pc), pc)
    assert not r["updated"] and not (pc / "requirements.txt").exists()
    monkeypatch.setattr(update, "ensure_requirements", lambda root=None, stamp=None: True)
    assert update.apply(update.check_and_pull(pc), pc)["updated"]


def test_keeping_a_version_takes_an_app_that_runs_it(repos, passes):
    dev, pc = repos
    good = _head(pc)
    push_change(dev, "chronos/desktop.py", "x\n")
    assert update.apply(update.check_and_pull(pc), pc)["shell"]
    assert not update.keep(good, pc)                       # the old app can't vouch for the new app
    # another version arrives before that: the one to go back to is still the proven one
    push_change(dev, "a.txt", "three\n")
    update.apply(update.check_and_pull(pc), pc)
    assert update.record(pc)["from"] == good and update.record(pc)["shell"]
    assert update.keep(_head(pc), pc) and update.record(pc)["status"] == "good"
    assert not update.undo("too late", pc)


def test_an_app_that_never_stays_up_is_undone_at_launch(repos, passes):
    dev, pc = repos
    good = _head(pc)
    push_change(dev, "chronos/desktop.py", "x\n")
    update.apply(update.check_and_pull(pc), pc)
    assert not update.starting(pc) and not update.starting(pc)
    update.closed_normally(pc)                             # you quit: that doesn't count against it
    for _ in range(update.MAX_STARTS):
        assert not update.starting(pc)
    assert update.starting(pc) and _head(pc) == good
    assert not update.starting(pc)                         # the old version just starts


# ---- on probation ---------------------------------------------------------------------------
@pytest.fixture
def shell(monkeypatch):
    s = desktop.Shell()
    s.said, s.restarts, s.undone = [], [], []
    s.notify = s.said.append
    s.engine.restart = lambda quiet=False: s.restarts.append(quiet)
    s.rec = {"status": "trying", "to": "new"}
    s.version = "new"
    monkeypatch.setattr(update, "record", lambda root=None: s.rec)
    monkeypatch.setattr(update, "undo", lambda why, **k: s.undone.append(why) or True)
    monkeypatch.setattr(update, "keep", lambda v=None: s.rec.update(status="good", by=v) or True)
    monkeypatch.setattr(update, "PROBATION_S", 0.2)
    monkeypatch.setattr(desktop, "COME_UP_S", 0.4)
    monkeypatch.setattr(s, "_sleep", lambda seconds: time.sleep(0.02))
    yield s
    s.quitting = True


def _until(cond):
    end = time.time() + 5
    while not cond():
        assert time.time() < end
        time.sleep(0.02)


def test_a_new_version_that_stays_up_is_kept(shell):
    shell.engine.state = lambda: {"info": {"up": True}}
    shell.watch_new_version()
    _until(lambda: shell.rec["status"] == "good")
    assert shell.rec["by"] == "new" and not shell.undone


def test_a_new_version_that_never_comes_up_is_undone_silently(shell):
    shell.engine.state = lambda: {"info": {}}
    shell.watch_new_version()
    _until(lambda: shell.restarts)
    assert shell.undone == ["the engine never came up"] and shell.restarts == [True]
    assert "went back" in shell.said[-1]


def test_a_new_version_that_keeps_crashing_is_undone(shell):
    shell.engine.state = lambda: None
    desktop.COME_UP_S = 60
    shell.watch_new_version()
    shell._engine_event("restarting", "exit code 1")
    assert not shell.undone                                # once can happen to anyone
    shell._engine_event("restarting", "exit code 1")
    _until(lambda: shell.restarts)
    assert shell.undone == ["the engine kept stopping"]
    shell._engine_event("restarting", "exit code 1")       # an ordinary crash later isn't the update's fault
    time.sleep(0.05)
    assert len(shell.undone) == 1


# ---- the self-test --------------------------------------------------------------------------
def test_this_version_passes_its_own_self_test():
    assert selftest.problems() == []


def test_the_self_test_catches_a_broken_rule(monkeypatch):
    from chronos import risk
    monkeypatch.setattr(risk, "classify", lambda *a, **k: risk.Risk("low", ""))
    assert any("safety rule broken" in p for p in selftest.problems())


def test_the_self_test_really_runs_in_another_process(tmp_path):
    (tmp_path / "chronos").mkdir()
    (tmp_path / "chronos" / "__init__.py").write_text("")
    (tmp_path / "chronos" / "__main__.py").write_text("import nothing_like_this")
    ok, why = update.self_test(tmp_path, timeout=60)
    assert not ok and "nothing_like_this" in why


# ---- one bad moment never ends the reminders -------------------------------------------------
def test_the_reminder_loop_survives_an_error(monkeypatch):
    import asyncio
    from chronos import app as app_mod
    a = app_mod.Chronos.__new__(app_mod.Chronos)
    calls = []

    async def tick(first):
        calls.append(first)
        if len(calls) == 1:
            raise RuntimeError("something odd")
        if len(calls) == 3:
            a.stopping.set()

    async def no_wait(s):
        return None

    async def go():
        a.stopping = asyncio.Event()
        a.store = a.routines = a.devices = a.heads = SimpleNamespace(back_up=lambda: None)
        a.tasks = SimpleNamespace(store=a.store)
        a._reminder_tick = tick
        monkeypatch.setattr(app_mod.asyncio, "sleep", no_wait)
        await a.reminder_loop()
    asyncio.run(go())
    assert calls == [True, True, False]          # "while you were away" still counts from the first that worked
