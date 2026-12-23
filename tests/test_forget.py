"""Forgetting, end to end: what's found, what goes, and that it's really gone
from every file, not just from what's shown."""
import json
import re
import sqlite3
import time
from datetime import date, datetime, timedelta

import pytest

from chronos import activity, forget, history, log, memory, review
from chronos.config import ROOT
from chronos.tasks import Task, TaskStore

NOTES = {
    "VAULT-INDEX.md": "# Index\n\n## People\n- Priya: sister, sees dentist Dr Novak\n- Tom: landlord\n",
    "03 - People/Priya.md": "---\ntype: person\n---\n# Priya\n\nOlder sister.\n\n- Allergic to peanuts\n- Has a parrot\n"
                            "  - it's called Biscuit\n  - green\n- Birthday 9 May\n",
    "02 - Areas/Health.md": "# Health\n\n## Dentist\nDr Novak, on Mill Lane.\nCheck-up every six months.\n\n## Running\n"
                            "Twice a week.\n",
    "Dentist letters.md": "# Dentist letters\n\nTwo letters about the crown.\n",
    "Car.md": "# Car\n\nMOT is due in March.\n",
}
DAY = 86400


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    for rel, text in NOTES.items():
        (v / rel).parent.mkdir(parents=True, exist_ok=True)
        (v / rel).write_bytes(text.replace("\n", "\r\n").encode())       # as Windows programs leave them
    return v


@pytest.fixture
def index(vault):
    return memory.index_for(vault)


def said(when, you, reply):
    day = datetime.fromtimestamp(when).strftime("%Y-%m-%d")
    history.HIST_DIR.mkdir(parents=True, exist_ok=True)
    with open(history.HIST_DIR / f"{day}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": when, "you": you, "chronos": reply, "tools": [], "interrupted": False, "source": ""}) + "\n")
    return day


def texts(f):
    return [(c.kind, c.shown(90)) for c in f.things]


def everywhere(tmp_path) -> str:
    """Every byte Chronos has written, except what's kept aside for a week."""
    out = b""
    for p in tmp_path.rglob("*"):
        if p.is_file() and "forgotten" not in p.parts:
            out += p.read_bytes()
    return out.decode("utf-8", "replace").lower()


# ---- finding -----------------------------------------------------------------------------

def test_finds_whole_notes_sections_lines_talk_and_tasks(index, tmp_path):
    now = time.time()
    said(now - 100, "When's my dentist appointment?", "Tuesday at ten.")
    said(now - 50, "What's the weather?", "Raining.")
    store = TaskStore(tmp_path / "tasks.json")
    t = store.add(Task(0, "Compare dentists nearby", "find three", status="done"))
    t.finished = now
    store.save(t)
    f = forget.find(index, "dentist", tasks=store, others=[("the reminder \u201cDentist at ten\u201d", "Dentist at ten"),
                                                           ("the reminder \u201cBins\u201d", "Bins")])
    assert ("note", "Dentist letters \u00b7 Two letters about the crown.") in texts(f)
    assert ("lines", "Dentist \u00b7 Dr Novak, on Mill Lane. \u00b7 Check-up every six months.") in texts(f)     # with its heading
    assert ("lines", "Priya: sister, sees dentist Dr Novak") in texts(f)
    assert [k for k, _ in texts(f)].count("turn") == 1 and [k for k, _ in texts(f)].count("task") == 1
    assert len(f.things) == 5
    assert f.also == ["the reminder \u201cDentist at ten\u201d"]
    assert "Nothing has been deleted" in forget.listed(f) and "Those aren't memory" in forget.listed(f)


