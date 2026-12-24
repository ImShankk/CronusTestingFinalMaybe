"""What happened on a day, or in a week."""
import asyncio
import json
import os
from datetime import date, datetime

import pytest

from chronos import activity, gate, history, lookback, memory, review, tools

TODAY = date(2026, 12, 24)
at = lambda day, clock="10:00": datetime.fromisoformat(f"{day}T{clock}").timestamp()


@pytest.fixture
def past(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    monkeypatch.setattr(history, "HIST_DIR", tmp_path / "conversations")
    monkeypatch.setattr(activity, "ACT_DIR", tmp_path / "activity")
    monkeypatch.setattr(review, "LOG", review.Learned(tmp_path / "learned.jsonl"))
    monkeypatch.setitem(memory._DEFAULT, os.path.normcase(str(v.resolve())), memory.MemoryIndex(v, tmp_path / "m.db"))
    monkeypatch.setitem(tools.CFG, "vault_dir", str(v))
    monkeypatch.setattr(tools.clock, "now", lambda tz=None: datetime(2026, 12, 24, 9, 0).astimezone())

    class Past:
        vault = v

        def said(self, day, you, me="Right.", clock="10:00", source=""):
            history.HIST_DIR.mkdir(exist_ok=True)
            with open(history.HIST_DIR / f"{day}.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": at(day, clock), "you": you, "chronos": me, "tools": [], "source": source}) + "\n")

        def did(self, day, **e):
            activity.ACT_DIR.mkdir(exist_ok=True)
            with open(activity.ACT_DIR / f"{day}.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": at(day), **e}) + "\n")

        def note(self, rel, text, day="2026-01-01"):
            p = v / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
            os.utime(p, (at(day), at(day)))
            return p

        def ask(self, **ti):
            out = asyncio.run(tools.memory_search.handler(ti))
            return out["content"][0]["text"], bool(out.get("is_error"))
    return Past()


def test_yesterday(past):
    past.note("01 - Daily Notes/2026-12-23.md", "---\ntype: log\n---\n# 2026-12-23\n- Finished the shed roof", "2026-12-23")
    past.note("03 - People/Priya.md", "# Priya\n- Allergic to peanuts\n- Moved to Leeds", "2026-12-23")
    past.note("02 - Projects/Shed.md", "# Shed\nRoof on.", "2026-12-23")
    past.note("02 - Projects/Boat.md", "# Boat\nOld news.", "2026-12-20")
    review.LOG.path.write_text(json.dumps({"t": at("2026-12-23"), "note": "03 - People/Priya.md", "by": "conversation", "outside": "",
                                           "new": [review.fingerprint("- Moved to Leeds")]}) + "\n", encoding="utf-8")
    past.said("2026-12-23", "The roof is on at last", "Good work.")
    past.said("2026-12-23", "(reminder)", "Reminder: call the dentist.", "15:05", "reminder")
    past.said("2026-12-23", "(checkpoint)", "x", "16:00", "checkpoint")
    past.said("2026-12-22", "Something else entirely")
    past.did("2026-12-23", kind="task", event="done", name="Find a skip")
    past.did("2026-12-23", kind="permission", decision="approved", tier="medium", what="create quote.txt")
    past.did("2026-12-23", kind="permission", decision="denied", tier="high", what="delete everything")
    past.did("2026-12-23", kind="permission", decision="allowed", tier="low", what="look at a note")
    told, wrong = past.ask(from_day="2026-12-23")
    assert not wrong and told.startswith("Wednesday 23 December 2026")
    for x in ("Finished the shed roof", "10:00 AM they said \u201cThe roof is on at last\u201d; you: Good work.",
              "3:05 PM you brought up (reminder): Reminder: call the dentist.", "- Priya: Moved to Leeds", "Also changed: Shed",
              "Task finished: Find a skip", "Did: create quote.txt", "1 turn:"):
        assert x in told, x
    for x in ("peanuts", "checkpoint", "Something else", "Boat", "delete everything", "look at a note"):
        assert x not in told, x


