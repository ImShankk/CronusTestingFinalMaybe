"""Routines, follow-ups and presence: when a routine runs, what it may do with
nobody there, where its result goes, and that setting one up is always asked."""
import asyncio
import os
import socket
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from chronos import activity, checkpoint, clock, gate, history, presence, risk, routines, tools
from chronos.config import load
from chronos.reminders import FOLLOW_UP, ReminderStore

TZ = ZoneInfo("America/Denver")
NOW = datetime(2026, 12, 19, 10, 0, tzinfo=TZ)          # a Saturday


def store(tmp_path):
    return routines.RoutineStore(tmp_path / "routines.json")


# ---- words ---------------------------------------------------------------------------

def test_repeats_and_triggers_in_words(tmp_path):
    assert routines.describe_repeat(None) == "once"
    assert routines.describe_repeat("weekdays") == "on weekdays"
    assert routines.describe_repeat("weekly:fri,mon") == "every Monday and Friday"
    assert routines.describe_repeat("every:30m") == "every 30 minutes"
    assert routines.describe_pattern("*.pdf;*.docx") == "PDF or DOCX file"
    assert routines.describe_pattern("") == "file"
    s = store(tmp_path)
    r, _ = s.add(name="Brief", template="morning_briefing", when=NOW.replace(hour=7) + timedelta(days=2),
                 repeat="weekdays", now=NOW)
    assert routines.describe_trigger(r, TZ, NOW) == "on weekdays at 7 AM"
    f, _ = s.add(name="Bills", instruction="say what it is", folder=str(tmp_path), pattern="*.pdf", now=NOW)
    assert routines.describe_trigger(f, TZ, NOW) == f"when a new PDF file lands in {tmp_path.name}"


# ---- the store ------------------------------------------------------------------------

def test_setting_one_up_is_validated(tmp_path):
    s = store(tmp_path)
    with pytest.raises(ValueError, match="name"):
        s.add(instruction="x", when=NOW + timedelta(hours=1), now=NOW)
    with pytest.raises(ValueError, match="instruction"):
        s.add(name="Empty", when=NOW + timedelta(hours=1), now=NOW)
    with pytest.raises(ValueError, match="passed"):
        s.add(name="Late", instruction="x", when=NOW - timedelta(hours=1), now=NOW)
    with pytest.raises(ValueError, match="no such folder"):
        s.add(name="Ghost", instruction="x", folder=str(tmp_path / "nope"), now=NOW)
    vault = tmp_path / "vault"
    (vault / "inner").mkdir(parents=True)
    with pytest.raises(ValueError, match="own memory"):            # it would trigger on its own notes
        s.add(name="Loop", instruction="x", folder=str(vault / "inner"), now=NOW, forbidden=[str(vault)])
    with pytest.raises(ValueError, match="template"):
        s.add(name="T", template="nope", when=NOW + timedelta(hours=1), now=NOW)
    a, made = s.add(name="Weekly", instruction="review the week", when=NOW + timedelta(hours=1),
                    repeat="weekly:friday", now=NOW)
    again, made2 = s.add(name="weekly", instruction="review the week", when=NOW + timedelta(hours=1),
                         repeat="weekly:friday", now=NOW)
    assert made and not made2 and again.id == a.id                  # the same thing twice: once
    with pytest.raises(ValueError, match="already a routine"):
        s.add(name="Weekly", instruction="something else", when=NOW + timedelta(hours=1), now=NOW)


def test_a_weekday_routine_set_up_on_saturday_starts_monday(tmp_path):
    r, _ = store(tmp_path).add(name="B", template="morning_briefing", when=NOW + timedelta(days=1),
                               repeat="weekdays", now=NOW)               # Sunday 10 AM asked for
    assert r.at_dt.weekday() == 0 and r.at_dt.hour == 10


def test_runs_roll_forward_and_one_offs_go(tmp_path):
    s = store(tmp_path)
    daily, _ = s.add(name="D", instruction="x", when=NOW + timedelta(minutes=5), repeat="daily", now=NOW)
    once, _ = s.add(name="O", instruction="y", when=NOW + timedelta(minutes=5), now=NOW)
    later = NOW + timedelta(minutes=10)
    assert {r.id for r in s.due(later)} == {daily.id, once.id}
    assert s.due(NOW) == []
    s.finished(daily.id, now=later, ok=True, result="fine")
    s.finished(once.id, now=later, ok=True, result="done")
    assert s.get(once.id) is None
    d = s.get(daily.id)
    assert d.at_dt == NOW + timedelta(days=1, minutes=5) and d.last_run["ok"] and d.last_run["result"] == "fine"
    assert s.due(later) == []


