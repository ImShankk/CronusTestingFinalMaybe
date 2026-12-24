"""Going round in circles is noticed, and doing something useful isn't
mistaken for it."""
import asyncio

import pytest
from test_flow import chronos, until       # noqa: F401 (chronos is a fixture)

from chronos import activity, brain, config, gate
from chronos.loops import Loops

C = "mcp__chronos__"


def go(loops, tool, ti, result="ok", failed=False):
    why = loops.before(tool, ti)
    if not why:
        loops.after(tool, ti, result, failed)
    return why


def test_the_same_thing_with_the_same_result_stops_after_three():
    n = Loops()
    assert [bool(go(n, "Bash", {"command": "ping nas"}, "no reply")) for _ in range(5)] == [False, False, False, True, True]
    assert "exactly this 3 times" in go(n, "Bash", {"command": "ping nas"})
    assert not go(n, "Bash", {"command": "ping router"})                 # something else may be tried
    n.fresh()
    assert not go(n, "Bash", {"command": "ping nas"})                    # and you've said something new


def test_looking_gets_longer_and_waiting_for_ever():
    n = Loops()
    assert [bool(go(n, C + "read_window", {"window": "x"}, "same")) for _ in range(7)] == [False] * 6 + [True]
    for tool, ti in ((C + "media", {"action": "next"}), ("BashOutput", {"id": 1}), ("Bash", {"command": "sleep 20; check"}),
                     (C + "mark_step", {"done": 1})):
        assert not any(go(n, tool, ti, "same") for _ in range(30)), tool


def test_getting_somewhere_starts_the_count_again():
    n = Loops()
    for i in range(12):                                                  # change the code, run the tests, still red
        assert not go(n, "Edit", {"new_string": f"try {i}"}) and not go(n, "Bash", {"command": "pytest"}, "1 failed")
    n = Loops()
    for i in range(12):                                                  # Next, and the picture shows another page
        assert not go(n, C + "click", {"x": 5, "y": 5, "target": "Next"}, "Clicked.")
        assert not go(n, C + "look_at_screen", {}, f"page {i}")
    n = Loops()
    stopped = [bool(go(n, C + "click", {"x": 5, "y": 5, "target": "Next"}, "Clicked.")) or bool(go(n, C + "look_at_screen", {}, "page 1"))
               for _ in range(6)]
    assert stopped == [False] * 3 + [True] * 3                           # ...or it's the same page every time


def test_three_ways_of_pressing_one_button_are_one():
    n = Loops()
    press = lambda i: {"window": "Form", "steps": [{"item": 4, "name": "Public", "do": "press"}, {"item": 5 + i, "name": "Save"}]}
    same = "Pressed \u201cPublic\u201d. Nothing in the window looks different, so check whether it worked."
    assert [bool(go(n, C + "use_window", press(i), same)) for i in range(5)] == [False] * 3 + [True] * 2
    assert "tries at \u201cpublic\u201d" in go(n, C + "use_window", press(9))
    assert not go(n, C + "read_window", {"window": "Form"}, "[1] button \u201cOpen\u201d")
    assert not go(n, C + "use_window", {"window": "Form", "steps": [{"item": 1, "name": "Open", "do": "press"}]}, "What's different now")
    assert not go(n, C + "use_window", press(3), same)                   # something opened, so it may work now


def test_calls_that_never_run_count_too():
    n = Loops()                                                          # refused each time by the gate: no result ever comes
    assert [bool(n.before(C + "open_app", {"name": "x"})) for _ in range(5)] == [False] * 3 + [True] * 2


@pytest.mark.parametrize("said, plain", [("no", True), ("No thanks.", True), ("don't do it", True), (False, True), ("leave it", True),
                                         ("no, use the other one", False), ("hmm, yes, that one", False), (True, False),
                                         ("wait", False), ("no thanks to you, yes", False)])
def test_a_plain_no(said, plain):
    assert gate.plain_no(said) is plain


def test_a_session_stops_itself_and_says_why(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(activity, "record", lambda kind, **k: seen.append((kind, k)))
    b = brain.Brain({**config.DEFAULTS, "vault_dir": str(tmp_path)})
    call = {"tool_name": "Bash", "tool_input": {"command": "ping nas"}, "tool_response": "no reply", "hook_event_name": "PostToolUse"}

    async def scene():
        out = []
        for i in range(4):
            out.append(await b._route(call, f"t{i}", None))
            await b._ran(call, f"t{i}", None)
        return out
    out = [o["hookSpecificOutput"] for o in asyncio.run(scene())]
    assert [o["permissionDecision"] for o in out] == ["ask"] * 3 + ["deny"] and "won't help" in out[3]["permissionDecisionReason"]
    stop = [k for kind, k in seen if kind == "permission"]
    assert len(stop) == 1 and stop[0]["by"] == "loop" and stop[0]["decision"] == "refused" and stop[0]["what"]
    assert gate.describe(C + "list_reminders", {})[0] == "list reminders"


def test_what_youve_said_no_to_isnt_asked_again(chronos):                # noqa: F811
    app = chronos
    app.brain.loops = Loops()
    ti = {"command": "Remove-Item C:\\x\\y.txt"}

    async def scene():
        app.loop = asyncio.get_running_loop()
        for answer, stays in ((False, True), ("not that one, the other file", False)):
            app.brain.loops.fresh()
            job = asyncio.create_task(app._gate("Bash", ti, None))
            await until(lambda: app.pending)
            app.pending["fut"].set_result(answer)
            assert "Not approved" in (await job).message
            assert bool(app.brain.loops.before("Bash", ti)) is stays
    asyncio.run(scene())
    app.mouth.shutdown()