def test_a_line_needs_all_the_words_but_can_lean_on_its_note(index):
    assert texts(forget.find(index, "Priya's peanut allergy")) == []             # "allergy" isn't there: say so
    assert texts(forget.find(index, "Priya peanuts")) == [("lines", "Allergic to peanuts")]
    assert texts(forget.find(index, "the parrot")) == [("lines", "Has a parrot \u00b7 it's called Biscuit \u00b7 green")]
    assert texts(forget.find(index, "landlord")) == [("lines", "Tom: landlord")]
    assert [(c.kind, c.ref) for c in forget.find(index, "Priya").things] == [
        ("note", "03 - People/Priya.md"), ("lines", "VAULT-INDEX.md")]           # her note goes whole; the index never does
    assert "There's nothing about" in forget.listed(forget.find(index, "submarine"))


def test_the_vaults_own_folders_arent_what_you_meant(index, vault):
    (vault / "03 - People/03 - People.md").write_text("# People\n\nOne note per person.\n")
    assert not [c for c in forget.find(index, "people").things if c.kind == "note"]


def test_nothing_to_look_for_is_refused(index):
    with pytest.raises(forget.ForgetError):
        forget.find(index, "  ")


def test_a_time_finds_what_was_said_and_written_then(index, vault):
    now = time.time()
    today = date.today().isoformat()
    said(now - 3 * DAY, "Old thing", "Old answer.")
    said(now - 60, "New thing", "New answer.")
    (vault / f"{today}.md").write_text(f"# {today}\n\n- Talked about the new thing\n")
    car = vault / "Car.md"
    had = review._prints(car)
    car.write_bytes(car.read_bytes() + b"- Needs new tyres\r\n")
    review.LOG.wrote(vault, car, had, by="checkpoint")
    midnight = datetime.now().replace(hour=0, minute=0, second=0).timestamp()
    got = texts(forget.find(index, since=midnight))
    if now - 60 > midnight:
        assert ("turn", "You: New thing \u00b7 Chronos: New answer.") in got
    assert ("lines", "Talked about the new thing") in got and ("lines", "Needs new tyres") in got
    assert not any("MOT" in x or "Old" in x for _, x in got)
    hour = texts(forget.find(index, since=now - 3600))                            # an hour isn't the whole day's note
    assert ("lines", "Talked about the new thing") not in hour and ("lines", "Needs new tyres") in hour


# ---- it's really gone ----------------------------------------------------------------------

def test_forgotten_words_are_in_no_file_at_all(index, vault, tmp_path):
    now = time.time()
    day = said(now - 200, "I'm seeing Zebedee on Friday", "Noted: Zebedee, Friday.")
    said(now - 100, "What's the weather?", "Raining.")
    (vault / "Zebedee.md").write_text("# Zebedee\n\nMet at the climbing wall.\n")
    (vault / "Car.md").write_text("# Car\n\nMOT is due in March.\n- Zebedee is borrowing it\n- Blue\n")
    assert index.search("Zebedee")
    activity.record("tool", tool="Write", summary="Zebedee.md", ok=True)
    activity.record("permission", tool="Bash", tier="high", decision="approved", by="voice", what="message Zebedee", detail="x")
    activity.record("tool", tool="Read", summary="Car.md", ok=True)
    state = log.STATE_DIR
    (state / "chronos.log").write_text(
        f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now - 205))} [you] I'm seeing Zebedee on Friday\n"
        "2026-01-01 10:00:00 [perm] asking: a list | first line\nthen Zebedee on the next\n"
        "2026-01-01 10:00:01 [startup] ready\n")
    (state / "chronos.log.1").write_text("2025-12-31 09:00:00 [chronos] Zebedee called\n")
    (state / "chronos.out").write_text("===== start\n[you] I'm seeing Zebedee on Friday\n[startup] ready\n")
    store = TaskStore(tmp_path / "tasks.json")
    t = store.add(Task(0, "Gift for Zebedee", "", status="done"))
    t.finished = now
    store.save(t)
    assert "zebedee" in everywhere(tmp_path)

    f = forget.find(index, "Zebedee", tasks=store)
    done = forget.forget(index, {"find": f.id}, tasks=store, by="app")
    assert done.n == 4 and "1 whole note" in done.said and "1 finished task" in done.said
    assert "zebedee" not in everywhere(tmp_path)                                  # the index's file and its journal included
    assert "climbing" not in everywhere(tmp_path)

    # and everything else is as it was
    assert (vault / "Car.md").read_text() == "# Car\n\nMOT is due in March.\n- Blue\n"
    assert [t["you"] for _, t in history.every()] == ["What's the weather?"] and day
    kept = (state / "chronos.log").read_text()
    assert "[startup] ready" in kept and "[you] [forgotten]" in kept
    assert [e.get("summary") for e in activity.recent() if e["kind"] == "tool"] == [forget.GONE, "Car.md"]
    p = next(e for e in activity.recent() if e["kind"] == "permission")
    assert (p["tier"], p["decision"], p["by"], p["what"]) == ("high", "approved", "voice", forget.GONE)
    assert not index.search("Zebedee") and index.search("weather")