def test_a_week_fits_and_says_whats_left_out(past):
    for d in range(17, 24):
        for i in range(60):
            past.said(f"2026-12-{d}", f"{'word ' * 30}{i}" if i % 2 else "yes", clock=f"{8 + i // 10:02d}:{i % 60:02d}")
        past.note(f"01 - Daily Notes/2026-12-{d}.md", f"# d\n- start {d}\n" + "- a line of the day\n" * 200)
        for i in range(80):
            past.did(f"2026-12-{d}", kind="permission", decision="approved", tier="medium", what=f"create file {i}.txt")
    told, _ = past.ask(from_day="2026-12-17", to_day="2026-12-23")
    assert told.startswith("Thursday 17 December 2026 to Wednesday 23 December 2026")
    assert len(told) < lookback.NOTES + lookback.TALK + 2 * lookback.REST + 3000
    for d in range(17, 24):
        assert f"start {d}" in told and f"{d} December 2026, 60 turns" in told
    assert "\u201cyes\u201d" not in told and "more, mostly shorter" in told and "the rest is in" in told and "more." in told


def test_words_on_certain_days(past):
    past.said("2026-12-10", "The car needs new tyres")
    past.said("2026-12-22", "The car passed its test")
    past.note("02 - Projects/Car.md", "# Car\n- Buy winter tyres", "2026-12-11")
    told, _ = past.ask(query="car", from_day="2026-12-20", to_day="2026-12-24")
    assert "passed" in told and "tyres" not in told
    assert "tyres" in past.ask(query="car", from_day="2026-12-11")[0]
    told, wrong = past.ask(query="car", from_day="2026-12-01", to_day="2026-12-02")
    assert "Nothing about 'car' from 2026-12-01 to 2026-12-02" in told and not wrong
    assert "tyres" in past.ask(query="car")[0]


@pytest.mark.parametrize("ti, why", [({"from_day": "yesterday"}, "2026-12-21"), ({"from_day": "2026-12-25"}, "still to come"),
                                     ({"from_day": "2025-01-01", "to_day": "2026-01-01"}, "92 days"), ({}, "or the days")])
def test_days_that_make_no_sense(past, ti, why):
    told, wrong = past.ask(**ti)
    assert wrong and why in told


def test_an_empty_day_and_the_wrong_way_round(past):
    assert "nothing on record" in past.ask(from_day="2026-12-01")[0]
    assert lookback.span("2026-12-23", "2026-12-20", TODAY) == (date(2026, 12, 20), date(2026, 12, 23))
    assert lookback.span("2026-12-20", "2026-12-31", TODAY)[1] == TODAY
    assert gate.refusal("mcp__chronos__memory_search", {"from_day": "2026-12-23"}) == ""


def test_odd_entries_are_passed_over(past):
    past.said("2026-12-23", "fine")
    with open(history.HIST_DIR / "2026-12-23.jsonl", "a", encoding="utf-8") as f:
        f.write('nonsense\n{"t": "x"}\n{"t": 1}\n')
    activity.ACT_DIR.mkdir()
    (activity.ACT_DIR / "2026-12-23.jsonl").write_text('[1]\nnonsense\n{"kind": "task"}\n', encoding="utf-8")
    assert "\u201cfine\u201d" in past.ask(from_day="2026-12-23")[0]
    assert history.on("../x") == [] and history.days() == ["2026-12-23"]


def test_any_day_on_the_conversation_page(past, monkeypatch, tmp_path):
    from test_phone import _app, _req
    for d in ("2026-12-01", "2026-12-15", "2026-12-23"):
        past.said(d, f"on {d}")
    a = _app(tmp_path, monkeypatch)
    monkeypatch.setattr(history, "HIST_DIR", tmp_path / "conversations")
    a.server.publish = False
    a.server.start()
    try:
        def get(q):
            st, out, _ = _req(a, "GET", f"/api/history?{q}", None, host=f"127.0.0.1:{a.server.port}", headers={"X-Chronos-Token": a.server.token})
            assert st == 200
            return json.loads(out)
        d = get("day=2026-12-15")
        assert [t["you"] for t in d["turns"]] == ["on 2026-12-15"] and (d["before"], d["after"]) == ("2026-12-01", "2026-12-23")
        d = get("day=2026-12-24")
        assert (d["turns"], d["before"], d["after"]) == ([], "2026-12-23", "")
        assert get("day=../../x")["turns"] == [] and len(get("limit=300")["turns"]) == 3
    finally:
        a.server.stop()
        a.mouth.shutdown()
