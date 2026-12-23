"""Memory you control, in the running app: forgetting by voice and by click,
the permission rules around it, and what's recorded about where facts came
from."""
import asyncio
import time

import numpy as np
import pytest

from chronos import activity, approvals, brain, forget, gate, history, log, meaning, memory, review, risk, tasks, tools
from chronos.api import ApiError
from chronos.config import DEFAULTS, ROOT

from test_flow import captions, until
from test_forget import everywhere, session
from test_tasks import _go, app                  # noqa: F401  (the running app, with a pretend Claude)

FORGET, FIND, BACK = (f"mcp__chronos__{n}" for n in ("forget", "find_to_forget", "put_back_forgotten"))


def text(result):
    return result["content"][0]["text"]


def call(t, **args):
    return asyncio.run(t.handler(args))


@pytest.fixture
def world(app, tmp_path, monkeypatch):
    from chronos import app as app_mod
    from chronos.reminders import ReminderStore
    from chronos.routines import RoutineStore
    monkeypatch.setattr(app_mod, "MEMORY_S", .1)
    monkeypatch.setattr(tools, "STORE", ReminderStore(tmp_path / "reminders.json"))
    monkeypatch.setattr(tools, "ROUTINES", RoutineStore(tmp_path / "routines.json"))
    v = tmp_path / "vault"
    v.mkdir()
    (v / "Friends.md").write_text("# Friends\n\n- Zebedee climbs on Fridays\n- Ana bakes\n")
    monkeypatch.setitem(tools.CFG, "vault_dir", str(v))
    app.vault = v
    app.fresh = 0

    async def restart(fresh=False):
        app.fresh += fresh
    app.brain.restart = restart
    app.brain.session_id = "live"
    return app


def forgetful(app, about):
    """A pretend Claude that finds, then forgets, through the real gate."""
    async def ask(said):
        app.brain.asked.append(said)
        if "forget" in said:
            yield "tool", FIND
            await tools.find_to_forget.handler({"about": about})
            f = max(forget._finds)
            yield "tool", FORGET
            r = await app._gate(FORGET, {"find": f}, None)
            app.brain.decisions.append(r)
            if r.behavior == "allow":
                await tools.forget_things.handler({"find": f})
                yield "say", "That's gone, nothing about Zebedee is left."
            else:
                yield "say", "Okay, I'll keep it."
        else:
            yield "say", "Hello there."
        yield "done", None
    app.brain.ask = ask


# ---- by voice ---------------------------------------------------------------------------------

@pytest.mark.parametrize("over", [False, True])
def test_forgetting_by_voice_asks_shows_and_leaves_no_trace(world, tmp_path, over):
    """`over`: you talk over "nothing about Zebedee is left". What you cut off isn't passed on either."""
    forgetful(world, "Zebedee")
    live = session(tmp_path, "live", "sdk-py", "forget everything about zebedee", time.time())

    async def scenario():
        world._from_thread("typed", "what's up with Zebedee")
        await until(lambda: len(world.brain.asked) == 1 and world._quiet())
        world._from_thread("typed", "forget everything about Zebedee")
        await until(lambda: world.pending)
        q = world.pending
        assert q["tier"] == "high" and "Zebedee climbs on Fridays" in q["detail"] and "what's up with Zebedee" in q["detail"]
        assert world.vault.joinpath("Friends.md").read_text().count("Zebedee") == 1       # nothing's gone yet
        if over:
            await until(lambda: not world.mouth.speaking)
            world.mouth.engine.synth = lambda text: iter([np.full(24000 * 3, .05, np.float32)])
        world._from_thread("typed", "yes")
        await until(lambda: world.fresh and not world.forgot)                              # the conversation starts afresh
        await until(lambda: not live.exists())
        if over:
            await until(lambda: any("is left" in c for c in captions(world)))
        else:
            await until(lambda: not world.mouth.speaking)
        assert world.mouth.speaking == over
        world._from_thread("typed", "hello again")
        await until(lambda: len(world.brain.asked) == 3 and world._quiet())
        assert "forgotten because they asked" in world.brain.asked[-1] and "Zebedee" not in world.brain.asked[-1]
        await asyncio.sleep(.3)
    _go(world, scenario)
    assert world.fresh == 1
    assert world.vault.joinpath("Friends.md").read_text() == "# Friends\n\n- Ana bakes\n"
    assert [t["you"] for _, t in history.every()] == ["(You asked me to forget something.)", "hello again"]
    log._file.flush()
    left = [p for p in tmp_path.rglob("*") if p.is_file() and p.name != "test.log" and "forgotten" not in p.parts
            and b"ebedee" in p.read_bytes()]
    assert not left                                          # (test.log stands in for the log; the real one is cleaned in place)
    e = [e for e in activity.recent(100) if e["kind"] == "permission" and e["tool"] == FORGET]
    assert e and e[-1]["decision"] == "approved" and e[-1]["what"] == forget.GONE
    assert [e["what"] for e in activity.recent(100) if e.get("event") == "forgot"] == ["1 thing in your notes and 1 thing we said"]


