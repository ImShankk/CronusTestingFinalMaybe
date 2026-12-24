"""What Chronos knows about itself: what's new, its own guide, its settings."""
import asyncio
import json

import pytest

from chronos import about, approvals, gate, risk, tools, update


@pytest.fixture
def news(tmp_path, monkeypatch):
    f = tmp_path / "WHATS_NEW.md"
    monkeypatch.setattr(about, "FILE", f)
    monkeypatch.setattr(about, "SEEN", tmp_path / "state" / "news.json")
    monkeypatch.setattr(update, "record", lambda root=None: {"to": "abc"})

    def write(*titles):
        f.write_text("# New\n\nIntro.\n\n" + "\n".join(f"## 1 May 2027: {t}\n- one thing\n  that goes on\n- another\n" for t in titles))
    write("A")
    return write


def titles(entries):
    return [e["title"] for e in entries]


def test_you_see_whats_new_until_youve_seen_it(news):
    assert about.entries() == [{"date": "1 May 2027", "title": "A", "lines": ["one thing that goes on", "another"]}]
    assert titles(about.unseen()) == ["A"]
    about.seen()
    assert about.unseen() == []
    news("C", "B", "A")
    assert titles(about.unseen()) == ["C", "B"]
    news("F", "E", "D", "C2", "B2")                            # the one you'd seen last is gone from the list
    about.seen()
    news("G", "F")
    assert titles(about.unseen()) == ["G"]


def test_on_a_new_installation_nothing_is_news(news, monkeypatch):
    monkeypatch.setattr(update, "record", lambda root=None: {"checked": 1, "why": "up to date"})
    assert about.unseen() == []
    news("B", "A")
    assert titles(about.unseen()) == ["B"]


def test_a_long_absence_or_a_damaged_marker_shows_a_few(news):
    news("E", "D", "C", "B", "A")
    assert titles(about.unseen()) == ["E", "D", "C"]
    about.SEEN.parent.mkdir()
    about.SEEN.write_text("{oh no")
    assert titles(about.unseen()) == ["E", "D", "C"]
    about.FILE.unlink()
    assert about.unseen() == [] and about.seen() is None


def test_the_real_list_is_readable():
    for e in about.entries():
        assert e["date"] and e["title"] and e["lines"], e
    assert len(about.entries()) >= 3


def ask(**kw):
    r = asyncio.run(tools.about_chronos.handler(kw))
    assert not r.get("is_error")
    return r["content"][0]["text"]


def test_the_guide_covers_what_there_is():
    """Every page and every phrase that controls the session is in it, and it
    stays short enough to be read whole."""
    import re

    from chronos.config import ROOT, load
    said = ask(what="guide")
    pages = re.search(r"const TITLES = \{(.*?)\}", (ROOT / "face" / "app.html").read_text(encoding="utf-8")).group(1)
    for page in re.findall(r'"([^"]+)"', pages):
        assert page in said, page
    for phrase in ("think harder", "quick mode", "wake word mode", "hands free", "push to talk", "clear the session",
                   "compact the session", "stop asking for permission", "confirm", "start asking again", "goodbye Chronos"):
        assert phrase in said.replace("Wake word", "wake word").replace("Think", "think"), phrase
    assert "Speaking rate: " in said and len(said) < 11000 and load()


def test_settings_as_they_are_now(monkeypatch):
    from chronos import config
    monkeypatch.setattr(config, "load", lambda: {**config.DEFAULTS, "heads_ups": False, "words": ["Siobhan"], "voice": "bm_lewis"})
    said = "\n".join(about.settings())
    assert "bring things up by itself (more on the Heads-ups page): off" in said and "bm_lewis" in said
    assert "Siobhan" not in said and "Names and words to know: 1 so far" in said


def test_whats_new_by_voice_counts_as_seen(news, monkeypatch):
    monkeypatch.setattr(update, "version", lambda root=None: "1234567890")
    said = ask(what="new")
    assert "Version 1234567." in said and "one thing that goes on" in said and about.unseen() == []


def test_how_it_stands_with_updates(news, monkeypatch):
    rec = {"checked": 1000.0, "why": "up to date"}
    monkeypatch.setattr(update, "record", lambda root=None: rec)
    monkeypatch.setattr(update, "version", lambda root=None: "1234567890")
    assert "10 minutes ago: up to date" in about.state(1600.0) and "3 hours ago" in about.state(1000 + 3 * 3600)
    rec.update(status="undone", why="went back to abc: the engine never came up")
    assert "the engine never came up" in about.state(1600.0)
    rec["held"] = {"to": "x", "files": ["face/app.html"], "commits": 0}
    assert "1 file here has changes of your own" in about.state(1600.0)


# ---- updating when you ask ------------------------------------------------------------------
UPDATE = "mcp__chronos__update_chronos"


def test_updating_is_always_asked_and_never_remembered(monkeypatch):
    r = risk.classify(UPDATE, {}, vault_dir="vault")
    assert r.tier == risk.HIGH and risk.decide(r, auto=True) == "ask" and risk.decide(r, auto=True, background=True) == "deny"
    assert approvals.kind(UPDATE, {}, r) is None
    assert UPDATE not in tools.TOOL_NAMES and tools.update_chronos not in tools.TASK_TOOLS + tools.ROUTINE_TOOLS
    assert tools.about_chronos in tools.TASK_SAFE and tools.about_chronos in tools.ROUTINE_SAFE
    monkeypatch.setattr(update, "record", lambda root=None: {})
    assert gate.describe(UPDATE, {})[0] == "update myself now"
    monkeypatch.setattr(update, "record", lambda root=None: {"held": {"files": ["a", "b"], "commits": 0}})
    said, detail = gate.describe(UPDATE, {})
    assert said == "update myself now, and put your own changes here on a branch" and "2 files here have" in detail


def test_updating_by_voice(monkeypatch, tmp_path):
    monkeypatch.setattr(update, "STATE_DIR", tmp_path)
    monkeypatch.delenv("CHRONOS_DESKTOP", raising=False)
    r = asyncio.run(tools.update_chronos.handler({}))
    assert r.get("is_error") and "desktop app" in r["content"][0]["text"] and not update.asked()
    monkeypatch.setenv("CHRONOS_DESKTOP", "1")
    r = asyncio.run(tools.update_chronos.handler({}))
    assert not r.get("is_error") and update.asked()


# ---- in the app --------------------------------------------------------------------------------
def test_the_app_shows_it_and_can_ask(news, monkeypatch, tmp_path):
    from types import SimpleNamespace

    from chronos import api
    a = api.DesktopApi(SimpleNamespace(cfg={}))
    assert titles(a.get("/api/news", {})["unseen"]) == ["A"]
    a.post("/api/news/seen", {})
    r = a.get("/api/news", {})
    assert r["unseen"] == [] and titles(r["all"]) == ["A"]
    monkeypatch.setattr(update, "STATE_DIR", tmp_path)
    monkeypatch.delenv("CHRONOS_DESKTOP", raising=False)
    with pytest.raises(api.ApiError) as e:
        a.post("/api/update/now", {})
    assert e.value.code == 409
    monkeypatch.setenv("CHRONOS_DESKTOP", "1")
    a.post("/api/update/now", {})
    assert update.asked() and json.loads(json.dumps(r))