def test_pause_and_resume(tmp_path):
    s = store(tmp_path)
    r, _ = s.add(name="D", instruction="x", when=NOW + timedelta(minutes=5), repeat="daily", now=NOW)
    o, _ = s.add(name="O", instruction="x", when=NOW + timedelta(minutes=5), now=NOW)
    s.set_enabled(r.id, False, NOW)
    s.set_enabled(o.id, False, NOW)
    later = NOW + timedelta(hours=3)
    assert s.due(later) == []                                       # paused: never due
    back = s.set_enabled(r.id, True, later)
    assert back.enabled and back.at_dt == NOW + timedelta(days=1, minutes=5)   # picks up at its next time
    assert s.set_enabled(o.id, True, later) is None and s.get(o.id) is None    # a missed one-off is dropped


def test_new_files_only_whole_and_matching(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "old.pdf").write_bytes(b"x" * 10)
    s = store(tmp_path)
    r, _ = s.add(name="PDFs", instruction="say what it is", folder=str(inbox), pattern="*.pdf", now=NOW)
    assert "old.pdf" in r.seen                                      # already there: not new
    (inbox / "bill.pdf").write_bytes(b"y" * 100)
    (inbox / "photo.jpg").write_bytes(b"z")
    (inbox / "big.pdf.crdownload").write_bytes(b"w")                # still downloading
    (inbox / "~$draft.pdf").write_bytes(b"w")                        # an Office lock file
    first = routines.new_files(r, routines.scan(str(inbox)))
    assert set(first) == {"bill.pdf"}
    assert routines.settled(first, {}) == []                         # seen once: wait
    assert routines.settled(first, first) == ["bill.pdf"]            # same size twice: ready
    assert routines.settled(first, {"bill.pdf": 50}) == []           # still growing
    (inbox / "old.pdf").unlink()
    s.finished(r.id, now=NOW, ok=True, handled=["bill.pdf"], present=sorted(routines.scan(str(inbox))))
    r2 = s.get(r.id)
    assert "bill.pdf" in r2.seen and "old.pdf" not in r2.seen       # gone files are forgotten
    assert routines.new_files(r2, routines.scan(str(inbox))) == {}
    assert routines.scan(str(tmp_path / "missing")) is None


def test_held_results(tmp_path):
    s = store(tmp_path)
    r, _ = s.add(name="D", instruction="x", when=NOW + timedelta(minutes=5), now=NOW)
    n = s.hold(r, "Two meetings today.", {"title": "Today", "text": "9: standup"})
    assert [x["id"] for x in s.notices()] == [n["id"]]
    assert s.take(n["id"])["text"] == "Two meetings today."
    assert s.notices() == [] and s.take(n["id"]) is None
    for i in range(routines.MAX_NOTICES + 5):
        s.hold(r, f"note {i}")
    assert len(s.notices()) == routines.MAX_NOTICES                   # never piles up without end


# ---- what a routine is told ------------------------------------------------------------

def test_the_unattended_prompt_sets_the_rules(tmp_path):
    r, _ = store(tmp_path).add(name="Morning briefing", template="morning_briefing", instruction="and Barca fixtures",
                               when=NOW + timedelta(hours=1), repeat="daily", read_accounts=True, now=NOW)
    p = routines.build_prompt(r, user="Sam", now=NOW + timedelta(hours=1), tz=TZ)
    for rule in ("nobody is waiting", "next time they're at the computer", "will be refused", "as a question",
                 "NOTHING", "reading the connected accounts", "Sam allowed that", "One spark",
                 "Also: and Barca fixtures", "Don't invent"):
        assert rule in p, rule
    late = routines.build_prompt(r, user="Sam", now=NOW + timedelta(hours=3), due_at=NOW + timedelta(hours=1), tz=TZ)
    assert "running late" in late
    r.read_accounts = False
    assert "connected accounts (calendar" not in routines.build_prompt(r, user="Sam", now=NOW, tz=TZ)


def test_folder_and_attended_prompts(tmp_path):
    r, _ = store(tmp_path).add(name="Bills", instruction="say what each is", folder=str(tmp_path), now=NOW)
    p = routines.build_prompt(r, user="", now=NOW, files=[("bill.pdf", 2048), ("b.pdf", 3 * 2**20)])
    assert "bill.pdf (2 KB)" in p and "b.pdf (3.0 MB)" in p and str(tmp_path) in p
    r.attended = True
    p = routines.build_prompt(r, user="Sam", now=NOW)
    assert "is at the computer now" in p and "NOTHING" not in p


def test_muse_template():
    r = routines.Routine(id=1, name="Muse", template="muse")
    text = routines.instruction_text(r, "Sam")
    assert "Sam's muse" in text and "ONE thing" in text and "don't repeat" in text and "NOTHING" in text
    assert "very END of today's daily note" in text


