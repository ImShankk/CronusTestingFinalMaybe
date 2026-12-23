"""Memory checkpoints: which turns are due, what the background turn is told,
and that it stays silent, keeps out of the conversation history, and only
marks turns done when it actually finished."""
import asyncio
import socket
import time

from chronos import activity, checkpoint, history
from chronos.config import load


def test_pending_turns_since_the_last_checkpoint(tmp_path):
    d = tmp_path / "conv"
    history.record("first", "One.", directory=d)
    time.sleep(0.01)
    mark = time.time()
    time.sleep(0.01)
    history.record("second", "Two.", directory=d)
    history.record("", "", directory=d)                        # said nothing: not a turn
    turns = checkpoint.pending(mark, d)
    assert [t["you"] for t in turns] == ["second"]
    assert len(checkpoint.pending(0, d)) == 2


def test_when_a_checkpoint_is_due():
    now = time.time()
    few = [{"t": now - 60, "you": "a"}, {"t": now - 30, "you": "b"}]
    assert not checkpoint.due(few, now)
    assert checkpoint.due(few + [{"t": now, "you": "c"}], now)
    stale = [{"t": now - 7 * 3600, "you": "one important thing"}]
    assert checkpoint.due(stale, now)                           # lone but old: don't sit on it
    assert not checkpoint.due([], now)


def test_the_prompt_carries_the_transcript_and_the_rules():
    now = time.time()
    turns = [{"t": now - 100, "you": "we're going with Pocket for the voice", "chronos": "Noted."},
             {"t": now, "you": "and cancel the dentist", "chronos": "Cancelled.", "interrupted": True}]
    prompt, n = checkpoint.build_prompt(turns)
    assert n == 2
    assert "going with Pocket" in prompt and "cancel the dentist" in prompt and "(cut off)" in prompt
    for rule in ("(unconfirmed)", "Never invent", "memory_search", "nothing to record", "Nobody is listening"):
        assert rule in prompt


def test_permission_outcomes_are_placed_in_their_turns():
    now = time.time()
    turns = [{"t": now - 50, "you": "make the file", "chronos": "Declined, so no."},
             {"t": now - 10, "you": "make it now", "chronos": "Done."}]
    events = [
        {"t": now - 55, "kind": "permission", "tier": "medium", "what": "create x.txt", "decision": "denied", "by": "click"},
        {"t": now - 56, "kind": "permission", "tier": "low", "what": "edit a note", "decision": "allowed", "by": "rule"},
        {"t": now - 30, "kind": "permission_mode", "mode": "auto", "by": "voice"},
        {"t": now - 12, "kind": "permission", "tier": "medium", "what": "create x.txt", "decision": "allowed", "by": "mode"},
        {"t": now - 5, "kind": "permission", "tier": "high", "what": "delete y.txt", "decision": "approved", "by": "voice"},
        {"t": now - 4, "kind": "tool", "tool": "Read"},
    ]
    prompt, _ = checkpoint.build_prompt(turns, events)
    first, second = prompt.split("make the file")[1], prompt.split("make it now")[0]
    assert "create x.txt: declined with a click" in first.split("make it now")[0]
    assert "edit a note" not in prompt                                   # low risk is noise
    assert "mode switched: ordinary changes now go ahead" in second.split("Declined, so no.")[1]
    assert "went ahead without asking" in prompt.split("make it now")[1]
    assert "[after the last turn]\n(permission, high risk: delete y.txt: approved by voice)" in prompt


def test_a_long_talk_is_written_down_in_parts_and_none_of_it_is_skipped():
    now = time.time()
    turns = [{"t": now - 1000 + i, "you": f"turn {i} " + "x" * 800, "chronos": "ok"} for i in range(40)]
    events = [{"t": now - 961.5, "kind": "permission", "tier": "high", "what": "delete z.txt", "decision": "approved", "by": "voice"}]
    seen, parts = [], 0
    while turns:
        prompt, n = checkpoint.build_prompt(turns, events)
        assert 0 < n <= len(turns) and len(prompt) < checkpoint.MAX_CHARS + 4000
        assert ("part of a longer conversation" in prompt) is (n < len(turns))
        assert ("delete z.txt" in prompt) is (n == len(turns))       # it goes with the turn it happened in
        seen += [i for i in range(40) if f"turn {i} " in prompt]
        turns, parts = turns[n:], parts + 1
    assert seen == list(range(40)) and parts == 3