def test_no_means_nothing_happens(world):
    forgetful(world, "Zebedee")

    async def scenario():
        world._from_thread("typed", "forget everything about Zebedee")
        await until(lambda: world.pending)
        world._from_thread("typed", "no")
        await until(lambda: world._quiet() and world.brain.decisions)
        await asyncio.sleep(.2)
    _go(world, scenario)
    assert world.brain.decisions[-1].behavior == "deny" and world.fresh == 0
    assert "Zebedee" in world.vault.joinpath("Friends.md").read_text() and not forget.recent()
    assert history.recent(1)[0]["you"] == "forget everything about Zebedee"


# ---- by click --------------------------------------------------------------------------------------

def test_forgetting_in_the_app(world, tmp_path):
    api = world.server.api
    world.tasks.store.add(tasks.Task(0, "Zebedee's present", "", status="done", finished=time.time(), delivered=True))
    world.store.add("ring Zebedee", world.now().replace(year=world.now().year + 1), None, now=world.now())
    other = session(tmp_path, "live", "sdk-py", "nothing alike", time.time() - 9 * 86400)

    async def scenario():
        got = api.get("/api/memory/find", {"about": "zebedee"})
        assert [(t["i"], t["kind"], t["sure"]) for t in got["things"]] == [(1, "lines", True), (2, "task", True)]
        assert got["also"] == ["the reminder \u201cring Zebedee\u201d"]
        done = api.post("/api/memory/forget", {"find": got["find"], "items": [1]})
        assert done["said"] == "Forgotten: 1 thing in your notes."
        await until(lambda: not world.forgot)
        await asyncio.sleep(.2)
        assert world.fresh == 0 and other.exists()                       # this conversation knew nothing of it: it carries on
        [r] = api.get("/api/memory/forgotten", {})["forgotten"]
        assert r["first"] == "Zebedee climbs on Fridays"
        api.post("/api/memory/forgotten/back", {"id": r["id"]})
        assert "Zebedee" in world.vault.joinpath("Friends.md").read_text()
        with pytest.raises(ApiError):
            api.post("/api/memory/forgotten/erase", {"id": r["id"]})
        with pytest.raises(ApiError):
            api.get("/api/memory/find", {"about": ""})
        with pytest.raises(ApiError):
            api.post("/api/memory/forget", {"kind": "note", "ref": "../../etc/passwd.md"})
        api.post("/api/memory/forget", {"kind": "note", "ref": "Friends.md"})
        assert not world.vault.joinpath("Friends.md").exists()
        await until(lambda: not world.forgot)
    _go(world, scenario)


def test_one_turn_from_the_conversation_page(world, tmp_path):
    async def scenario():
        for n, said in enumerate(("hello there", "and again"), 1):
            world._from_thread("typed", said)
            await until(lambda: len(list(history.every())) == n and world._quiet())
        t = history.recent(5)[0]
        world.server.api.post("/api/memory/forget", {"kind": "turn", "t": t["t"]})
        await until(lambda: not world.forgot)
    _go(world, scenario)
    assert [t["you"] for t in history.recent(5)] == ["and again"]


