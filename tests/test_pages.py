"""What the open pages depend on: numbers that are never used again, a
reminder in the conversation, and noticing that Chronos was updated."""
import asyncio
import sys
import time
import types
from datetime import timedelta

import pytest
from test_flow import captions, chronos, until  # noqa: F401 (chronos is a fixture)
from test_phone import _req, served  # noqa: F401 (served is a fixture)

from chronos import app as app_mod
from chronos import checkpoint, clock, config, history, memory, server
from chronos.api import ApiError, coerce
from chronos.bus import Bus


def test_a_restart_never_uses_a_number_again():
    """A phone left open shows a message by its number: used again, the new
    message would be written over an old one."""
    old = Bus()
    last = max(old.caption("you", "hello"), old.card("a", "b"), old.version)
    time.sleep(0.02)
    new = Bus()
    assert new.version > last and new.caption("you", "hello") > last


def test_a_reply_belongs_to_its_turn_however_late_its_heard():
    """The phone leaves out what's older than the history it just loaded. A
    short reply is in the history before its first word is heard."""
    bus = Bus()
    cap = app_mod.SpokenCaption(bus)
    recorded = time.time() + 0.001
    time.sleep(0.02)
    cap.heard("Done.")
    assert bus.snapshot()["captions"][-1]["ts"] < recorded


def test_a_reminder_going_off_is_in_the_conversation(chronos):  # noqa: F811
    app = chronos

    async def scenario():
        runner = asyncio.create_task(app.run())
        await until(lambda: any("online" in t for t in captions(app)))
        now = app.now()
        app.store.add("Did you call the bank?", now + timedelta(seconds=1), now=now)
        await until(lambda: any("bank" in t for t in captions(app)))
        await until(lambda: any(t["source"] == "reminder" for t in history.recent()))
        app._from_thread("quit", True)
        await runner
    asyncio.run(asyncio.wait_for(scenario(), 30))
    turn = next(t for t in history.recent() if t["source"] == "reminder")
    assert (turn["you"], turn["chronos"]) == ("(reminder)", "Reminder: Did you call the bank?")     # and no "?."


def test_what_reminders_leave_in_the_conversation(tmp_path):
    for i in range(5):
        history.record("(reminder)", f"Reminder: water the plants {i}.", source="reminder")
    turns = checkpoint.pending(0)
    assert len(turns) == 5 and not checkpoint.due(turns)                # nothing in them to write down...
    assert not checkpoint.due(turns, now=time.time() + 9 * 3600)
    history.record("done that", "Nice.")
    assert checkpoint.due(checkpoint.pending(0), now=time.time() + 9 * 3600)
    day = next(history.HIST_DIR.glob("*.jsonl"))
    assert [t for _, t in memory.conversation_chunks(day)] == ["You: done that\nChronos: Nice."]     # ...or to find


def test_a_restart_remembers_the_reminder_that_just_went_off(chronos):  # noqa: F811
    """So "remind me again in ten minutes" makes sense right after an update."""
    history.record("(reminder)", "Reminder: take the bins out.", source="reminder")
    chronos._catch_up()
    assert chronos.told == ["Reminder: take the bins out."]
    chronos.mouth.shutdown()


def test_an_open_page_can_tell_that_it_was_updated(tmp_path, monkeypatch):
    for f in ("app.html", "index.html", "phone/index.html"):
        (tmp_path / f).parent.mkdir(exist_ok=True)
        (tmp_path / f).write_text("one", encoding="utf-8")
    monkeypatch.setattr(server, "FACE_DIR", tmp_path)
    monkeypatch.setattr(server, "PHONE_DIR", tmp_path / "phone")
    bus = Bus()
    server.FaceServer(bus, 1, publish=False)
    was = bus.snapshot()["info"]["pages"]
    assert was == server.pages()
    (tmp_path / "phone/index.html").write_text("two", encoding="utf-8")
    assert server.pages() != was
    (tmp_path / "app.html").unlink()                                     # never a reason not to start
    assert server.pages()