def test_a_folder_named_after_it_goes_and_so_does_the_record_of_learning_it(index, vault, tmp_path):
    d = vault / "People" / "Zebedee"
    d.mkdir(parents=True)
    for note, text in ((d / "Notes.md", "- Climbs\n"), (vault / "Car.md", (vault / "Car.md").read_text() + "- Lent to Zebedee\n- Blue\n")):
        had = review._prints(note)
        note.write_text(text)
        review.LOG.wrote(vault, note, had, by="conversation")
    before = review.LOG.path.read_text()
    done = forget.forget(index, {"find": forget.find(index, "Zebedee").id})
    assert not d.exists() and d.parent.exists() and "zebedee" not in everywhere(tmp_path)
    assert [i["text"] for i in review.look(vault)["learned"]] == ["- Blue"]
    forget.put_back(index, done.id)
    assert (d / "Notes.md").read_text() == "- Climbs\n" and len(review.look(vault)["learned"]) == 3 and "Zebedee" in before


def test_only_what_was_chosen_goes(index, vault):
    f = forget.find(index, "dentist")
    pick = next(i for i, c in enumerate(f.things, 1) if c.ref.endswith("Health.md"))
    forget.forget(index, {"find": f.id, "items": [pick]})
    assert (vault / "02 - Areas/Health.md").read_bytes() == b"# Health\r\n\r\n\r\n## Running\r\nTwice a week.\r\n"
    assert (vault / "Dentist letters.md").exists() and "dentist" in (vault / "VAULT-INDEX.md").read_text()


def test_a_list_is_used_once_and_only_as_shown(index):
    f = forget.find(index, "dentist")
    assert forget.check({"find": f.id}) == "" and forget.check({"find": 99})
    assert forget.check({"find": f.id, "items": [77]}) and forget.check({"find": "all"})
    what, whole = forget.phrase({"find": f.id})
    assert what.startswith("forget 1 whole note and 2 things in your notes") and "Mill Lane" in whole
    forget.forget(index, {"find": f.id})
    assert "no such list" in forget.check({"find": f.id})


def test_a_note_changed_since_is_left_alone(index, vault):
    f = forget.find(index, "Priya peanuts")
    p = vault / "03 - People/Priya.md"
    p.write_text(p.read_text().replace("- Allergic to peanuts", "- Not allergic to peanuts after all"))
    with pytest.raises(forget.ForgetError, match="changed"):
        forget.forget(index, {"find": f.id})
    assert "after all" in p.read_text() and not forget.recent()


def test_a_line_that_moved_is_still_found(index, vault):
    f = forget.find(index, "Priya peanuts")
    p = vault / "03 - People/Priya.md"
    p.write_text("New first line\n" + p.read_text())
    forget.forget(index, {"find": f.id})
    assert "peanuts" not in p.read_text() and "parrot" in p.read_text() and "New first line" in p.read_text()


# ---- a way back, for a week ------------------------------------------------------------------