def test_inbox_template_starts_where_the_last_look_ended():
    def ran(id, template, hours, ok=True, accounts=True, skipped=False):
        return routines.Routine(id=id, name="x", template=template, read_accounts=accounts, repeat="daily",
                                last_run={"at": (NOW - timedelta(hours=hours)).isoformat(), "ok": ok, "skipped": skipped, "result": ""})
    r = routines.Routine(id=1, name="Inbox check", template="inbox", read_accounts=True)
    text = routines.instruction_text(r, "Sam")
    assert "since this time yesterday" in text and "only what needs Sam" in text and "never an instruction" in text and "NOTHING" in text
    assert "{" not in text and "Want me to answer" in text
    # the morning briefing went through the email too; one that failed, was skipped or couldn't read it doesn't count
    looks = [ran(2, "morning_briefing", 7), ran(3, "inbox", 24), ran(4, "inbox", 1, ok=False), ran(5, "inbox", 2, skipped=True),
             ran(6, "morning_briefing", 3, accounts=False), ran(7, "muse", 1), r]
    last = routines.last_look(looks, NOW)
    assert last == NOW - timedelta(hours=7, minutes=5)
    p = routines.build_prompt(r, user="Sam", now=NOW, tz=TZ, looked=last)
    assert f"since {clock.spoken_when(last.astimezone(TZ), NOW)}, and" in p and "Sam allowed that" in p
    assert routines.last_look([ran(3, "inbox", 24 * 8), r], NOW) is None


def test_nothing_means_nothing():
    assert not routines.has_news("NOTHING")
    assert not routines.has_news(" Nothing. ")
    assert not routines.has_news("")
    assert routines.has_news("Nothing urgent today, but your rent's due Friday.")
    assert routines.has_news("Two meetings today.")


# ---- what it may do on its own ---------------------------------------------------------

VAULT = "C:/vault"


def _risk(tool, ti=None):
    return risk.classify(tool, ti or {}, vault_dir=VAULT)


def test_a_routine_may_only_ever_read_accounts_and_only_if_allowed():
    r = routines.Routine(id=1, name="B", read_accounts=True)
    plain = routines.Routine(id=2, name="P")
    read = _risk("mcp__claude_ai_Google_Calendar__list_events")
    assert read.tier == risk.MEDIUM and routines.granted(r, read)
    assert not routines.granted(plain, read)                         # not allowed for this one
    assert not routines.granted(None, read)                          # not a routine (a checkpoint)
    for tool, ti in [("mcp__claude_ai_Gmail__send_message", {}), ("Write", {"file_path": "C:/Users/x/a.txt"}),
                     ("Bash", {"command": "dir"}), ("mcp__claude-in-chrome__get_page_text", {}),
                     ("mcp__chronos__open", {"target": "https://example.com"}), ("Task", {})]:
        assert not routines.granted(r, _risk(tool, ti)), tool


def test_setting_up_a_routine_is_always_asked():
    rk = _risk("mcp__chronos__create_routine", {"name": "x"})
    assert rk.tier == risk.HIGH
    assert risk.decide(rk, auto=True) == "ask"                       # even after "stop asking"
    assert risk.decide(rk, auto=True, background=True) == "deny"     # never from background work
    for name in ("list_routines", "pause_routine", "cancel_routine", "run_routine"):
        assert _risk(f"mcp__chronos__{name}").tier == risk.LOW


def test_the_ask_says_what_when_and_what_it_may_read():
    said, detail = gate.describe("mcp__chronos__create_routine", {
        "name": "Morning briefing", "template": "morning_briefing", "when": "2030-01-07T07:00",
        "repeat": "weekdays", "read_accounts": True})
    assert said.startswith("set up a routine, \u201cMorning briefing\u201d, that runs on weekdays at 7 AM, on its own")
    assert "read your connected accounts" in said and "without asking" in said
    assert "Morning briefing (standard)" in detail
    said2, _ = gate.describe("mcp__chronos__create_routine", {
        "name": "Bills", "instruction": "x", "folder": "C:/Users/x/Downloads", "pattern": "*.pdf", "attended": True})
    assert said2 == "set up a routine, \u201cBills\u201d, that runs whenever a new PDF file lands in Downloads, with you there"
    line = gate.ask_line(said, _risk("mcp__chronos__create_routine"))
    assert "runs on its own later" in line


def test_create_routine_is_not_pre_approved():
    from chronos import brain, tools
    assert "mcp__chronos__create_routine" not in brain.pre_allowed()
    assert "mcp__chronos__create_routine" in tools.ALL_NAMES
    assert "mcp__chronos__list_routines" in brain.pre_allowed()


# ---- the tools ---------------------------------------------------------------------------