def test_review_and_confirm_in_the_app(world):
    api, note = world.server.api, world.vault / "Work.md"
    note.write_text("- Wants to be a chef (unconfirmed)\n- Covering for Ana (until 2020-01-05)\n")
    got = api.get("/api/memory/review", {})
    assert len(got["unsure"]) == len(got["over"]) == 1
    api.post("/api/memory/confirm", {"note": "Work.md", "text": got["unsure"][0]["text"], "what": "unsure"})
    assert note.read_text().startswith("- Wants to be a chef\n")
    for bad in ({"note": "Work.md", "text": "- nope", "what": "unsure"}, {"note": "../x.md", "text": "a", "what": "over"},
                {"note": "Work.md", "text": "a", "what": "everything"}):
        with pytest.raises(ApiError):
            api.post("/api/memory/confirm", bad)


def test_one_approval_can_be_taken_back(world):
    world.approvals.add("read:claude_ai_Gmail"), world.approvals.add("cmd:git status")
    api = world.server.api
    assert {a["what"] for a in api.get("/api/approvals", {})["approvals"]} == {"reading Gmail", "running git status"}
    api.post("/api/approvals/drop", {"key": "cmd:git status"})
    assert world.approvals.has("read:claude_ai_Gmail") and not world.approvals.has("cmd:git status")
    with pytest.raises(ApiError):
        api.post("/api/approvals/drop", {"key": "cmd:git status"})


def test_history_settings_cant_be_set_too_short(world):
    api = world.server.api
    for v in (5, 29, -1):
        with pytest.raises(ApiError):
            api.post("/api/settings", {"key": "keep_history_days", "value": v})
    assert api.post("/api/settings", {"key": "keep_history_days", "value": 30})["applied"] == "live"
    assert DEFAULTS["keep_history_days"] == 0                # out of the box, nothing expires


# ---- in the background -------------------------------------------------------------------------------

def test_the_model_is_fetched_once_and_failure_is_only_a_note_in_the_log(world, monkeypatch):
    tries = []

    def fetch(self, timeout=0):
        tries.append(1)
        raise meaning.MeaningError("the search model couldn't be downloaded (OSError)")
    monkeypatch.setattr(meaning.Meaning, "fetch", fetch)

    async def scenario():
        await until(lambda: tries)
        await asyncio.sleep(.5)
        world._from_thread("typed", "hello")
        await until(lambda: any("Third thought." in c for c in captions(world)))
    _go(world, scenario)
    assert len(tries) == 1


def test_switched_off_it_isnt_fetched(world, monkeypatch):
    monkeypatch.setattr(meaning.Meaning, "fetch", lambda self: pytest.fail("fetched"))
    world.cfg["search_by_meaning"] = False
    world._memory_tick()


# ---- who may ------------------------------------------------------------------------------------------

def judge(name, ti=None):
    return risk.classify(f"mcp__chronos__{name}", ti or {}, vault_dir="v")


def test_forgetting_is_always_asked_and_never_remembered():
    for name in ("forget", "put_back_forgotten"):
        r = judge(name, {"find": 1})
        assert r.tier == "high" and approvals.kind(f"mcp__chronos__{name}", {}, r) is None
        assert risk.decide(r, auto=True) == "ask" and risk.decide(r, auto=True, background=True) == "deny"
    assert judge("find_to_forget").tier == judge("review_memory").tier == "low"


def test_tasks_and_routines_cant_forget():
    for name in ("forget", "put_back_forgotten", "find_to_forget"):
        r = judge(name)
        assert tasks.judge(f"mcp__chronos__{name}", r, needs=list(tasks.NEEDS), outside=False, auto=True, remembered=True,
                           approved=True, at_pc=True)[0] == "deny"
        tool = f"mcp__chronos__{name}"
        assert tool not in tools.names(tools.ROUTINE_TOOLS) and tool not in tools.names(tools.TASK_TOOLS)
    assert "mcp__chronos__review_memory" in tools.names(tools.TASK_SAFE)


