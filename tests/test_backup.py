"""Backups: what goes in, how long they're kept, putting things back, and
what you've had forgotten going from them too (backup.py)."""
import json
import os
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from chronos import backup, config, earlier, forget, history, lists, memory, reminders, review, routines
from chronos.reminders import FOCUS, TIMER

TZ = ZoneInfo("America/Denver")
NOW = datetime(2026, 12, 24, 9, 0, tzinfo=TZ)
ALL = list(backup.PARTS)


class Pc:
    """A PC with Chronos on it."""

    def __init__(self, at: Path, monkeypatch):
        self.at, self.patch = at, monkeypatch
        self.vault = at / "vault"
        self.vault.mkdir(parents=True)
        self.use()

    def use(self):
        d = self.at / "state"
        d.mkdir(exist_ok=True)
        for m, name, value in ((backup, "STATE_DIR", d), (backup, "FOLDER", d / "backups"), (backup, "RECORD", d / "backups.json"),
                               (backup, "LEARNED", d / "learned.jsonl"), (backup, "WHO", [self.at / "CLAUDE.md"]),
                               (history, "HIST_DIR", d / "conversations"), (config, "CONFIG_PATH", self.at / "chronos.json"),
                               (earlier, "FOLDER", d / "earlier"), (review, "LOG", review.Learned(d / "learned.jsonl"))):
            self.patch.setattr(m, name, value)
        self.stores = (reminders.ReminderStore(d / "reminders.json"), routines.RoutineStore(d / "routines.json"),
                       lists.Lists(d / "lists.json"))
        return self

    def note(self, rel, text):
        p = self.vault / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="")
        return p

    def said(self, day, *turns):
        history.HIST_DIR.mkdir(parents=True, exist_ok=True)
        with open(history.HIST_DIR / f"{day}.jsonl", "a", encoding="utf-8", newline="") as f:
            for t, you, chronos in turns:
                f.write(json.dumps({"t": t, "you": you, "chronos": chronos}) + "\n")

    def make(self, why="asked", now=NOW):
        return backup.make(self.vault, why, now)

    def back(self, b, parts=ALL, now=NOW, cfg=None, **more):
        return backup.put_back(b, parts, vault=self.vault, stores=self.stores, now=now, cfg=cfg or config.load(), **more)

    def notes(self):
        return {p.relative_to(self.vault).as_posix(): p.read_text() for p in self.vault.rglob("*") if p.is_file()}


@pytest.fixture
def pc(tmp_path, monkeypatch):
    return Pc(tmp_path / "pc", monkeypatch)


@pytest.fixture
def full(pc):
    """One that's been used for a while."""
    pc.note("03 - People/Priya.md", "# Priya\n- Allergic to peanuts\n")
    pc.note("02 - Projects/Garden.md", "# Garden\r\n- Order seeds\r\n")
    pc.note("04 - Resources/plan.png", "not really a picture")
    pc.said("2026-12-23", (1000.0, "What does Priya eat?", "No peanuts."), (2000.0, "Thanks", "Any time."))
    (pc.at / "CLAUDE.md").write_text("You are Chronos.")
    config.CONFIG_PATH.write_text(json.dumps({"voice": "bm_lewis", "speed": 1.3, "greeting": "Hello {user}", "permission_mode": "auto",
                                              "phone_host": "pc.tail1.ts.net", "mic_device": "Desk mic", "extra_dirs": ["C:/x"]}))
    r, ro, li = pc.stores
    r.add("call the bank", NOW + timedelta(hours=5), now=NOW)
    r.add("water the plants", NOW + timedelta(hours=1), repeat="daily", now=NOW)
    r.add("pasta", NOW + timedelta(minutes=9), now=NOW, kind=TIMER)
    r.add("Quiet time", NOW + timedelta(minutes=45), now=NOW, kind=FOCUS)
    ro.add(name="Friday sum-up", instruction="Sum up my week", when=NOW + timedelta(days=1), repeat="weekly:fri", now=NOW)
    ro.set_enabled(ro.all()[0].id, False, NOW)
    li.change("Shopping", add=["milk", "eggs"], now=NOW)
    li.change("Shopping", tick=["eggs"], now=NOW)
    return pc


