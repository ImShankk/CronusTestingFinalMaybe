"""Lists: found the way you'd say them, never the wrong one, and nothing lost."""
from datetime import datetime, timedelta, timezone

import pytest

from chronos.lists import Lists, shown

NOW = datetime(2026, 12, 24, 14, 20, tzinfo=timezone.utc)


@pytest.fixture
def lists(tmp_path):
    return Lists(tmp_path / "lists.json")


def on(x, done=False):
    return [t["text"] for t in x["things"] if t["done"] == done]


def test_a_list_is_made_when_something_is_put_on_it(lists):
    x, did = lists.change("my shopping list", add=["milk", " two   eggs "], now=NOW)
    assert x["name"] == "Shopping" and on(x) == ["milk", "two eggs"]
    assert did == ["Made a new list, \u201cShopping\u201d.", "Added \u201cmilk\u201d.", "Added \u201ctwo eggs\u201d."]
    x, did = lists.change("Shopping", add=["Milk", "bread"], now=NOW)
    assert on(x) == ["milk", "two eggs", "bread"] and did[0] == "\u201cmilk\u201d was already on it."
    assert len(lists.all()) == 1


def test_things_are_ticked_in_your_own_words(lists):
    lists.change("shopping", add=["semi-skimmed milk", "eggs", "bread rolls"], now=NOW)
    x, _ = lists.change("the shopping list", tick=["milk", "egg"], now=NOW)
    assert on(x, True) == ["semi-skimmed milk", "eggs"] and on(x) == ["bread rolls"]
    x, _ = lists.change("shopping", untick=["two dozen eggs"], now=NOW)
    assert on(x, True) == ["semi-skimmed milk"]
    x, did = lists.change("shopping", clear_ticked=True, now=NOW)
    assert on(x) == ["eggs", "bread rolls"] and x["things"] and did == ["Took off 1 ticked thing."]
    x, did = lists.change("shopping", add=["eggs"], tick=[], now=NOW)
    assert did == ["\u201ceggs\u201d was already on it."]


def test_ticked_things_come_back_when_you_need_them_again(lists):
    lists.change("shopping", add=["milk"], now=NOW)
    lists.change("shopping", tick=["milk"], now=NOW)
    x, did = lists.change("shopping", add=["milk"], now=NOW)
    assert on(x) == ["milk"] and len(x["things"]) == 1 and "open again" in did[0]


def test_it_asks_rather_than_guess(lists):
    lists.change("Christmas shopping", add=["socks"], now=NOW)
    lists.change("Food shopping", add=["red wine", "white wine"], now=NOW)
    with pytest.raises(LookupError, match="Christmas shopping.*Food shopping.*Which one"):
        lists.change("shopping", add=["milk"], now=NOW)
    with pytest.raises(LookupError, match="red wine.*white wine.*Which one"):
        lists.change("food", tick=["wine"], now=NOW)
    lists.change("food", tick=["red wine"], now=NOW)
    x, _ = lists.change("food", tick=["wine"], now=NOW)                 # only one is left to tick
    assert on(x, True) == ["red wine", "white wine"]
    with pytest.raises(LookupError, match="no list called.*Christmas shopping"):
        lists.change("packing", tick=["passport"], now=NOW)
    with pytest.raises(LookupError, match="isn't on that list. On it: .*socks"):
        lists.change("christmas", remove=["scarf"], now=NOW)
    assert [x["name"] for x in lists.all()] == ["Christmas shopping", "Food shopping"]


def test_a_more_particular_list_is_its_own(lists):
    lists.change("shopping", add=["milk"], now=NOW)
    x, _ = lists.change("Christmas shopping", add=["socks"], now=NOW)
    assert x["name"] == "Christmas shopping" and len(lists.all()) == 2
    lists.change("Packing for Denver", add=["boots"], now=NOW)
    x, did = lists.change("Packing", now=NOW)                           # asked for by name alone: a new one
    assert x["name"] == "Packing" and x["things"] == [] and "new list" in did[0]
    assert lists.change("packing", now=NOW)[1] == [] and len(lists.all()) == 4


def test_a_deleted_list_can_be_put_back_for_a_week(lists):
    lists.change("shopping", add=["milk", "eggs"], now=NOW)
    gone, did = lists.change("shopping", delete=True, now=NOW)
    assert gone is None and lists.all() == [] and "put back" in did[0]
    lists.change("shopping", add=["bread"], now=NOW)
    x, _ = lists.change("shopping", put_back=True, now=NOW + timedelta(days=6))
    assert x["name"] == "Shopping (earlier)" and on(x) == ["milk", "eggs"] and len(lists.all()) == 2
    lists.change("", only=x["id"], delete=True, now=NOW)
    with pytest.raises(LookupError, match="for a week"):
        lists.change("shopping", put_back=True, now=NOW + timedelta(days=8))


def test_pages_use_numbers_and_say_when_something_has_gone(lists):
    x, _ = lists.change("todo", add=["a", "b", "c"], now=NOW)
    b = x["things"][1]["id"]
    x, _ = lists.change("", only=x["id"], tick=[b], now=NOW)
    assert on(x, True) == ["b"]
    lists.change("", only=x["id"], remove=[b], now=NOW)
    with pytest.raises(LookupError, match="any more"):
        lists.change("", only=x["id"], tick=[b], now=NOW)
    x, _ = lists.change("todo", add=["d"], now=NOW)
    assert len({t["id"] for t in x["things"]}) == 3
    with pytest.raises(LookupError, match="any more"):
        lists.change("", only=99, add=["x"], now=NOW)