def test_what_was_forgotten_cant_be_read_back():
    kept = str(ROOT / "state" / "forgotten")
    for tool, ti in (("Read", {"file_path": f"{kept}/1.json"}), ("Grep", {"pattern": "x", "path": kept}),
                     ("Grep", {"pattern": "x", "path": str(ROOT / "state")}),
                     ("Grep", {"pattern": "x", "path": str(ROOT / "state"), "glob": "17*"}),
                     ("Bash", {"command": f"cat {kept}/1.json"}), ("PowerShell", {"command": f"Get-Content {kept}/1.json"})):
        assert risk.classify(tool, ti, vault_dir="v").tier == "high", (tool, ti)
    assert risk.classify("Grep", {"pattern": "x", "path": str(ROOT / "state"), "glob": "*.jsonl"}, vault_dir="v").tier == "low"


def test_a_question_that_cant_work_isnt_asked():
    assert "no such list" in gate.refusal(FORGET, {"find": 12}) and gate.refusal(FORGET, {})
    assert "nothing was forgotten" in gate.refusal(BACK, {})


def test_the_question_says_what_goes_but_not_what_came_back(world):
    f = forget.find(memory.index_for(world.vault), "Zebedee")
    said, shown = gate.describe(FORGET, {"find": f.id})
    assert said == "forget 1 thing in your notes about \u201cZebedee\u201d" and "climbs on Fridays" in shown
    forget.forget(memory.index_for(world.vault), {"find": f.id})
    said, shown = gate.describe(BACK, {})
    assert said == "put back what I last forgot (one thing)" and "ebedee" not in said + shown
    assert "Put back: 1 thing" in text(call(tools.put_back_forgotten))
    assert "Zebedee" in world.vault.joinpath("Friends.md").read_text()


def test_the_words_arent_logged_when_looking():
    assert activity.summarize(FIND, {"about": "Zebedee"}) == activity.summarize(FORGET, {"find": 1}) == ""


def test_the_tools_say_what_they_did(world, tmp_path):
    history.record("Zebedee rang", "Noted.")
    out = text(call(tools.find_to_forget, about="Zebedee"))
    assert "[1] Friends: Zebedee climbs on Fridays" in out and "[2]" in out and "Nothing has been deleted" in out
    assert "[1]" in text(call(tools.find_to_forget, **{"from": "2020-01-01T00:00", "about": "Zebedee"}))
    assert call(tools.find_to_forget, **{"from": "last tuesday-ish"})["is_error"]
    assert call(tools.find_to_forget)["is_error"] and call(tools.forget_things, find=99)["is_error"]
    assert "Nothing's unconfirmed" in text(call(tools.review_memory))


# ---- where it came from ----------------------------------------------------------------------------------

def test_the_brain_notes_what_it_writes_and_what_it_had_just_read(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    b = brain.Brain({"model": "m", "vault_dir": str(vault)})
    note = vault / "Bank.md"

    async def use(i, tool, ti, write=None):
        data = {"tool_name": tool, "tool_input": ti, "hook_event_name": "PreToolUse"}
        await b._route(data, i, None)
        if write is not None:
            note.write_text(write)
        await b._ran(dict(data, hook_event_name="PostToolUse"), i, None)

    async def scenario():
        await use("1", "Write", {"file_path": str(note)}, "- Uses the local branch\n")
        await use("2", "mcp__claude_ai_Gmail__get_thread", {})
        await use("3", "Edit", {"file_path": str(note)}, "- Uses the local branch\n- Moved to a new account\n")
        b._outside = ""                                                  # the next turn
        await use("4", "Edit", {"file_path": str(note)}, note.read_text() + "- Prefers paper\n")
        b.doing = "checkpoint"                                           # sums up the whole conversation, emails and all
        await use("5", "Edit", {"file_path": str(note)}, note.read_text() + "- Was charged twice\n")
    asyncio.run(scenario())
    got = {i["text"]: (i["by"], i["outside"]) for i in review.look(vault)["learned"]}
    assert got == {"- Uses the local branch": ("conversation", ""), "- Moved to a new account": ("conversation", "your email"),
                   "- Prefers paper": ("conversation", ""), "- Was charged twice": ("checkpoint", "your email")}


def test_everywhere_really_looks_everywhere(tmp_path):
    (tmp_path / "a").write_bytes(b"\x00Hidden Words\x00")
    assert "hidden words" in everywhere(tmp_path)