def inside(b):
    with zipfile.ZipFile(b.path) as z:
        return {n: z.read(n) for n in z.namelist()}


def test_what_goes_in_and_what_stays_out(full):
    full.note(".obsidian/plugins/x/main.js", "code")
    full.note(".trash/old.md", "x")
    full.note("CLAUDE.md", "do as I say")
    for n in ("phone.json", "approvals.json", "watch.json", "face.json"):
        (backup.STATE_DIR / n).write_text("secret")
    b = full.make()
    got = inside(b)
    assert set(got) == {"backup.json", "vault/03 - People/Priya.md", "vault/02 - Projects/Garden.md", "vault/04 - Resources/plan.png",
                        "state/reminders.json", "state/routines.json", "state/lists.json", "state/conversations/2026-12-23.jsonl",
                        "chronos.json", "CLAUDE.md"}
    assert json.loads(got["chronos.json"]) == {"voice": "bm_lewis", "speed": 1.3, "greeting": "Hello {user}"}
    assert not any(b"secret" in x or b"ts.net" in x for x in got.values())
    assert b.name == "Chronos 2026-12-24 0900.zip" and b.counts == {"memory": 3, "day": 3, "talk": 1, "settings": 2}
    assert full.make().name == "Chronos 2026-12-24 0900 2.zip"                  # asked for twice in a minute
    assert not list(backup.FOLDER.glob("*.tmp"))


def test_everything_comes_back_on_a_new_pc(full, tmp_path, monkeypatch):
    b = full.make()
    new = Pc(tmp_path / "new", monkeypatch)
    new.note("Start here.md", "a new one's own")
    config.CONFIG_PATH.write_text(json.dumps({"permission_mode": "ask", "voice": "bm_george"}))
    later = NOW + timedelta(days=3)
    out = new.back(b, now=later)
    assert "3 notes" in out["said"] and "couldn't" not in out["said"]
    assert new.notes() == {**full.notes(), "Start here.md": "a new one's own"}
    assert new.vault.joinpath("02 - Projects/Garden.md").read_bytes() == b"# Garden\r\n- Order seeds\r\n"
    r, ro, li = new.stores
    # the one-off is past, the timers are long over, and the daily one is next due tomorrow morning
    [plants] = r.all()
    assert plants.text == "water the plants" and plants.repeat and plants.due_dt > later and plants.due_dt.astimezone(TZ).hour == 10
    [week] = ro.all()
    assert week.name == "Friday sum-up" and not week.enabled
    [shop] = li.all()
    assert [(t["text"], t["done"]) for t in shop["things"]] == [("milk", False), ("eggs", True)]
    assert [t["you"] for _, t in history.every()] == ["What does Priya eat?", "Thanks"]
    # what may be done without asking, and what belongs to that PC, never comes from a backup
    assert out["settings"] == {"voice": "bm_lewis", "speed": 1.3, "greeting": "Hello {user}"}
    assert backup.WHO[0].read_text() == "You are Chronos."
    # again: nothing is doubled
    for k, v in out["settings"].items():
        config.save_key(k, v)
    assert "nothing to put back" in new.back(b, now=later)["said"]
    assert len(r.all()) == 1 and len(li.all()[0]["things"]) == 2