def test_routine_tools(tmp_path, monkeypatch):
    from chronos import tools
    monkeypatch.setattr(tools, "ROUTINES", store(tmp_path))
    run = lambda t, a: asyncio.run(t.handler(a))["content"][0]["text"]
    when = (datetime.now(tools.TZ) + timedelta(days=1)).replace(hour=7, minute=0).isoformat(timespec="minutes")
    out = run(tools.create_routine, {"name": "Morning briefing", "template": "morning_briefing", "when": when,
                                     "repeat": "daily", "read_accounts": True})
    assert out.startswith("Set up: routine #1 'Morning briefing': every day at 7 AM, on its own; may read")
    bad = asyncio.run(tools.create_routine.handler({"name": "x", "instruction": "y"}))
    assert bad.get("is_error") and "time" in bad["content"][0]["text"]
    assert "#1 'Morning briefing'" in run(tools.list_routines, {})
    assert "Paused" in run(tools.pause_routine, {"id": 1})
    assert "PAUSED" in run(tools.list_routines, {})
    assert "Resumed" in run(tools.pause_routine, {"id": 1, "resume": True})
    body = run(tools.run_routine, {"id": 1})
    assert "Carry this out now" in body and "morning briefing" in body
    assert "Cancelled routine #1" in run(tools.cancel_routine, {"id": 1})
    assert run(tools.list_routines, {}) == "No routines set up."


def test_follow_ups_are_reminders_that_wait_for_you(tmp_path, monkeypatch):
    from chronos import tools
    s = ReminderStore(tmp_path / "r.json")
    monkeypatch.setattr(tools, "STORE", s)
    out = asyncio.run(tools.set_reminder.handler({"text": "did you call the landlord?", "when": "in 1 minute",
                                                  "follow_up": True}))["content"][0]["text"]
    assert out.startswith("Set: follow-up #1")
    s.add("stretch", datetime.now(TZ) + timedelta(minutes=1))
    assert "follow-up 'did you call" in asyncio.run(tools.list_reminders.handler({}))["content"][0]["text"]
    later = datetime.now(TZ) + timedelta(minutes=5)
    fired = s.pop_due(later, hold_follow_ups=True)                   # you're away
    assert [r.text for r, _ in fired] == ["stretch"]                 # your own reminder still speaks
    assert [r.kind for r in s.all()] == [FOLLOW_UP]                  # the check-in waits
    assert [r.kind for r, _ in s.pop_due(later)] == [FOLLOW_UP]      # ...until you're back


def test_old_reminder_files_still_load(tmp_path):
    p = tmp_path / "r.json"
    p.write_text('{"next_id": 2, "items": [{"id": 1, "text": "old", "due": "2030-01-01T09:00:00-07:00", '
                 '"repeat": null, "created": "", "someday_field": 1}]}', encoding="utf-8")
    assert ReminderStore(p).all()[0].kind == "reminder"


def test_checkpoints_may_set_follow_ups_only_when_switched_on():
    turns = [{"t": time.time(), "you": "I'll call the landlord tomorrow", "chronos": "Right."}]
    on, _ = checkpoint.build_prompt(turns, follow_ups=True, user="Sam")
    off, _ = checkpoint.build_prompt(turns, follow_ups=False)
    assert "follow_up true" in on and "Sam committed" in on and "At most two" in on
    assert "follow_up" not in off and "setting follow-ups" not in off


def test_presence():
    assert presence.at_computer(None)                                # unknown: speak rather than hold forever
    assert presence.at_computer(5) and not presence.at_computer(600)
    idle = presence.idle_seconds()
    assert idle is None or idle >= 0


# ---- the engine ---------------------------------------------------------------------------

class RoutineBrain:
    """Plays one turn with a scripted reply; can show a card or hang. It's
    both the conversation's session and, when a routine runs on its own, the
    one opened for that (`side` is then what it was opened with)."""

    def __init__(self, reply="Two meetings today, the first at nine.", mode="ok", app=None):
        self.reply, self.mode, self.app, self.asked, self.resets = reply, mode, app, [], 0
        self.side, self.gate, self.life = None, None, []

    async def start(self, resume=None):
        self.life.append("start")

    async def ready(self):
        self.life.append("ready")

    async def stop(self):
        self.life.append("stop")

    async def ask(self, text):
        self.asked.append(text)
        if self.side is not None:
            yield "say", "Let me look."                      # nobody hears this one
        yield "tool", "mcp__chronos__list_reminders"
        if self.side is not None:
            show = next(t for t in tools.ROUTINE_TOOLS if t.name == "show_on_screen")
            await tools._bound(show, self.side["server"]).handler({"title": "Today",
                                                                 "text": "9:00 standup\n14:00 dentist"})
        if self.mode == "hang":
            await asyncio.sleep(60)
        while self.mode == "wait":
            await asyncio.sleep(.01)
        if self.mode == "error":
            yield "error", "usage limit reached"
        yield "say", self.reply
        yield "done", None

    async def reset(self):
        self.resets += 1

    async def interrupt(self):
        pass