def test_done_marker_roundtrip(tmp_path):
    f = tmp_path / "ck.json"
    assert checkpoint.last_done(f) == 0.0
    checkpoint.mark_done(123.5, f, turns=4)
    assert checkpoint.last_done(f) == 123.5
    f.write_text("not json", encoding="utf-8")
    assert checkpoint.last_done(f) == 0.0


class ScriptedBrain:
    """Plays one checkpoint turn; can be told to fail or to hang."""

    def __init__(self, mode="ok"):
        self.mode, self.asked, self.resets = mode, [], 0

    async def ask(self, text):
        self.asked.append(text)
        yield "tool", "mcp__chronos__memory_search"
        if self.mode == "hang":
            await asyncio.sleep(60)
        if self.mode == "error":
            yield "error", "usage limit reached"
        yield "say", "Recorded the voice decision in the daily note."
        yield "done", None

    async def reset(self):
        self.resets += 1

    async def interrupt(self):
        pass


def _app(tmp_path, monkeypatch, brain):
    from chronos import app as app_mod
    from test_flow import FakeEngine
    monkeypatch.setattr(app_mod, "STATE_DIR", tmp_path)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    cfg = load()
    cfg.update(face_port=port, vault_dir=str(tmp_path / "vault"))
    a = app_mod.Chronos(cfg, text_only=True, mute=True, open_browser=False)
    a.mouth.engine = FakeEngine()
    a.brain = brain
    a.brain_ok = True
    return a


def test_a_background_checkpoint_is_silent_and_marks_its_turns(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch, ScriptedBrain())
    history.record("we're going with Pocket", "Noted.")

    async def go():
        a.loop = asyncio.get_running_loop()
        prompt, n = checkpoint.build_prompt(checkpoint.pending(0))
        assert await a.run_background(prompt, 999.0, n)
        assert not a.background

    try:
        asyncio.run(go())
    finally:
        a.mouth.shutdown()
    assert checkpoint.last_done() == 999.0
    assert not [c for c in a.bus.snapshot()["captions"] if c["who"] == "chronos"]      # nothing spoken
    assert [t["you"] for t in history.recent(10)] == ["we're going with Pocket"]       # not a conversation turn
    ev = [e for e in activity.recent(10) if e["kind"] == "checkpoint"]
    assert ev and ev[-1]["ok"] and "voice decision" in ev[-1]["result"]


def test_a_failed_checkpoint_is_retried_later(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch, ScriptedBrain("error"))

    async def go():
        a.loop = asyncio.get_running_loop()
        assert not await a.run_background("x", 999.0, 1)

    try:
        asyncio.run(go())
    finally:
        a.mouth.shutdown()
    assert checkpoint.last_done() == 0.0
    assert a._ckpt_retry_at > time.monotonic() + 60


def test_talking_cancels_a_checkpoint_without_losing_it(tmp_path, monkeypatch):
    brain = ScriptedBrain("hang")
    a = _app(tmp_path, monkeypatch, brain)

    async def go():
        a.loop = asyncio.get_running_loop()
        a.turn = asyncio.create_task(a.run_background("x", 999.0, 1))
        await asyncio.sleep(0.1)
        assert a.background and not a._foreground()     # the face doesn't show "thinking" for it
        await a.cancel_turn()
        assert not a.background and brain.resets == 2  # before it began, and when it was cut short

    try:
        asyncio.run(go())
    finally:
        a.mouth.shutdown()
    assert checkpoint.last_done() == 0.0               # not marked: it runs again later


def test_checkpoints_wait_for_quiet(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch, ScriptedBrain())
    a.cfg["checkpoint_idle_minutes"] = 10
    a.last_activity = time.monotonic()
    assert not a._checkpoint_ready()
    a.last_activity = time.monotonic() - 11 * 60
    assert a._checkpoint_ready()
    a.cfg["checkpoint_idle_minutes"] = 0               # off
    assert not a._checkpoint_ready()
    a.mouth.shutdown()