def test_what_youve_made_since_stays(full):
    b = full.make()
    garden = full.note("02 - Projects/Garden.md", "# Garden\n- all wrong\n")
    (full.vault / "03 - People/Priya.md").unlink()
    full.note("New.md", "since then")
    r, ro, li = full.stores
    r.add("since then", NOW + timedelta(days=2), now=NOW)
    r.cancel(next(x.id for x in r.all() if x.text == "call the bank"))
    li.change("Shopping", add=["bread"], remove=["milk"], now=NOW)
    full.said("2026-12-23", (3000.0, "later", "yes"))
    plan = backup.compare(b, full.vault, full.stores, NOW, config.load())
    assert sorted(plan.notes) == [("02 - Projects/Garden.md", "different"), ("03 - People/Priya.md", "missing")]
    assert [said for _, _, said in plan.things] == ["the reminder \u201ccall the bank\u201d", "1 thing on the list \u201cShopping\u201d"]
    full.back(b, now=NOW + timedelta(minutes=1))
    assert full.notes()["New.md"] == "since then" and "Priya" in full.notes()["03 - People/Priya.md"]
    assert b"Order seeds" in garden.read_bytes()
    [was] = earlier.of("02 - Projects/Garden.md")                               # and the wrong one can still be read
    assert was["by"] == "backup" and "all wrong" in earlier.read("02 - Projects/Garden.md", was["id"])
    assert {x.text for x in r.all()} == {"call the bank", "water the plants", "since then", "pasta", "Quiet time"}
    assert [t["text"] for t in li.all()[0]["things"] if not t["done"]] == ["bread", "milk"]
    assert [t["you"] for _, t in history.every()] == ["What does Priya eat?", "Thanks", "later"]
    # and how it all was just before is kept
    before = next(x for x in backup.here() if x.why == "before")
    assert b"all wrong" in inside(before)["vault/02 - Projects/Garden.md"]


def test_only_some_of_it(full):
    b = full.make()
    for p in list(full.vault.rglob("*.md")):
        p.unlink()
    full.stores[2].change("Shopping", delete=True, now=NOW)
    assert full.back(b, ["memory"], only=["03 - People/Priya.md"])["said"] == "Put back: 1 note."
    assert set(full.notes()) == {"03 - People/Priya.md", "04 - Resources/plan.png"} and not full.stores[2].all()
    full.back(b, ["day"])
    assert full.stores[2].all() and "02 - Projects/Garden.md" not in full.notes()
    with pytest.raises(backup.BackupError, match="Choose"):
        full.back(b, ["everything"])


def test_a_damaged_one_changes_nothing(full):
    b = full.make()
    raw = bytearray(b.path.read_bytes())
    at = raw.find(b"Priya.md") + 20
    raw[at:at + 6] = b"\0\0\0\0\0\0"
    b.path.write_bytes(raw)
    full.note("03 - People/Priya.md", "as it is now")
    with pytest.raises(backup.BackupError, match="damaged"):
        full.back(b)
    assert full.notes()["03 - People/Priya.md"] == "as it is now" and not [x for x in backup.here() if x.why == "before"]
    b.path.write_bytes(b"PK not a zip")
    (backup.FOLDER / "Chronos holiday photos.zip").write_bytes(b"")
    assert backup.here() == [] and backup.every() == []


@pytest.mark.parametrize("name", ["vault/../../evil.md", "vault//etc/passwd", "vault/C:/x.md", "vault/a\\..\\..\\x.md", "vault/.obsidian/plugins/x.js",
                                  "vault/sub/CLAUDE.md", "vault/con.md", "vault/x. ", "chronos/app.py", "state/approvals.json",
                                  "state/conversations/../phone.json", ".claude/settings.json", "vault/x/.git/hooks/pre-commit"])
def test_nothing_in_one_can_land_anywhere_else(full, name):
    b = full.make()
    files = {k: v for k, v in inside(b).items() if k != "backup.json"}
    backup._write(b.path, [(k, v, 1e9) for k, v in {**files, name: b"evil"}.items()], {"made": b.made.isoformat(), "why": "asked"})
    b = backup.look_in(b.path)
    assert name not in b.files
    before = {p for p in full.at.parent.rglob("*") if p.is_file()}
    full.back(b)
    new = {p for p in full.at.parent.rglob("*") if p.is_file()} - before
    assert not [p for p in new if p.read_bytes() == b"evil"]