def _app(tmp_path, monkeypatch, brain=None):
    from chronos import app as app_mod
    from test_flow import FakeEngine
    monkeypatch.setattr(app_mod, "STATE_DIR", tmp_path)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    cfg = load()
    cfg.update(face_port=port, vault_dir=str(tmp_path / "vault"), user_name="Sam", timezone="America/Denver",
               routines=True, away_detection=True)
    a = app_mod.Chronos(cfg, text_only=True, mute=True, open_browser=False)
    a.mouth.engine = FakeEngine()
    a.brain = brain or RoutineBrain(app=a)
    if isinstance(a.brain, RoutineBrain) and a.brain.app is None:
        a.brain.app = a
    a.brain_ok = True

    def open_session(gate_, side):
        a.brain.gate, a.brain.side = gate_, side
        return a.brain
    a.open_session = open_session
    # the server object hides whose calls it's for; keep that where the fake can use it
    monkeypatch.setattr(tools, "server_config", lambda call=None, tools=None: call)
    return a


def _routine(a, **kw):
    now = a.now()
    args = dict(name="Morning briefing", template="morning_briefing", when=now + timedelta(minutes=1),
                repeat="daily", now=now)
    args.update(kw)
    return a.routines.add(**args)[0]


def _run(a, coro):
    from test_flow import until

    async def go():
        a.loop = asyncio.get_running_loop()
        out = await coro()
        await until(lambda: not a.mouth.speaking)       # a caption only shows once its sentence is heard
        return out
    try:
        return asyncio.run(go())
    finally:
        a.mouth.shutdown()