def test_nothing_is_half_done_when_one_part_makes_no_sense(lists):
    lists.change("shopping", add=["milk"], now=NOW)
    with pytest.raises(LookupError):
        lists.change("shopping", add=["eggs"], tick=["caviar"], now=NOW)
    assert on(lists.all()[0]) == ["milk"]


def test_renaming_and_names_in_use(lists):
    lists.change("a", add=["x"], now=NOW)
    lists.change("work", add=["y"], now=NOW)
    x, _ = lists.change("work", rename="Office things", now=NOW)
    assert x["name"] == "Office things"
    with pytest.raises(ValueError, match="already"):
        lists.change("office", rename="A", now=NOW)
    with pytest.raises(ValueError, match="needs a name"):
        lists.change("  ", add=["x"], now=NOW)


def test_a_damaged_entry_doesnt_hide_the_others(lists):
    lists.change("shopping", add=["milk"], now=NOW)
    data = lists._read()
    data["items"].insert(0, {"id": "?", "name": 3})
    lists._write(data)
    assert [x["name"] for x in lists.all()] == ["Shopping"]
    lists.change("shopping", add=["eggs"], now=NOW)
    assert len(lists._read()["items"]) == 2 and on(lists.all()[0]) == ["milk", "eggs"]


def test_what_claude_reads(lists):
    x, _ = lists.change("shopping", add=["milk", "eggs"], now=NOW)
    x, _ = lists.change("shopping", tick=["milk"], now=NOW)
    assert shown(x) == "Shopping: 1 to go, 1 ticked\n- [ ] eggs\n- [x] milk"


def test_from_the_app_and_the_phone(tmp_path, monkeypatch):
    import json

    from test_phone import HOST, _app, _paired, _req
    a = _app(tmp_path, monkeypatch)
    a.cfg["phone_host"], a.server.publish = HOST, False
    a.server.start()
    try:
        _, phone = _paired(a)
        pc = {"Host": f"127.0.0.1:{a.server.port}", "X-Chronos-Token": a.server.token, "Content-Type": "application/json"}

        def ask(where, body=None, headers=None, code=200):
            path, h = ("/phone/lists", phone) if where == "phone" else ("/api/lists", pc)
            st, out, _ = _req(a, "GET" if body is None else "POST", path, body, host=None if where == "phone" else pc["Host"],
                              headers=h if headers is None else headers)
            assert st == code, out
            return json.loads(out) if st == 200 else out
        assert ask("pc") == {"lists": [], "gone": [], "stamp": 0}
        got = ask("pc", {"name": "Shopping"})
        n, seen = got["lists"][0]["id"], a.bus.version
        assert got["did"] == "Made a new list, \u201cShopping\u201d." and a.bus.snapshot()["lists"] == got["stamp"] > 0
        ask("phone", {"id": n, "add": ["milk", "eggs"]})
        assert a.bus.version > seen                                                 # the pages look again
        got = ask("phone", {"id": n, "tick": [1]})
        assert [(t["text"], t["done"]) for t in got["lists"][0]["things"]] == [("milk", True), ("eggs", False)]
        state = json.loads(_req(a, "GET", "/phone/state?v=-1&clip=0&voice=0", headers=phone)[1])
        assert state["lists"] == ask("pc")["stamp"] and "eggs" not in json.dumps(state)
        # what isn't there any more, and nonsense, change nothing
        for where in ("pc", "phone"):
            ask(where, {"id": 99, "add": ["x"]}, code=404)
            ask(where, {"id": n, "tick": [9]}, code=404)
            ask(where, {"id": n, "tick": ["milk"]}, code=400)
            ask(where, {"id": "one", "add": ["x"]}, code=400)
            ask(where, {}, code=400)
        ask("phone", headers={}, code=401)
        ask("phone", {"id": n, "delete": True}, headers={"Cookie": phone["Cookie"]}, code=403)      # another website, with your cookie
        ask("pc", headers={"Host": pc["Host"]}, code=401 if _req(a, "GET", "/api/lists", host=pc["Host"])[0] == 401 else 403)
        assert ask("pc", {"id": n, "delete": True})["gone"] == [{"id": n, "name": "Shopping"}]
        assert ask("phone", {"name": "Shopping", "put_back": True})["lists"][0]["name"] == "Shopping"
    finally:
        a.server.stop()
        a.mouth.shutdown()


def test_forgetting_points_them_out(lists):
    from chronos import forget
    lists.change("gifts", add=["a scarf for Priya"], now=NOW)
    assert ("\u201ca scarf for Priya\u201d on your list Gifts", "Gifts a scarf for Priya") in forget.mentions([], [], lists.all())


def test_one_and_many_are_the_same_word(lists):
    lists.change("Groceries", add=["berries", "dish cloths"], now=NOW)
    x, did = lists.change("the grocery list", add=["milk"], now=NOW)
    assert x["name"] == "Groceries" and did == ["Added \u201cmilk\u201d."] and len(lists.all()) == 1
    x, did = lists.change("groceries", tick=["berry", "dish cloth"], now=NOW)
    assert did == ["Ticked \u201cberries\u201d.", "Ticked \u201cdish cloths\u201d."]
    x, did = lists.change("Glass", add=["windows"], now=NOW)
    assert did[0] == "Made a new list, \u201cGlass\u201d."