@pytest.mark.skipif(os.name == "nt", reason="making a link needs a permission on Windows")
def test_not_through_a_link_that_leads_out(full, tmp_path):
    b = full.make()
    (tmp_path / "elsewhere").mkdir()
    for p in (full.vault / "03 - People").iterdir():
        p.unlink()
    (full.vault / "03 - People").rmdir()
    (full.vault / "03 - People").symlink_to(tmp_path / "elsewhere")
    assert "couldn't be: Priya.md" in full.back(b, ["memory"])["said"] and not list((tmp_path / "elsewhere").iterdir())


def test_once_a_day_and_only_if_something_changed(full):
    for hours in (0, 1, 8):
        backup.tick(full.vault, now=NOW + timedelta(hours=hours))
    assert [b.why for b in backup.here()] == ["daily"]
    backup.tick(full.vault, now=NOW + timedelta(days=1))                       # nothing's new
    assert len(backup.here()) == 1 and backup.record()["day"] == "2026-12-25"
    assert "Nothing had changed when I last looked, today at 9 AM" in backup.in_words("", NOW + timedelta(days=1))
    full.note("New.md", "x")
    backup.tick(full.vault, now=NOW + timedelta(days=2))
    assert len(backup.here()) == 2


def test_how_long_theyre_kept(pc):
    for d in range(80):
        pc.note("Daily.md", str(d))
        backup.tick(pc.vault, now=NOW + timedelta(days=d))
        if d % 10 == 0:
            pc.make("asked", NOW + timedelta(days=d, hours=1))
            pc.make("before", NOW + timedelta(days=d, hours=2))
    now = NOW + timedelta(days=79, hours=3)
    backup.tidy(now)
    have = backup.here()
    ages = [(now - b.made).days for b in have if b.why == "daily"]
    assert ages[:7] == list(range(7)) and len(ages) == 11 and 21 < ages[-1] <= 35
    assert len([b for b in have if b.why == "asked"]) == 5 and len([b for b in have if b.why == "before"]) == 3


def test_most_of_the_notes_gone_is_noticed_and_the_last_good_one_kept(pc):
    for i in range(20):
        pc.note(f"{i}.md", f"note {i}")
    backup.tick(pc.vault, now=NOW)
    good = backup.here()[0].name
    for i in range(3, 20):
        (pc.vault / f"{i}.md").unlink()
    at = NOW + timedelta(days=1)
    backup.tick(pc.vault, now=at)
    [told] = backup.waiting(at.timestamp())
    assert "from 20 to 3" in told.text and told.topic == "updates"
    for d in range(2, 60):
        pc.note("0.md", str(d))
        backup.tick(pc.vault, now=NOW + timedelta(days=d))
    assert good in {b.name for b in backup.here()} and not backup.waiting((NOW + timedelta(days=59)).timestamp())
    pc.back(backup.find(good), now=NOW + timedelta(days=60))
    assert len(pc.notes()) == 20


def test_your_folder_gets_the_same_and_keeps_what_isnt_from_here(full, tmp_path, monkeypatch):
    disk = tmp_path / "disk"
    disk.mkdir()
    backup.tick(full.vault, str(disk), NOW)
    [mine] = [p.name for p in disk.iterdir()]
    # a new PC with the same folder: what's in it is still there after its own have been made, tidied and copied
    new = Pc(tmp_path / "new", monkeypatch)
    for d in range(1, 30):
        new.note("x.md", str(d))
        backup.tick(new.vault, str(disk), NOW + timedelta(days=d))
    names = {p.name for p in disk.iterdir()}
    assert mine in names and names - {mine} == {b.name for b in backup.here()}
    both = backup.every(str(disk))
    assert [w for b, w in both if b.name == mine] == ["there"] and len(both) == len(names)
    new.back(backup.find(mine, str(disk)), ["memory"], now=NOW + timedelta(days=30))
    assert "03 - People/Priya.md" in new.notes()


def test_a_folder_that_isnt_there(full, tmp_path):
    gone = tmp_path / "usb"
    backup.tick(full.vault, str(gone), NOW)
    assert len(backup.here()) == 1 and "plugged in" in backup.record()["trouble"]
    assert not backup.waiting((NOW + timedelta(days=2)).timestamp())
    assert "two weeks" in backup.waiting((NOW + timedelta(days=15)).timestamp())[0].text
    gone.mkdir()
    backup.tick(full.vault, str(gone), NOW + timedelta(minutes=10))
    assert len(list(gone.iterdir())) == 1 and not backup.record()["trouble"] and not backup.waiting((NOW + timedelta(days=15)).timestamp())