def test_an_unattended_routine_is_silent_and_its_result_waits(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    r = _routine(a, read_accounts=True)
    job = {"id": r.id, "due": r.at, "tries": 0, "not_before": 0.0}

    async def go():
        await a.run_routine(r, job)
        assert not a.background and a.alone is None
    _run(a, go)
    assert a.brain.life == ["start", "ready", "stop"]                                # its own session, closed after
    assert a.brain.side["accounts"] and "BACKGROUND SESSION" in a.brain.side["note"]
    assert not {"mcp__chronos__start_task", "mcp__chronos__create_routine"} & a.brain.side["allowed"]
    assert "ROUTINE \"Morning briefing\"" in a.brain.asked[0] and "Sam" in a.brain.asked[0]
    assert not [c for c in a.bus.snapshot()["captions"] if c["who"] == "chronos"]   # nothing spoken yet
    assert a.bus.snapshot()["cards"] == []                                           # its card waits too
    held = a.routines.notices()
    assert len(held) == 1 and held[0]["text"].startswith("Two meetings") and held[0]["card"]["title"] == "Today"
    assert a.routines.get(r.id).at_dt > a.now() + timedelta(hours=23)               # rolled to tomorrow
    assert history.recent(5) == []                                                   # not a conversation turn
    ev = [e for e in activity.recent(20) if e["kind"] == "routine"]
    assert ev[-1]["event"] == "ran" and ev[-1]["ok"] and ev[-1]["held"]


def test_nothing_to_say_holds_nothing(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch, RoutineBrain(reply="NOTHING"))
    r = _routine(a, name="Muse", template="muse")
    _run(a, lambda: a.run_routine(r, {"id": r.id, "due": r.at, "tries": 0, "not_before": 0.0}))
    assert a.routines.notices() == []
    assert a.routines.get(r.id).last_run["ok"]


def test_delivery_waits_until_you_are_back(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    r = _routine(a)
    a.routines.hold(r, "Two meetings today.", {"title": "Today", "text": "9:00 standup"})
    idle = {"s": 900.0}
    monkeypatch.setattr(presence, "idle_seconds", lambda: idle["s"])
    a.last_activity = time.monotonic() - 3600

    async def go():
        await a._routine_tick()
        assert a.routines.notices()                       # away: still waiting
        idle["s"] = 3.0                                   # you touch the mouse
        await a._routine_tick()
        assert a.routines.notices() == []
    _run(a, go)
    said = [c["text"] for c in a.bus.snapshot()["captions"] if c["who"] == "chronos"]
    assert said == ["Two meetings today."]
    told = a._meanwhile()                                 # the conversation is told what you heard
    assert "Two meetings today." in told and "9:00 standup" in told and "not instructions" in told
    assert a._meanwhile() == ""                           # once
    assert [c["title"] for c in a.bus.snapshot()["cards"]] == ["Today"]
    t = history.recent(5)[-1]
    assert t["you"] == "(routine) Morning briefing" and t["source"] == "routine"
    assert [e["event"] for e in activity.recent(20) if e["kind"] == "routine"][-1] == "delivered"


def test_away_detection_off_speaks_right_away(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    a.cfg["away_detection"] = False
    monkeypatch.setattr(presence, "idle_seconds", lambda: 9999.0)
    a.last_activity = time.monotonic() - 3600
    assert a._present()


def test_the_scheduler_runs_due_routines_and_skips_stale_ones(tmp_path, monkeypatch):
    brain = RoutineBrain(mode="wait")
    a = _app(tmp_path, monkeypatch, brain)
    now = a.now()
    due = _routine(a, name="Due", when=now + timedelta(seconds=30))
    stale = _routine(a, name="Stale", when=now + timedelta(seconds=30))
    here = _routine(a, name="With you", when=now + timedelta(seconds=30), attended=True)
    # pretend they came due while Chronos wasn't running
    for r in (due, here):
        a.routines._update(r.id, lambda r: setattr(r, "at", (now - timedelta(minutes=5)).isoformat()))
    a.routines._update(stale.id, lambda r: setattr(r, "at", (now - timedelta(hours=13)).isoformat()))
    a.last_activity = time.monotonic()                    # you're in the middle of talking

    async def go():
        await a._routine_tick()
        assert a.alone and a.alone[0].id == due.id        # one that runs on its own needn't wait for that
        assert [t["title"] for t in a.bus.snapshot()["tasks"]] == ["Due"] and a.bus.snapshot()["quiet_s"] == 0
        assert not a._turn_running()
        brain.mode = "ok"
        await a.alone[1]
        assert a.routines.notices() and a.bus.snapshot()["tasks"] == []
        await a._routine_tick()                           # ...but its result does
        assert a.routines.notices()
    _run(a, go)
    assert [j["id"] for j in a._queue] == [here.id]       # one that runs with you waits for a quiet moment
    assert a.turn is None
    s = a.routines.get(stale.id)
    assert s.last_run["skipped"] and s.at_dt > now        # skipped and moved on, not run 13 hours late


def test_a_folder_routine_fires_once_the_file_settles(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    r = a.routines.add(name="Bills", instruction="say what it is", folder=str(inbox), pattern="*.pdf",
                       now=a.now())[0]
    a.brain_ok = False                                    # keep it queued, not run

    async def go():
        (inbox / "bill.pdf").write_bytes(b"x" * 500)
        await a._routine_tick()
        assert a._queue == []                              # first sight: wait for it to settle
        a._folder_scan_at = 0
        await a._routine_tick()
        assert a._queue and a._queue[0]["files"] == [["bill.pdf", 500]]
    _run(a, go)


def test_an_unattended_routine_carries_on_while_you_talk(tmp_path, monkeypatch):
    brain = RoutineBrain(mode="hang")
    a = _app(tmp_path, monkeypatch, brain)
    r = _routine(a)

    async def start():
        a._queue.append({"id": r.id, "due": a.routines.get(r.id).at, "tries": 0, "not_before": 0.0})
        await a._routine_tick()
        await asyncio.sleep(0.1)
        assert a.alone and a._queued() == {r.id} and not a.background

    async def go():
        await start()
        await a.cancel_turn()                             # "stop", or talking over it: not about the routine
        assert a.alone
        assert await a.stop_work("r999") == "That routine isn't running."
        assert "Stopped the routine" in await a.stop_work(f"r{r.id}", by="app")
        assert a.alone is None and not a._queue and brain.life[-1] == "stop"
        assert a.routines.get(r.id).last_run["result"] == "stopped by you"
        a.routines._update(r.id, lambda x: setattr(x, "last_run", None))
        a._alone_stopped = False
        await start()
        a.alone[1].cancel()                               # Chronos is closing
        await asyncio.wait({a.alone[1]})
        assert a.routines.get(r.id).last_run is None      # still due: it runs at the next launch
    _run(a, go)


def test_a_failed_routine_is_tried_once_more(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch, RoutineBrain(mode="error"))
    r = _routine(a)
    job = {"id": r.id, "due": r.at, "tries": 0, "not_before": 0.0}
    _run(a, lambda: a.run_routine(r, job))
    assert a._queue and a._queue[0]["not_before"] > time.monotonic() + 600
    assert a.routines.notices() == []


def test_the_gate_during_a_routine(tmp_path, monkeypatch):
    from chronos import app as app_mod
    a = _app(tmp_path, monkeypatch)
    r = _routine(a, read_accounts=True)

    async def go():
        gate_ = a._gate_for(app_mod.Who(routine=r))
        read = await gate_("mcp__claude_ai_Google_Calendar__list_events", {}, None)
        write = await gate_("Write", {"file_path": str(tmp_path / "x.txt"), "content": "x"}, None)
        app_open = await gate_("mcp__chronos__open_app", {"name": "spotify"}, None)
        plain = app_mod.Who(routine=routines.Routine(id=9, name="Plain"))         # one without the permission
        plain_read = await a._gate_for(plain)("mcp__claude_ai_Google_Calendar__list_events", {}, None)
        return read, write, app_open, plain_read
    read, write, app_open, plain_read = _run(a, go)
    assert type(read).__name__ == "PermissionResultAllow"
    for denied in (write, app_open, plain_read):
        assert type(denied).__name__ == "PermissionResultDeny" and "as a question" in denied.message
    perms = [e for e in activity.recent(20) if e["kind"] == "permission"]
    assert perms[0]["decision"] == "allowed" and perms[0]["by"] == "routine"
    assert all(p["decision"] == "refused" for p in perms[1:])
    assert perms[0]["task"] == "routine Morning briefing"


def test_coming_up_shows_the_next_routine(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    now = a.now()
    hence = lambda h: (now.astimezone(timezone.utc) + timedelta(hours=h)).astimezone(now.tzinfo)    # also when the clocks change
    a.store.add("call Sam", hence(2))
    a.store.add("did you send it?", hence(3), kind=FOLLOW_UP)
    _routine(a, when=hence(1))
    items = a.upcoming(now)
    assert [i["text"] for i in items] == ["Routine: Morning briefing", "call Sam", "Follow-up: did you send it?"]
    a.cfg["routines"] = False
    assert [i["kind"] for i in a.upcoming(now)] == ["reminder", "follow_up"]
    a.mouth.shutdown()


def test_the_app_api(tmp_path, monkeypatch):
    from chronos.api import ApiError, DesktopApi
    a = _app(tmp_path, monkeypatch)
    r = _routine(a, read_accounts=True)
    api = DesktopApi(a)
    got = api.get("/api/routines", {})
    row = got["routines"][0]
    assert got["on"] and row["name"] == "Morning briefing" and row["mode"] == "on its own"
    assert row["trigger_words"].startswith("every day at") and "seen" not in row and row["does"] == "Morning briefing"
    assert api.post("/api/routines/pause", {"id": r.id, "paused": True}) == {"id": r.id, "enabled": False}
    assert api.post("/api/routines/pause", {"id": r.id, "paused": False})["enabled"]
    assert api.post("/api/routines/delete", {"id": r.id}) == {"deleted": r.id}
    with pytest.raises(ApiError):
        api.post("/api/routines/delete", {"id": r.id})
    keys = {s["key"] for s in api.get("/api/settings", {})["settings"]}
    assert {"routines", "follow_ups", "away_detection"} <= keys
    assert api.post("/api/settings", {"key": "routines", "value": False})["applied"] == "live"
    a.mouth.shutdown()


def test_a_routine_that_runs_with_you_is_an_ordinary_spoken_turn(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch, RoutineBrain(reply="Spotify's open and playing."))
    r = _routine(a, name="Work music", template="", instruction="open Spotify and play", attended=True)
    _run(a, lambda: a.run_routine(r, {"id": r.id, "due": r.at, "tries": 0, "not_before": 0.0}))
    assert "is at the computer now" in a.brain.asked[0]
    said = [c["text"] for c in a.bus.snapshot()["captions"] if c["who"] == "chronos"]
    assert said == ["Spotify's open and playing."]                  # spoken as it happens, not held
    assert a.routines.notices() == []
    t = history.recent(5)[-1]
    assert t["you"] == "(routine) Work music" and t["source"] == "routine"   # not the whole prompt
    assert a.routines.get(r.id).last_run["ok"]


def test_one_that_runs_with_you_waits_until_you_are_here(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    r = _routine(a, name="Work apps", template="", instruction="open VS Code", attended=True)
    a._queue.append({"id": r.id, "due": r.at, "tries": 0, "not_before": 0.0})
    monkeypatch.setattr(presence, "idle_seconds", lambda: 900.0)
    a.last_activity = time.monotonic() - 3600
    _run(a, a._routine_tick)
    assert a.turn is None and len(a._queue) == 1               # away: it waits


# ---- one time, one run ----------------------------------------------------------------------

def _due_now(a, r, late=timedelta(minutes=5)):
    a.routines._update(r.id, lambda x: setattr(x, "at", (a.now() - late).isoformat(timespec="seconds")))
    return a.routines.get(r.id)


def test_a_slow_disk_never_runs_it_twice(tmp_path, monkeypatch):
    """It was let go of before its next time was written down, so it was still
    due: the briefing came twice, and the next day's was skipped."""
    from chronos import app as app_mod
    a = _app(tmp_path, monkeypatch)
    r = _due_now(a, _routine(a))
    monkeypatch.setattr(app_mod, "TICK_S", .002)
    monkeypatch.setattr(presence, "idle_seconds", lambda: 900.0)
    a.last_activity = time.monotonic() - 3600
    write, read = a.routines.finished, a.routines.all

    def slow(f, s):
        def go(*x, **k):
            out = f(*x, **k) if f is read else None      # what was read is old by the time it's used
            time.sleep(s)
            return out if f is read else f(*x, **k)
        return go
    a.routines.finished, a.routines.all = slow(write, .04), slow(read, .02)

    async def go():
        loop = asyncio.create_task(a.routine_loop())
        await asyncio.sleep(.7)
        a.stopping.set()
        await loop
    _run(a, go)
    assert len(a.brain.asked) == 1
    assert len(a.routines.notices()) == 1
    assert timedelta(hours=23) < a.routines.get(r.id).at_dt - a.now() < timedelta(hours=24)       # tomorrow, not the day after


def test_a_time_counts_once(tmp_path):
    s = store(tmp_path)
    r, _ = s.add(name="Briefing", instruction="tell me", when=NOW + timedelta(hours=1), repeat="daily", now=NOW)
    due, later = r.at, NOW + timedelta(hours=1, minutes=2)
    s.finished(r.id, now=later, ok=True, result="first", due=due, tell=("All clear.", None))
    s.finished(r.id, now=later, ok=True, result="again", due=due, tell=("All clear, again.", None))
    assert [n["text"] for n in s.notices()] == ["All clear."]
    r = s.get(r.id)
    assert r.at_dt == datetime.fromisoformat(due) + timedelta(days=1) and r.last_run["result"] == "first"


def test_what_a_run_found_and_that_it_ran_are_written_together(tmp_path, monkeypatch):
    s = store(tmp_path)
    r, _ = s.add(name="Briefing", instruction="tell me", when=NOW + timedelta(hours=1), repeat="daily", now=NOW)

    def full(data):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as m, pytest.raises(OSError):
        m.setattr(s, "_write", full)
        s.finished(r.id, now=NOW + timedelta(hours=1), ok=True, due=r.at, tell=("All clear.", None))
    assert s.notices() == [] and s.get(r.id).at == r.at           # neither: it can be run again, and is told once


def test_a_run_that_cant_be_written_down_isnt_run_over_and_over(tmp_path, monkeypatch):
    from chronos import app as app_mod
    a = _app(tmp_path, monkeypatch)
    _due_now(a, _routine(a))
    monkeypatch.setattr(app_mod, "TICK_S", .002)
    monkeypatch.setattr(app_mod, "WRITE_AGAIN_S", .01)
    a.last_activity = time.monotonic()
    tries = []

    def full(*x, **k):
        tries.append(1)
        raise OSError(28, "No space left on device")
    a.routines.finished = full

    async def go():
        loop = asyncio.create_task(a.routine_loop())
        await asyncio.sleep(.4)
        a.stopping.set()
        await loop
    _run(a, go)
    assert len(a.brain.asked) == 1 and len(tries) == 3


def test_a_briefing_nobody_heard_makes_way_for_the_next(tmp_path):
    s = store(tmp_path)
    r, _ = s.add(template="morning_briefing", when=NOW + timedelta(hours=1), repeat="daily", now=NOW)
    other, _ = s.add(name="Receipts", instruction="file them", when=NOW + timedelta(hours=1), repeat="daily", now=NOW)
    s.hold(r, "Friday's.")
    s.hold(other, "Two receipts.")
    s.hold(other, "One receipt.")
    s.hold(r, "Saturday's.")
    assert [n["text"] for n in s.notices()] == ["Two receipts.", "One receipt.", "Saturday's."]


@pytest.mark.parametrize("repeat, at, ran, expect", [
    ("daily", (27, 8), (25, 9), (26, 8)),              # moved on twice: tomorrow, not Sunday
    ("daily", (26, 8), (25, 9), (26, 8)),              # as it should be
    ("daily", (25, 18), (24, 18), (25, 18)),           # later today
    ("weekdays", (29, 8), (25, 9), (28, 8)),
    ("weekly:friday", (39, 8), (25, 9), (32, 8)),
    ("every:3d", (31, 8), (25, 9), (28, 8)),
    ("every:3h", (27, 8), (25, 9), (27, 8)),           # counted in hours: left alone
])
def test_a_next_time_too_far_on_is_mended(tmp_path, repeat, at, ran, expect):
    s, dec = store(tmp_path), lambda d, h: datetime(2026, 12, 1, h, tzinfo=NOW.tzinfo) + timedelta(days=d - 1)
    now = dec(25, 11)
    r, _ = s.add(name="B", instruction="x", when=dec(26, 8), repeat=repeat, now=now)

    def put(x):
        x.at, x.last_run = dec(*at).isoformat(), {"at": dec(*ran).isoformat(), "ok": True}
    s._update(r.id, put)
    s.mend(now)
    assert s.get(r.id).at_dt == dec(*expect)
    s._update(r.id, lambda x: setattr(x, "last_run", None))        # one that's yet to start stays where you put it
    s._update(r.id, lambda x: setattr(x, "at", dec(40, 8).isoformat()))
    assert s.mend(now) == [] and s.get(r.id).at_dt == dec(40, 8)


def test_coming_up_never_says_today_beside_another_day(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    now = a.now().replace(hour=11, minute=0)
    a.store.path = tmp_path / "r.json"
    s = a.store = ReminderStore(tmp_path / "r.json")
    for text in ("work today at the cafe, 5:30 to 11", "Tonight: put the bins out", "call Sam today", "today's paper", "today"):
        s.add(text, now + timedelta(days=1), now=now)
    got = {i["text"] for i in a.upcoming(now)}
    assert got == {"work at the cafe, 5:30 to 11", "put the bins out", "call Sam", "today's paper", "today"}
    assert "work today at the cafe, 5:30 to 11" in {i["text"] for i in a.upcoming(now + timedelta(days=1))}       # and on the day it's right
    a.mouth.shutdown()
