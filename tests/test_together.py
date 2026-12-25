"""What Chronos says and what it shows belong together: on the screens, in what's kept, and on the phone."""
import asyncio
import gzip
import http.client
import json
import re
import threading
import time
from datetime import date

import pytest

from chronos import app as app_mod
from chronos import forget, history, lookback, memory, tasks
from chronos.bus import Bus
from test_phone import _app, _away, _Notes, _paired, _req, _routine, _run, served      # noqa: F401  (a fixture)
from test_tasks import _go
from test_tasks import app as world      # noqa: F401  (a fixture)

CARD = {"title": "Friday", "text": "**Work:** none today", "rich": True}


# ---- the screens -------------------------------------------------------------------------------
def test_a_card_belongs_to_the_reply_it_was_shown_in():
    bus = Bus()
    bus.card("Before", "x")
    turn = bus.turn = bus.new_turn()
    bus.caption("you", "what's on today")
    bus.card("During", "y", rich=True)
    bus.caption("chronos", "Nothing much.", turn=turn)
    bus.turn = 0
    bus.card("After", "z")
    s = bus.snapshot()
    assert [(c["title"], bool(c["turn"])) for c in s["cards"]] == [("Before", False), ("During", True), ("After", False)]
    assert s["captions"][-1]["turn"] == turn == s["cards"][1]["turn"]
    assert [c["title"] for c in bus.cards_of(turn)] == ["During"] and bus.cards_of(0) == []


def test_two_replies_never_share_a_number():
    bus = Bus()
    assert len({bus.new_turn() for _ in range(5)}) == 5 and all(bus.new_turn() for _ in range(3))


def test_whats_forgotten_goes_from_the_screens():
    bus = Bus()
    bus.caption("you", "the letter to the bank")
    bus.caption("you", "and the weather")
    bus.card("Letter", "Dear bank")
    bus.card("Weather", "Rain")
    was, v = bus.snapshot()["past"], bus.version
    bus.forget(lambda x: "letter" in x.lower())
    s = bus.snapshot()
    assert [c["text"] for c in s["captions"]] == ["and the weather"] and [c["title"] for c in s["cards"]] == ["Weather"]
    assert s["past"] != was and bus.version != v                   # an open phone sees that, and reads the conversation again
    for i in range(30):                                            # still only the last few
        bus.caption("you", f"line {i}")
        bus.card("c", str(i))
    assert len(bus.snapshot()["captions"]) == 8 and len(bus.snapshot()["cards"]) == 3


def test_the_reply_that_says_its_gone_stays(tmp_path):
    """It's cleared up while that's still being said."""
    bus = Bus()
    turn = bus.new_turn()
    bus.caption("you", "forget the letter")
    bus.card("Letter", "Dear bank", turn=turn)
    said = app_mod.SpokenCaption(bus, turn)
    said.heard("Nothing about the letter is left.")
    bus.forget(lambda x: "letter" in x.lower(), keep=turn)
    said.heard("Anything else?")
    s = bus.snapshot()
    assert [c["text"] for c in s["captions"]] == ["Nothing about the letter is left. Anything else?"] and not s["cards"]


# ---- what's kept ---------------------------------------------------------------------------------
def test_a_card_is_kept_with_what_was_said(tmp_path):
    bus = Bus()
    turn = bus.new_turn()
    bus.card(CARD["title"], CARD["text"], rich=True, turn=turn)
    history.record("(routine) Morning briefing", "Nothing on today.", [], source="routine", cards=bus.cards_of(turn))
    history.record("thanks", "Any time.", [])
    first, second = history.recent(2)
    card = first["cards"][0]
    assert (card["title"], card["text"], card["rich"]) == ("Friday", "Work: none today", CARD["text"]) and "cards" not in second


