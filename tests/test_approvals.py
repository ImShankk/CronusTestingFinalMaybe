"""Remembered approvals: a yes to a medium-risk kind of thing is kept, so it
isn't asked again; high-risk things are asked every time."""
import asyncio
import socket

from chronos import activity, approvals, risk


def R(tier, reason=""):
    return risk.Risk(tier, reason) if reason else risk.Risk(tier, "x")


def test_the_program_a_command_runs():
    assert approvals._program("git status") == "git"
    assert approvals._program('"C:/Program Files/Git/bin/git.exe" log') == "git"
    assert approvals._program("& python.exe -m pip list") == "python"
    assert approvals._program("") == ""


def test_what_counts_as_the_same_thing(tmp_path):
    m = risk.MEDIUM
    gmail = "mcp__claude_ai_Gmail__search_threads"
    assert approvals.kind(gmail, {}, R(m, risk.ACCOUNT_READ)) == "read:claude_ai_Gmail"
    assert approvals.kind("Bash", {"command": "git status"}, R(m)) == "cmd:git"
    assert approvals.kind("Bash", {"command": "git add . && git push"}, R(m)) is None
    assert approvals.kind("mcp__chronos__open_app", {"name": "Spotify"}, R(m)) == "open:spotify"
    assert approvals.kind("mcp__chronos__open", {"target": "https://www.youtube.com/watch?v=1"}, R(m)) \
        == "open:www.youtube.com"
    assert approvals.kind("Write", {"file_path": str(tmp_path / "a.txt")}, R(m)).startswith("edit:")
    # high and low risk are never remembered
    assert approvals.kind("Bash", {"command": "git push"}, R(risk.HIGH)) is None
    assert approvals.kind("Read", {}, R(risk.LOW)) is None


def test_the_store(tmp_path):
    s = approvals.Approvals(tmp_path / "a.json")
    assert not s.has("read:x") and not s.has(None)
    s.add("read:x", "read Gmail")
    s.add(None)
    assert s.has("read:x") and list(s.all()) == ["read:x"]
    assert approvals.Approvals(tmp_path / "a.json").has("read:x")     # survives a restart
    assert s.clear() == 1 and not s.has("read:x")


def test_a_yes_is_remembered_but_high_risk_is_always_asked(tmp_path, monkeypatch):
    from chronos import app as app_mod
    from chronos.config import load
    from test_flow import FakeEngine, until
    monkeypatch.setattr(app_mod, "STATE_DIR", tmp_path)
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    cfg = load()
    cfg.update(face_port=port, permission_mode="ask", vault_dir=str(tmp_path / "vault"))
    a = app_mod.Chronos(cfg, text_only=True, mute=True, open_browser=False)
    a.mouth.engine = FakeEngine()
    gmail = "mcp__claude_ai_Gmail__search_threads"
    assert risk.classify(gmail, {}, vault_dir=cfg["vault_dir"]).reason == risk.ACCOUNT_READ

    async def go():
        a.loop = asyncio.get_running_loop()
        task = asyncio.create_task(a._gate(gmail, {"query": "is:unread"}, None))
        await until(lambda: a.pending is not None)
        a._answer_pending("yes")
        assert (await task).behavior == "allow"
        # the next Gmail read goes ahead without asking, a Calendar read still asks
        assert (await a._gate("mcp__claude_ai_Gmail__get_thread", {"id": "1"}, None)).behavior == "allow"
        assert a.pending is None
        task = asyncio.create_task(a._gate("mcp__claude_ai_Google_Calendar__list_events", {}, None))
        await until(lambda: a.pending is not None)
        a._answer_pending(False)
        assert (await task).behavior == "deny"
        # high risk: asked again after a yes
        for _ in range(2):
            task = asyncio.create_task(a._gate("Bash", {"command": "git push"}, None))
            await until(lambda: a.pending is not None)
            a._answer_pending(True)
            assert (await task).behavior == "allow"
        assert not any(k.startswith("cmd:") for k in a.approvals.all())

    try:
        asyncio.run(go())
    finally:
        a.mouth.shutdown()
    ev = [e for e in activity.recent(20) if e["kind"] == "permission"]
    assert ("allowed", "remembered") in [(e["decision"], e["by"]) for e in ev]


def test_two_asks_at_once_become_one(tmp_path, monkeypatch):
    """Two emails read side by side: one question, and the yes covers both."""
    from chronos import app as app_mod
    from chronos.config import load
    from test_flow import FakeEngine, until
    monkeypatch.setattr(app_mod, "STATE_DIR", tmp_path)
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    cfg = load()
    cfg.update(face_port=port, permission_mode="ask", vault_dir=str(tmp_path / "vault"))
    a = app_mod.Chronos(cfg, text_only=True, mute=True, open_browser=False)
    a.mouth.engine = FakeEngine()

    async def go():
        a.loop = asyncio.get_running_loop()
        t1 = asyncio.create_task(a._gate("mcp__claude_ai_Gmail__get_message", {"id": "1"}, None))
        t2 = asyncio.create_task(a._gate("mcp__claude_ai_Gmail__get_message", {"id": "2"}, None))
        await until(lambda: a.pending is not None)
        assert a.pending["what"].startswith("read your Gmail")
        a._answer_pending(True)
        assert (await t1).behavior == "allow" and (await t2).behavior == "allow"

    try:
        asyncio.run(go())
    finally:
        a.mouth.shutdown()
    ev = [(e["decision"], e["by"]) for e in activity.recent(20) if e["kind"] == "permission"]
    assert ev[-2:] == [("approved", "click"), ("allowed", "remembered")]