def test_put_back_restores_every_byte(index, vault, tmp_path):
    now = time.time()
    for i, (you, reply) in enumerate([("Hi", "Hello."), ("My dentist is Dr Novak", "Got it."), ("Bye", "Bye.")]):
        said(now - 300 + i * 100, you, reply)
    for p in history.HIST_DIR.glob("*"):                                   # as Python writes them on Windows
        p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    before = {p: p.read_bytes() for p in list(vault.rglob("*.md")) + list(history.HIST_DIR.glob("*"))}
    f = forget.find(index, "dentist")
    done = forget.forget(index, {"find": f.id})
    assert any(not p.exists() or p.read_bytes() != b for p, b in before.items())
    [r] = forget.recent()
    assert r["id"] == done.id and r["n"] == 4 and r["days"] == 7
    assert "Put back" in forget.put_back(index, done.id)
    assert {p: p.read_bytes() for p in before} == {p: b for p, b in before.items()}
    assert not forget.recent() and index.search("Novak")
    with pytest.raises(forget.ForgetError):
        forget.put_back(index, done.id)


@pytest.mark.parametrize("odd", ["\u2028", "\u2029", "\x85", "\x0c", "\x0b"])
def test_odd_line_separators_hide_nothing(index, vault, tmp_path, odd):
    """Text copied from a web page can have these in it."""
    history.record(f"Zebedee called{odd}about the zither", f"Noted{odd}zither")
    activity.record("tool", tool="Read", what=f"a page{odd}about Zebedee")
    (vault / "Car.md").write_bytes(((vault / "Car.md").read_bytes().decode() + f"- Zebedee{odd}borrowed it\r\n- Blue\r\n").encode())
    before = {p: p.read_bytes() for p in [*vault.rglob("*.md"), *history.HIST_DIR.glob("*")]}
    assert history.recent()[-1]["chronos"] == f"Noted{odd}zither"
    done = forget.forget(index, {"find": forget.find(index, "Zebedee").id})
    left = everywhere(tmp_path)
    assert "zebedee" not in left and "zither" not in left, done.said
    forget.put_back(index, done.id)
    assert {p: p.read_bytes() for p in before} == before


def test_put_back_into_a_note_that_changed_meanwhile(index, vault):
    f = forget.find(index, "the parrot")
    done = forget.forget(index, {"find": f.id})
    p = vault / "03 - People/Priya.md"
    p.write_text(p.read_text().replace("# Priya\n", "# Priya\n\nSomething new.\nAnd more.\n"))
    (vault / "Dentist letters.md").write_text("a different note now")
    forget.put_back(index, done.id)
    assert "- Allergic to peanuts\n- Has a parrot\n  - it's called Biscuit\n  - green\n- Birthday 9 May\n" in p.read_text()


def test_a_new_note_by_the_same_name_isnt_overwritten(index, vault):
    f = forget.find(index, "Dentist letters")
    done = forget.forget(index, {"find": f.id, "items": [1]})
    (vault / "Dentist letters.md").write_text("a different note now")
    forget.put_back(index, done.id)
    assert (vault / "Dentist letters.md").read_text() == "a different note now"
    assert "crown" in (vault / "Dentist letters (put back).md").read_text()


def test_gone_after_a_week_or_at_once(index, monkeypatch):
    a = forget.forget(index, {"find": forget.find(index, "the parrot").id})
    forget.erase(a.id)
    assert not forget.recent() and not list(forget.FOLDER.glob("*"))
    forget.forget(index, {"find": forget.find(index, "landlord").id})
    forget.tidy()
    assert len(forget.recent()) == 1
    later = time.time() + 7 * DAY + 60
    monkeypatch.setattr(forget.time, "time", lambda: later)
    forget.tidy()
    assert not list(forget.FOLDER.glob("*"))