def test_the_pages_share_how_cards_are_drawn(served):      # noqa: F811
    """One file draws them in the window, the face and the phone, and it's
    there without a connection too."""
    st, body, r = _req(served[0], "GET", "/m/cards.js")
    assert st == 200 and "javascript" in r.getheader("Content-Type") and b"window.Cards" in body
    face = config.ROOT / "face"
    for page, src in (("app.html", "/m/cards.js"), ("index.html", "/m/cards.js"), ("phone/index.html", "cards.js")):
        assert f'<script src="{src}"></script>' in (face / page).read_text(encoding="utf-8"), page
    assert '"/m/cards.js"' in (face / "phone/sw.js").read_text(encoding="utf-8")
    code = (face / "phone/cards.js").read_text(encoding="utf-8")
    assert "innerHTML" not in code and "insertAdjacentHTML" not in code and "(?<" not in code   # no old iPhone reads that last one


def test_a_mistake_in_a_page_reaches_the_log(served, monkeypatch):       # noqa: F811
    said = []
    monkeypatch.setattr(server, "log", said.append)
    a, _ = served
    here = f"127.0.0.1:{a.server.port}"
    st, *_ = _req(a, "POST", "/oops", {"page": "window" * 9, "text": "x is not defined\n" + "y" * 5000}, host=here,
                  headers={"X-Chronos-Token": a.server.token, "Content-Type": "application/json"})
    assert st == 200 and len(said) == 1 and said[0].startswith("[page] windowwindow") and "\n" not in said[0] and len(said[0]) < 700
    assert _req(a, "POST", "/oops", {"text": "hi"}, host=here)[0] == 403 and _req(a, "POST", "/oops", {"text": "hi"})[0] == 403


def test_a_mistyped_time_zone_or_talk_key_isnt_saved(monkeypatch):
    assert coerce("timezone", " Europe/London ") == "Europe/London" and coerce("timezone", "") == ""
    for bad in ("London", "Mars/Olympus", "../etc/passwd", "America"):
        assert not clock.known(bad), bad
        with pytest.raises(ApiError, match="time zone"):
            coerce("timezone", bad)

    def resolve(name):
        if name == "no keyboard":
            raise ImportError("no display")
        if name not in ("", "f9"):
            raise ValueError(name)
    monkeypatch.setitem(sys.modules, "chronos.keys", types.SimpleNamespace(resolve=resolve))
    monkeypatch.setattr("chronos.api.keys", types.SimpleNamespace(resolve=resolve))
    assert coerce("ptt_key", "f9") == "f9" and coerce("ptt_key", "") == "right_ctrl"
    assert coerce("ptt_key", "no keyboard") == "no keyboard"             # can't tell just now: don't refuse it
    with pytest.raises(ApiError, match="not a key"):
        coerce("ptt_key", "righ ctrl")


def test_a_talk_key_that_isnt_one_falls_back_and_says_so(chronos, monkeypatch):  # noqa: F811
    class Key:
        def __init__(self, name):
            if name != "right_ctrl":
                raise ValueError(f"unknown talk key {name!r}")

        def wait_press(self, timeout):
            chronos.stopping.set()
    monkeypatch.setitem(sys.modules, "chronos.keys", types.SimpleNamespace(TalkKey=Key))
    chronos.cfg["ptt_key"] = "righ ctrl"
    chronos._start_talk_key()
    snap = chronos.bus.snapshot()
    assert snap["info"]["ptt_key"] == "right_ctrl" and "righ ctrl" in snap["cards"][-1]["text"]

    def broken(name):
        raise OSError("no hook")
    monkeypatch.setitem(sys.modules, "chronos.keys", types.SimpleNamespace(TalkKey=broken))
    chronos._start_talk_key()
    assert "isn't working" in chronos.bus.snapshot()["cards"][-1]["text"]
    chronos.mouth.shutdown()