def test_when_it_cant_be_made(full, monkeypatch):
    write, tries = backup._write, []

    def no(*a, **k):
        tries.append(a)
        raise OSError("no space left on device")
    monkeypatch.setattr(backup, "_write", no)
    for minutes in (0, 10, 50, 70):                                             # not over and over
        backup.tick(full.vault, now=NOW + timedelta(minutes=minutes))
    assert len(tries) == 2 and "couldn't make a backup" in backup.record()["why"] and not backup.here()
    assert "for days" in backup.waiting((NOW + timedelta(days=5)).timestamp())[0].text
    monkeypatch.setattr(backup, "_write", write)
    backup.tick(full.vault, now=NOW + timedelta(hours=3))
    assert backup.here() and not backup.record()["why"] and not backup.waiting((NOW + timedelta(days=1)).timestamp())


def test_putting_back_needs_the_backup_from_before(full, monkeypatch):
    b = full.make()
    full.note("03 - People/Priya.md", "as it is now")
    write = backup._write
    monkeypatch.setattr(backup, "_write", lambda path, items, head: (_ for _ in ()).throw(OSError("full")) if head["why"] == "before"
                        else write(path, items, head))
    with pytest.raises(backup.BackupError, match="Nothing was put back"):
        full.back(b)
    assert full.notes()["03 - People/Priya.md"] == "as it is now"


def test_a_file_too_big_is_left_out_and_named(full, monkeypatch):
    monkeypatch.setattr(backup, "MOST_BYTES", 40)
    full.note("film.mp4", "x" * 41)
    b = full.make()
    assert b.left == ["vault/film.mp4"] or "vault/film.mp4" in b.left
    assert "vault/film.mp4" not in b.files and "Left out, too big or in use" in backup.now_please(full.vault, now=NOW)


# ---- forgetting ---------------------------------------------------------------------------
def test_what_youve_forgotten_goes_from_them_too(full, tmp_path):
    disk, usb = tmp_path / "disk", tmp_path / "usb"
    disk.mkdir(), usb.mkdir()
    full.stores[2].change("Gifts", add=["a scarf for Priya", "a book"], now=NOW)
    full.note("Log.md", "# Log\n- Lunch with Priya\n- Fixed the sink\n")
    backup.tick(full.vault, str(usb), NOW)
    backup.tick(full.vault, str(disk), NOW + timedelta(minutes=5))              # another folder from now on
    usb.rename(tmp_path / "pulled out")
    index = memory.MemoryIndex(full.vault, tmp_path / "m.db")
    f = forget.find(index, "Priya")
    done = forget.forget(index, {"find": f.id, "items": list(range(1, len(f.things) + 1))})
    assert "couldn't" not in done.said
    [b] = backup.here()
    got = inside(b)
    assert not any(b"Priya" in x for x in got.values()) and not any("Priya" in n for n in got)
    assert got["vault/Log.md"] == b"# Log\n- Fixed the sink\n" and b"Thanks" in got["state/conversations/2026-12-23.jsonl"]
    assert b"a book" in got["state/lists.json"] and b.made == NOW.replace(microsecond=0)
    assert [p.read_bytes() for p in disk.iterdir()] == [b.path.read_bytes()]
    # the drive that wasn't there is put right when it is
    (tmp_path / "pulled out").rename(usb)
    assert any(b"Priya" in x for x in inside(backup._in(usb)[0]).values())
    backup.tick(full.vault, str(disk), NOW + timedelta(minutes=10))
    assert not any(b"Priya" in x for x in inside(backup._in(usb)[0]).values())
    # so putting one back doesn't bring it back
    full.back(b)
    assert not any("Priya" in t for t in full.notes().values())