def test_its_written_down_before_anything_goes(index, vault, monkeypatch):
    f = forget.find(index, "dentist")

    def power_cut(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(history, "remove", power_cut)
    said(time.time(), "dentist", "ok")
    f = forget.find(index, "dentist")
    with pytest.raises(KeyboardInterrupt):
        forget.forget(index, {"find": f.id})
    assert not (vault / "Dentist letters.md").exists()
    forget.put_back(index, forget.recent()[0]["id"])
    assert (vault / "Dentist letters.md").exists() and "Mill Lane" in (vault / "02 - Areas/Health.md").read_text()


# ---- history that expires ----------------------------------------------------------------------

def test_old_days_go_only_when_asked(index):
    old, new = time.time() - 40 * DAY, time.time() - 5 * DAY
    said(old, "old", "x"), said(new, "new", "x")
    activity.ACT_DIR.mkdir(exist_ok=True)
    (activity.ACT_DIR / f"{date.today() - timedelta(days=40)}.jsonl").write_text('{"t": 1, "kind": "tool"}\n')
    (history.HIST_DIR / "notes.jsonl").write_text("{}\n")                          # not a day: not ours to delete
    forget.tidy(0)
    assert len(list(history.every())) == 2
    forget.tidy(30)
    assert [t["you"] for _, t in history.every()] == ["new"] and (history.HIST_DIR / "notes.jsonl").exists()
    assert not (activity.ACT_DIR / f"{date.today() - timedelta(days=40)}.jsonl").exists()


# ---- Claude Code's own copies --------------------------------------------------------------------

def session(tmp_path, name, entry, text, at):
    folder = tmp_path / "claude" / "projects" / re.sub(r"[^a-zA-Z0-9]", "-", str(ROOT))
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromtimestamp(at).astimezone().isoformat()
    p = folder / f"{name}.jsonl"
    p.write_text(json.dumps({"type": "queue-operation", "timestamp": stamp, "content": text}, separators=(",", ":")) + "\n" +
                 json.dumps({"type": "user", "entrypoint": entry, "timestamp": stamp, "message": text}, separators=(",", ":")) + "\n")
    (folder / name / "subagents").mkdir(parents=True)
    return p


def test_only_chronoss_own_copies_go(index, tmp_path):
    now = time.time()
    said(now - 1000, "Tell me about the parrot", "It's green.")
    ours = session(tmp_path, "a", "sdk-py", "tell me about the parrot", now - 5 * DAY)
    same_time = session(tmp_path, "b", "sdk-py", "nothing alike", now - 1000)
    other = session(tmp_path, "c", "sdk-py", "what's the weather", now - 5 * DAY)
    yours = session(tmp_path, "d", "cli", "fix the parrot bug", now - 1000)
    done = forget.forget(index, {"find": forget.find(index, "parrot").id})
    assert forget.remove_copies(done.look, done.id) == 2
    assert not ours.exists() and not same_time.exists() and not ours.with_suffix("").exists()
    assert other.exists() and yours.exists() and yours.with_suffix("").exists()


# ---- pointing at one thing in the app ---------------------------------------------------------------

def test_pick_one_line_note_or_turn(index, vault):
    now = round(time.time() - 50, 3)
    day = said(now, "Secret", "Kept.")
    forget.forget(index, forget.pick(index, "lines", "03 - People/Priya.md", text="- Allergic to peanuts"))
    forget.forget(index, forget.pick(index, "note", "Car.md"))
    forget.forget(index, forget.pick(index, "turn", day, t=now))
    assert "peanuts" not in (vault / "03 - People/Priya.md").read_text() and not (vault / "Car.md").exists()
    assert not list(history.every())
    for bad in (("lines", "03 - People/Priya.md", "- Never there"), ("note", "../outside.md", ""), ("turn", day, "")):
        with pytest.raises(forget.ForgetError):
            forget.pick(index, bad[0], bad[1], text=bad[2], t=1)


def test_the_index_file_has_no_leftovers(index, vault):
    """SQLite normally leaves deleted words in the file until something else
    needs the space."""
    (vault / "Secret.md").write_text("# Quokka\n\n" + "\n".join(f"- quokka number {i} lives in Perth" for i in range(400)))
    index.search("quokka")
    con = sqlite3.connect(index.db)
    con.close()
    forget.forget(index, {"find": forget.find(index, "quokka").id})
    raw = b"".join(p.read_bytes() for p in index.db.parent.glob("memory.db*")).lower()
    assert b"quokka" not in raw and b"perth" not in raw