def test_words_that_were_only_on_a_card_can_be_forgotten(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir(exist_ok=True)
    history.record("(routine) Morning briefing", "Two things came in.", [], source="routine",
                   cards=[{"seq": 1, "title": "Email", "text": "The dentist wants to move Tuesday", "rich": True}])
    history.record("hello", "Hi.", [])
    index = memory.index_for(str(vault))
    found = forget.find(index, "dentist")
    assert [t.kind for t in found.things] == ["turn"]
    done = forget.forget(index, {"find": found.id})
    assert done.n == 1 and [t["you"] for t in history.recent(10)] == ["hello"]
    forget.put_back(index, done.id)
    assert any((t.get("cards") or [{}])[0].get("title") == "Email" for t in history.recent(10))


def test_forgetting_one_of_two_things_written_at_the_same_moment(tmp_path, monkeypatch):
    """Windows' clock moves every 16 ms, and a turn is told from the next by its time."""
    now = [time.time()]
    monkeypatch.setattr(history.time, "time", lambda: now[0])
    for i in range(3):
        history.record(f"(routine) number {i}", "Something.", [], source="routine")
    a, b, c = history.recent(3)
    assert a["t"] < b["t"] < c["t"] < now[0] + .01
    history.remove(history.days()[-1], {b["t"]})
    assert [t["you"][-1] for t in history.recent(3)] == ["0", "2"]
    now[0] -= 3600                                             # the clock was set back: go by it
    history.record("hello", "Hi.", [])
    assert history.recent(1)[0]["t"] == now[0]


def test_looking_back_says_what_was_on_screen(tmp_path):
    history.record("(routine) Morning briefing", "Nothing on today.", [], source="routine", cards=[dict(CARD, seq=1)])
    assert "Nothing on today.; on screen: Friday" in lookback.told(tmp_path, date.today(), date.today())


def test_the_record_says_when_a_turn_began(tmp_path, monkeypatch):
    """So the page knows which of the words it's showing live are in it."""
    a = _app(tmp_path, monkeypatch)

    async def go():
        a._tell("routine", "Morning briefing", "Nothing on today.", [CARD], "pc", tag="routine-1")
    _run(a, go)
    kept, line = history.recent(1)[0], a.bus.snapshot()["captions"][-1]
    assert kept["from"] - .01 <= line["ts"] <= kept["t"]
    history.record("hello", "Hi.", [])
    assert "from" not in history.recent(1)[0]


# ---- what Chronos brings to you --------------------------------------------------------------------
def test_a_briefing_is_words_first_then_its_card(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    order = []
    cap, card = a.bus.caption, a.bus.card
    monkeypatch.setattr(a.bus, "caption", lambda *p, **k: order.append("words") or cap(*p, **k))
    monkeypatch.setattr(a.bus, "card", lambda *p, **k: order.append("card") or card(*p, **k))

    async def go():
        a._tell("routine", "Morning briefing", "Nothing on today.", [CARD], "pc", tag="routine-1")
        assert await asyncio.to_thread(a.mouth.wait_done, 5)
    _run(a, go)
    s = a.bus.snapshot()
    assert order == ["words", "card"]                              # said once: speaking it doesn't write it again
    assert s["captions"][-1]["of"] == {"kind": "routine", "name": "Morning briefing"}
    assert s["captions"][-1]["turn"] == s["cards"][-1]["turn"] != 0
    kept = history.recent(1)[0]
    assert kept["you"] == "(routine) Morning briefing" and [c["title"] for c in kept["cards"]] == ["Friday"]


def test_whats_waiting_comes_as_soon_as_you_open_the_app(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    _Notes(a)
    _away(monkeypatch, a)
    monkeypatch.setattr(app_mod, "TICK_S", 60)
    a.routines.hold(_routine(a), "Rain from noon.", CARD)

    async def go():
        a.loop = asyncio.get_running_loop()
        loop = asyncio.create_task(a.routine_loop())
        await asyncio.sleep(.4)
        assert len(a.routines.notices()) == 1                      # away, and no notifications: it waits
        t = time.monotonic()
        await asyncio.to_thread(a.phone_here, True)
        while not a.bus.snapshot()["captions"] and time.monotonic() - t < 20:
            await asyncio.sleep(.02)
        assert time.monotonic() - t < 15 and not a.routines.notices(), "it waited for the next look round"
        loop.cancel()
    _run(a, go)
    assert a.bus.snapshot()["captions"][-1]["text"] == "Rain from noon."


@pytest.mark.parametrize("what", ["routine", "task"])
def test_closing_while_its_about_to_tell_you_loses_nothing(world, monkeypatch, what):
    """It has just come off the list of what's waiting, and Chronos closes (an update, say) before a word is out."""
    taken = threading.Event()

    def slowly(real):
        def does(*a):
            got = real(*a)
            taken.set()
            time.sleep(.6)
            return got
        return does

    async def scenario():
        if what == "routine":
            monkeypatch.setattr(world.routines, "take", slowly(world.routines.take))
            world.routines.hold(_routine(world), "Rain from noon.", CARD)
        else:
            t = tasks.Task(id=7, title="Tidy up", request="Do it.", status="done", result="Rain from noon.", finished=time.time())
            monkeypatch.setattr(world.tasks.store, "save", slowly(world.tasks.store.save))
            world.tasks.untold.append(t)
        assert await asyncio.to_thread(taken.wait, 10)
    _go(world, scenario)
    assert not world.routines.notices() and not world.tasks.untold
    assert "Rain from noon." in history.recent(1)[0]["chronos"]


def test_nothing_new_is_brought_up_while_its_closing(world):
    async def scenario():
        assert world._settled()
        world.stopping.set()
        assert not world._settled()
    _go(world, scenario)



# ---- the phone's side of it ----------------------------------------------------------------------------
def test_opening_the_phone_app_is_one_trip(served):                # noqa: F811
    a, _ = served
    _, h = _paired(a)
    history.record("(routine) Morning briefing", "Nothing on today.", [], source="routine", cards=[dict(CARD, seq=7)])
    a.bus.caption("chronos", "Hello.")
    got = json.loads(_req(a, "GET", "/phone/hello?turns=40", headers=h)[1])
    assert got["paired"] and [t["cards"][0]["title"] for t in got["turns"]] == ["Friday"]
    assert got["state"]["captions"][-1]["text"] == "Hello." and "version" in got["state"] and "past" in got["state"]
    assert a._on_phone()
    v = got["state"]["version"]
    again = json.loads(_req(a, "GET", f"/phone/state?v={v - 1}&turns=40", headers=h)[1])
    assert len(again["turns"]) == 1 and "turns" not in json.loads(_req(a, "GET", "/phone/state?v=-1", headers=h)[1])
    assert "turns" not in json.loads(_req(a, "GET", "/phone/hello", headers=h)[1])


def test_opening_it_without_being_paired_says_nothing(served):     # noqa: F811
    a, _ = served
    history.record("secret", "words", [])
    got = json.loads(_req(a, "GET", "/phone/hello?turns=40")[1])
    assert got == {"paired": False} and not a._on_phone()


def test_the_phones_page_knows_which_one_it_is(served):            # noqa: F811
    a, _ = served
    page = _req(a, "GET", "/m/")[1].decode()
    now = a.bus.info["pages"]
    assert re.search(r'<meta name="pages" content="([^"]*)">', page)[1] == now != ""
    _, h = _paired(a)
    assert json.loads(_req(a, "GET", "/phone/state?v=-1", headers=h)[1])["pages"] == now      # the same: it stays as it is


def test_words_go_to_the_phone_packed_small(served):               # noqa: F811
    a, _ = served
    _, h = _paired(a)
    plain, r = _req(a, "GET", "/m/")[1], _req(a, "GET", "/m/")[2]
    assert r.getheader("Content-Encoding") is None
    c = http.client.HTTPConnection("127.0.0.1", a.server.port, timeout=10)
    for path, kind in (("/m/", "text/html; charset=utf-8"), ("/m/cards.js", "text/javascript; charset=utf-8")):
        c.request("GET", path, headers={"Host": a.cfg["phone_host"], "Accept-Encoding": "gzip, br"})
        r = c.getresponse()
        body = r.read()
        assert r.getheader("Content-Encoding") == "gzip" and r.getheader("Content-Type") == kind
        assert len(body) == int(r.getheader("Content-Length")) < 40_000
        if path == "/m/":
            assert gzip.decompress(body) == plain
    c.request("GET", "/m/icon-192.png", headers={"Host": a.cfg["phone_host"], "Accept-Encoding": "gzip"})      # already small
    r = c.getresponse()
    assert r.getheader("Content-Encoding") is None and r.read()[:4] == b"\x89PNG"
    c.close()