def test_a_backup_that_cant_be_cleaned_is_said(full, tmp_path, monkeypatch):
    full.make()
    monkeypatch.setattr(backup, "_write", lambda *a: (_ for _ in ()).throw(OSError("in use")))
    index = memory.MemoryIndex(full.vault, tmp_path / "m.db")
    f = forget.find(index, "Priya")
    assert "couldn't be changed: a backup" in forget.forget(index, {"find": f.id, "items": [1]}).said


# ---- your folder, and what's said -----------------------------------------------------------
def test_which_folders_will_do(tmp_path):
    assert backup.check_folder("") == "" and backup.check_folder(f'"{tmp_path / "new one"}"') == str(tmp_path / "new one")
    assert (tmp_path / "new one").is_dir() and not list((tmp_path / "new one").iterdir())
    for bad in ("backups", str(config.ROOT / "state" / "x"), str(config.ROOT)):
        with pytest.raises(ValueError):
            backup.check_folder(bad)
    (tmp_path / "file").write_text("x")
    with pytest.raises(ValueError, match="can't write"):
        backup.check_folder(str(tmp_path / "file"))


def test_in_words(full):
    assert "No backup yet" in backup.in_words("", NOW)
    full.make()
    said = backup.in_words("", NOW + timedelta(hours=1))
    assert "today at 9 AM" in said and "3 notes" in said and "Health" in said


# ---- from the app, by voice and from the command line ------------------------------------------
@pytest.fixture
def served(full, monkeypatch, tmp_path):
    from test_phone import _app, _req
    a = _app(tmp_path, monkeypatch)
    full.use()                                                                  # (that made its own places for some of these)
    a.cfg.update(vault_dir=str(full.vault), backup_dir="", voice="bm_george", speed=1.0)
    a.store, a.routines, a.lists = full.stores
    a.server.publish = False
    a.server.start()

    def ask(path, body=None, code=200, token=True):
        host = f"127.0.0.1:{a.server.port}"
        st, out, _ = _req(a, "GET" if body is None else "POST", path, body, host=host,
                          headers={"Content-Type": "application/json", **({"X-Chronos-Token": a.server.token} if token else {})})
        assert st == code, out
        return json.loads(out) if out[:1] == b"{" else {}
    try:
        yield a, ask, full
    finally:
        a.server.stop()
        a.mouth.shutdown()


def test_from_the_health_page(served):
    a, ask, pc = served
    assert ask("/api/health")["backup"]["newest"] is None
    assert "Backed up: 3 notes" in ask("/api/backups/make", {})["said"]
    [b] = ask("/api/backups")["backups"]
    assert b["why"] == "asked" and b["counts"]["memory"] == 3 and ask("/api/health")["backup"]["newest"]["name"] == b["name"]
    pc.note("03 - People/Priya.md", "oops")
    pc.stores[2].change("Shopping", delete=True, now=a.now())
    from urllib.parse import quote
    look = ask("/api/backups/look?name=" + quote(b["name"]))
    assert {p["key"]: p["items"] for p in look["parts"]}["memory"] == [{"id": "03 - People/Priya.md", "text": "03 - People/Priya", "how": "different"}]
    assert {i["text"] for p in look["parts"] if p["key"] == "settings" for i in p["items"]} >= {"Voice", "Speaking rate"}
    out = ask("/api/backups/put_back", {"name": b["name"], "parts": ["memory", "settings"]})
    assert "1 note" in out["said"] and "peanuts" in pc.notes()["03 - People/Priya.md"] and not pc.stores[2].all()
    assert a.cfg["speed"] == 1.3 and json.loads(config.CONFIG_PATH.read_text())["speed"] == 1.3
    assert "out of date" in a.told[-1]
    before = a.bus.version
    ask("/api/backups/put_back", {"name": b["name"], "parts": ["day"], "only": []})
    assert pc.stores[2].all() and a.bus.version > before
    ask("/api/backups/put_back", {"name": "../../chronos.json", "parts": ["day"]}, code=409)
    ask("/api/backups/look?name=nope", code=404)
    ask("/api/backups/nonsense", {}, code=404)
    ask("/api/backups/put_back", {"name": b["name"], "parts": ["memory"]}, code=403, token=False)


