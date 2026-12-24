"""How much of the Claude plan is used: heard with every reply, said once when it's nearly gone."""
import asyncio
import time
import types
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from chronos import plan, watch
from chronos.brain import Brain
from chronos.config import DEFAULTS
from test_flow import until
from test_heads_up import _go, app, heads_ups, world  # noqa: F401

TZ = ZoneInfo("America/Denver")
NOW = datetime(2026, 12, 23, 14, 0, tzinfo=TZ)


def event(five=.14, week=.97, *, paid="rejected", at=None):
    """What Claude Code really sent on 23 December 2026 (its numbers changed)."""
    at = at or time.time()
    w = {"five_hour": {"utilization": five, "resetsAt": int(at + 3 * 3600), "status": "allowed"},
         "seven_day": {"utilization": week, "resetsAt": int(at + 40 * 3600), "status": "allowed_warning", "surpassedThreshold": .75}}
    return types.SimpleNamespace(status="allowed_warning", rate_limit_type="seven_day", utilization=week, resets_at=w["seven_day"]["resetsAt"],
                                 raw={"status": "allowed_warning", "overageStatus": paid, "unifiedWindows": w})


def test_both_limits_are_read():
    plan.note(event())
    assert {k: v["used"] for k, v in plan.now_used().items()} == {"five_hour": .14, "seven_day": .97}
    plan.note(event(five=.2))
    assert plan.now_used()["five_hour"]["used"] == .2


@pytest.mark.parametrize("info", [
    None, types.SimpleNamespace(), types.SimpleNamespace(raw=None, rate_limit_type=None),
    types.SimpleNamespace(raw={"unifiedWindows": {"seven_day": None, "five_hour": {"utilization": "?", "resetsAt": 5}, "new": {}}}),
    types.SimpleNamespace(status="rejected", resets_at=1234567890)])
def test_less_than_expected_is_nothing(info):
    plan.note(info)
    assert plan.now_used() == {} and plan.nearly_out(NOW) == []


def test_older_versions_name_only_one():
    plan.note(types.SimpleNamespace(raw={}, rate_limit_type="five_hour", utilization=.5, resets_at=time.time() + 99))
    assert list(plan.now_used()) == ["five_hour"]


def test_it_is_worth_a_word_from_ninety_percent():
    at = time.time()
    now = datetime.fromtimestamp(at, TZ)
    plan.note(event(week=.89, at=at))
    assert plan.nearly_out(now) == []
    plan.note(event(week=.912, at=at))
    t, = plan.nearly_out(now)
    assert t.topic == "plan" and "91 percent of your Claude plan for this week" in t.text and "not answer" in t.text
    plan.note(event(week=.95, paid="allowed", at=at))
    assert plan.nearly_out(now)[0].key == t.key and "extra cost" in plan.nearly_out(now)[0].text
    plan.note(event(five=.99, week=.1, at=at - 2.8 * 3600))                    # it starts again in 12 minutes
    assert plan.nearly_out(now) == []
    plan.note(event(at=at - 41 * 3600))                                        # last week's says nothing about this one
    assert plan.now_used() == {}


def test_said_once_a_week_and_never_when_its_over(tmp_path):
    heads = watch.Heads(tmp_path / "w.json")
    now = datetime.fromtimestamp(time.time(), TZ).replace(hour=14) + timedelta(days=1)       # whatever time it is now
    at = now.timestamp()
    plan.note(event(at=at))
    bad = plan.nearly_out(now)
    assert len(heads.pc(bad, set(), at)) == 1 and heads.pc(bad, set(), at + 60) == []
    batch, via = heads.ready(now, where="pc", can_notify=True)
    assert via == "pc" and [n["topic"] for n in batch] == ["plan"]
    assert heads.ready(now, where="away", can_notify=True)[0] == []            # not worth a notification while you're out
    assert heads.ready(now + timedelta(hours=42), where="pc", can_notify=True)[0] == []
    heads.set(muted=["plan"])
    assert heads.ready(now, where="pc", can_notify=True)[0] == []


def test_chronos_brings_it_up_and_health_shows_it(world):
    plan.note(event())

    async def scenario():
        await until(lambda: heads_ups(world))
        assert "97 percent of your Claude plan" in heads_ups(world)[0]
        assert world.server.api._health()["plan"]["this week"]["used"] == .97
    _go(world, scenario)


def test_every_session_counts(tmp_path):
    """A routine at night uses the same plan as the conversation."""
    brain = Brain({**DEFAULTS, "vault_dir": str(tmp_path)}, side={"label": "a routine"})

    class Client:
        async def query(self, text): pass

        async def receive_response(self):
            yield type("RateLimitEvent", (), {"rate_limit_info": event()})()
            yield type("ResultMessage", (), {"session_id": "", "is_error": False})()
    brain._client = Client()

    async def go():
        return [k async for k, _ in brain.ask("hi")]
    assert asyncio.run(go()) == ["done"] and plan.now_used()["seven_day"]["used"] == .97