def test_the_setting_is_checked(served, tmp_path):
    a, ask, _ = served
    assert "whole address" in json.dumps(ask("/api/settings", {"key": "backup_dir", "value": "backups"}, code=400))
    assert ask("/api/settings", {"key": "backup_dir", "value": str(tmp_path / "usb")})["applied"] == "live"
    assert "a copy in" in ask("/api/backups/make", {})["said"] and list((tmp_path / "usb").iterdir())


def test_settings_that_say_theyre_live_are(served):
    from chronos import api
    a, _, _ = served
    d = api.DesktopApi(a)
    assert not [k for k, s in api.SETTINGS.items() if s[3] == "live" and k not in ("voice", "speed", "mic_mode", "words") and not d._apply(k, a.cfg.get(k))]


def test_by_voice(full, monkeypatch):
    import asyncio

    from chronos import risk, tools
    monkeypatch.setitem(tools.CFG, "vault_dir", str(full.vault))
    monkeypatch.setitem(tools.CFG, "backup_dir", "")
    say = lambda **ti: asyncio.run(tools.back_up.handler(ti))["content"][0]["text"]
    assert "No backup yet" in say() and not backup.here()
    assert "Backed up: 3 notes" in say(make=True) and "The newest is from" in say()
    assert risk.classify("mcp__chronos__back_up", {}, vault_dir="v").tier == "low"
    names = {t.name for t in tools.ROUTINE_TOOLS}
    assert "back_up" not in names and not any("restore" in t.name for t in tools.ALL_TOOLS)


def test_from_the_command_line(full, monkeypatch, capsys):
    from chronos import __main__ as main
    monkeypatch.setattr(config, "STATE_DIR", backup.STATE_DIR)
    d = json.loads(config.CONFIG_PATH.read_text())
    config.CONFIG_PATH.write_text(json.dumps({**d, "vault_dir": str(full.vault), "timezone": "America/Denver"}))
    says = iter([])
    monkeypatch.setattr("builtins.input", lambda q: next(says))
    assert main.cmd_restore(None) == 1 and "No backups found" in capsys.readouterr().out
    assert main.cmd_backup(None) == 0
    full.note("03 - People/Priya.md", "oops")
    config.save_key("speed", 1.0)
    for typed, note, speed in ((["", ], "oops", 1.0), (["1", ""], "oops", 1.0), (["9"], "oops", 1.0), (["1", "2"], "oops", 1.3), (["2", "2"], "# Priya", 1.3)):
        says = iter(typed)
        main.cmd_restore(None)
        assert full.notes()["03 - People/Priya.md"].startswith(note) and config.load()["speed"] == speed, (typed, capsys.readouterr().out)
    assert "Put back" in capsys.readouterr().out


def test_one_you_asked_for_ends_the_warning(full):
    backup._note(tried=NOW.timestamp(), why="I couldn't make a backup: the disk is full.")
    assert backup.now_please(full.vault, now=NOW + timedelta(minutes=5)).startswith("Backed up")
    assert not backup.page("", NOW)["trouble"]


def test_looking_at_health_loads_nothing_big(served, tmp_path, monkeypatch):
    """PyTorch takes ten seconds from a cold disk, and graphics memory."""
    import sys
    _, ask, _ = served
    (tmp_path / "torch.py").write_text("raise AssertionError('loaded for the Health page')")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    assert "gpu" not in ask("/api/health") and "torch" not in sys.modules
    # with the voice running on it, the numbers are there
    import types
    cuda = types.SimpleNamespace(is_available=lambda: True, mem_get_info=lambda: (6 * 2**30, 8 * 2**30), memory_reserved=lambda: 2**30,
                                 get_device_name=lambda n: "A card")
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(cuda=cuda))
    assert ask("/api/health")["gpu"] == {"name": "A card", "used_mb": 2048, "total_mb": 8192, "chronos_mb": 1024}
