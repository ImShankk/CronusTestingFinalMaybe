"""Organising files: the plan, the one question, the move and the way back.
Everything happens in a temp folder standing in for your user folder."""
import asyncio
import os
import sys

import pytest

from chronos import approvals, files, gate, risk, tasks, tools
from chronos.files import FilesError

WIN = sys.platform == "win32"


@pytest.fixture
def down(tmp_path, monkeypatch):
    """A Downloads folder with the usual mess in it."""
    home = tmp_path / "home"
    d = home / "Downloads"
    d.mkdir(parents=True)
    monkeypatch.setattr(risk, "_home", lambda: home)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    for n in ("invoice march.pdf", "Invoice April.PDF", "cat.jpg", "dog.png", "setup.exe", "notes.txt", "film.mp4.crdownload"):
        (d / n).write_text(n)
    (d / "Old project").mkdir()
    (d / "Old project" / "a.txt").write_text("a")
    (d / ".hidden").write_text("h")
    return d


GROUPS = [{"files": ["*.pdf"], "to": "PDFs"}, {"files": ["cat.jpg", "dog.png"], "to": "Pictures"}]


def tree(d):
    return {str(p.relative_to(d)): p.read_text() for p in d.rglob("*") if p.is_file()}


def plan(d, groups=GROUPS, **k) -> int:
    return int(files.plan(str(d), groups, **k).split(",")[0].split()[1])


def test_looking_lists_whats_there_newest_first_without_hidden_files(down):
    os.utime(down / "cat.jpg", (2_000_000_000, 2_000_000_000))
    said = files.list_folder(str(down)).splitlines()
    assert "7 files" in said[0] and "1 folders" in said[0] and ".pdf 2" in said[0]
    assert said[1] == "[folder] Old project" and said[2].startswith("cat.jpg")
    assert not any(".hidden" in l for l in said)
    assert "cat" not in files.list_folder("~/Downloads", "*.pdf")
    with pytest.raises(FilesError, match="no folder"):
        files.list_folder(str(down / "nope"))
    with pytest.raises(FilesError, match="another machine"):
        files.list_folder("\\\\server\\share")


def test_a_plan_touches_nothing_and_shows_everything(down):
    before = tree(down)
    said = files.plan(str(down), GROUPS, "Tidy up")
    assert tree(down) == before and not (down / "PDFs").exists() and not files.LOG.path.exists()
    assert "4 files would move" in said and "To PDFs, a new folder (2): Invoice April.PDF, invoice march.pdf" in said


def test_the_plan_is_carried_out_and_put_back(down):
    before = tree(down)
    n = plan(down)
    said = files.move(n)
    assert "Moved all 4" in said
    assert (down / "PDFs" / "invoice march.pdf").read_text() == "invoice march.pdf"
    assert (down / "Pictures" / "cat.jpg").exists() and not (down / "cat.jpg").exists()
    with pytest.raises(FilesError, match="no such plan"):
        files.move(n)                                     # once only
    assert "Put 4 back" in files.undo()
    assert tree(down) == before and not (down / "PDFs").exists() and not (down / "Pictures").exists()
    with pytest.raises(FilesError, match="nothing to put back"):
        files.undo()


def test_nothing_is_ever_overwritten(down):
    (down / "PDFs").mkdir()
    (down / "PDFs" / "invoice march.pdf").write_text("the other one")
    said = files.plan(str(down), GROUPS)
    assert "invoice march.pdf (there's already a invoice march.pdf in PDFs)" in said
    n = plan(down)
    (down / "PDFs" / "Invoice April.PDF").write_text("arrived since the plan")
    out = files.move(n)
    assert "Moved 2 of 3" in out and "Invoice April.PDF (something with that name is there now)" in out
    assert (down / "PDFs" / "Invoice April.PDF").read_text() == "arrived since the plan"
    assert (down / "Invoice April.PDF").exists()
    # and coming back: its old place has been taken
    (down / "cat.jpg").write_text("a new cat")
    out = files.undo()
    assert "Put 1 back" in out and "cat.jpg (something with that name is there now)" in out
    assert (down / "cat.jpg").read_text() == "a new cat" and (down / "Pictures" / "cat.jpg").read_text() == "cat.jpg"
    (down / "cat.jpg").unlink()
    assert "Put 1 back" in files.undo()                   # with the way clear, the rest can still go back


def test_two_files_cant_land_on_each_other(down):
    (down / "Old project" / "cat.jpg").write_text("another")
    said = files.plan(str(down), [{"files": ["cat.jpg", "Old project/cat.jpg"], "to": "Pictures"}])
    assert "1 file would move" in said and "there's already a cat.jpg" in said


def test_a_file_that_changed_since_the_plan_is_left_alone(down):
    n = plan(down)
    (down / "cat.jpg").write_text("edited meanwhile")
    (down / "dog.png").unlink()
    out = files.move(n)
    assert "cat.jpg (it changed since the plan)" in out and "dog.png (it isn't there any more)" in out
    assert (down / "cat.jpg").exists()


def test_a_crash_halfway_can_still_be_undone(down, monkeypatch):
    before = tree(down)
    real, calls = files._shift, []

    def dies(a, b):
        if len(calls) == 2:
            raise KeyboardInterrupt                        # the power goes
        calls.append(a)
        real(a, b)
    monkeypatch.setattr(files, "_shift", dies)
    with pytest.raises(KeyboardInterrupt):
        files.move(plan(down))
    monkeypatch.setattr(files, "_shift", real)
    assert files.recent()[0]["state"] == "cut off halfway" and files.recent()[0]["can_undo"] == 2
    assert "Put 2 back" in files.undo()
    assert tree(down) == before


def test_stopping_partway_leaves_the_rest_and_says_so(down):
    seen = []
    out = files.move(plan(down), lambda: len(seen) >= 2 or seen.append(1))
    assert "Moved 2 of 4" in out and "stopped before this one" in out
    assert "Put 2 back" in files.undo()


def test_patterns_mean_ordinary_finished_files(down):
    said = files.plan(str(down), [{"files": ["*"], "to": "Everything"}])
    assert "6 files would move" in said and "crdownload" not in said and "Old project" not in said
    said = files.plan(str(down), [{"files": [".hidden", "film.mp4.crdownload", "nope.txt", "cat.jpg"], "to": "X"}])
    assert "it's hidden" in said and "still downloading" in said and "it isn't there" in said


def test_a_rename_keeps_its_ending_and_its_place(down):
    n = plan(down, [{"files": ["notes.txt"], "rename": "Shopping list.txt"}])
    assert gate.describe("mcp__chronos__move_files", {"plan": n})[0] == "rename notes.txt to Shopping list.txt"
    files.move(n)
    assert (down / "Shopping list.txt").read_text() == "notes.txt"
    n = plan(down, [{"files": ["cat.jpg"], "rename": "Cat.jpg"}])       # only the capitals
    files.move(n)
    assert "Cat.jpg" in os.listdir(down)
    for bad, why in (("notes.exe", "same ending"), ("../out.png", "can't be a file name"), ("a:b.png", "can't be a file name")):
        with pytest.raises(FilesError, match=why):
            files.plan(str(down), [{"files": ["dog.png"], "rename": bad}])
    with pytest.raises(FilesError, match="one file at a time"):
        files.plan(str(down), [{"files": ["*.png"], "rename": "x.png"}])


def test_what_must_stay_put_stays_put(down, tmp_path, monkeypatch):
    home, vault = down.parent, tmp_path / "vault"
    for d in (vault, home / ".ssh", home / "Documents", home / "work" / ".git"):
        d.mkdir(parents=True)
    (home / "Documents" / "a.txt").write_text("a")
    (home / ".ssh" / "id_rsa").write_text("k")
    (down / "passwords.txt").write_text("p")
    (down / "CLAUDE.md").write_text("c")
    v = str(vault)
    for folder in (home / ".ssh", vault, files.ROOT, files.ROOT / "state", files.ROOT.parent, home.parent,
                   home / "work" / ".git"):
        with pytest.raises(FilesError):
            files.plan(str(folder), [{"files": ["*"], "to": "x"}], vault=v)
    for to in (home / ".ssh", vault, files.ROOT / "chronos", "\\\\server\\share", "../../.."):
        with pytest.raises(FilesError):
            files.plan(str(down), [{"files": ["*.pdf"], "to": str(to)}], vault=v)
    said = files.plan(str(down), [{"files": ["passwords.txt", "CLAUDE.md", "../Documents/a.txt", "cat.jpg"], "to": "x"}], vault=v)
    assert "1 file would move" in said and said.count("settings file, or Chronos's own") == 2 and "it isn't in Downloads" in said
    (home / "OneDrive" / "Documents").mkdir(parents=True)
    with pytest.raises(FilesError, match="Windows' own folders"):
        files.plan(str(home / "OneDrive"), [{"files": ["Documents"], "to": "x"}], vault=v)
    with pytest.raises(FilesError, match="need it where it is"):
        files.plan(str(home), [{"files": ["Documents"], "to": "x"}], vault=v)


def test_a_link_isnt_followed(down, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    try:
        (down / "link").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    except OSError:
        pytest.skip("this PC doesn't allow making links")
    assert "shortcut to somewhere else" in files.plan(str(down), [{"files": ["link", "cat.jpg"], "to": "x"}])


def test_a_whole_folder_moves_and_comes_back(down):
    n = plan(down, [{"files": ["Old project"], "to": "Archive"}])
    assert risk.classify("mcp__chronos__move_files", {"plan": n}, vault_dir="v").tier == "high"
    files.move(n)
    assert (down / "Archive" / "Old project" / "a.txt").exists()
    files.undo()
    assert (down / "Old project" / "a.txt").exists() and not (down / "Archive").exists()
    with pytest.raises(FilesError, match="inside itself"):
        files.plan(str(down), [{"files": ["Old project"], "to": "Old project/x"}])


def test_to_another_drive_the_copy_is_checked_first(down, tmp_path, monkeypatch):
    if WIN:
        pytest.skip("Windows does this itself (MoveFileEx)")
    real = os.rename

    def other_drive(a, b):
        raise OSError(18, "Invalid cross-device link")
    monkeypatch.setattr(files.os, "rename", other_drive)
    files._shift(down / "cat.jpg", down / "moved.jpg")
    assert (down / "moved.jpg").read_text() == "cat.jpg" and not (down / "cat.jpg").exists()
    with pytest.raises(FilesError, match="another drive"):
        files._shift(down / "Old project", down / "p2")
    import filecmp
    monkeypatch.setattr(filecmp, "cmp", lambda *a, **k: False)
    with pytest.raises(FilesError, match="didn't match"):
        files._shift(down / "dog.png", down / "d2.png")
    assert (down / "dog.png").exists() and not (down / "d2.png").exists()
    monkeypatch.setattr(files.os, "rename", real)


@pytest.mark.skipif(not WIN or not os.environ.get("GITHUB_ACTIONS"), reason="needs a spare second drive")
def test_a_real_move_to_another_drive_and_back(down):
    import shutil
    other = files.ROOT.anchor + "chronos-move-test"
    if files.ROOT.drive == down.drive:
        pytest.skip("only one drive here")
    os.makedirs(other)
    try:
        mark = "[ZoneTransfer]\nZoneId=3"
        (down / "setup.exe:Zone.Identifier").write_text(mark)          # Windows' note that it came from the internet
        n = plan(down, [{"files": ["setup.exe", "Old project"], "to": other}])
        out = files.move(n)
        assert "Moved 1 of 2" in out and "a whole folder can't be moved to another drive" in out
        assert not (down / "setup.exe").exists() and open(other + "/setup.exe:Zone.Identifier").read() == mark
        assert "Put 1 back" in files.undo() and (down / "setup.exe").read_text() == "setup.exe"
    finally:
        shutil.rmtree(other)


@pytest.mark.skipif(not WIN, reason="Windows only")
def test_a_file_thats_open_elsewhere_is_left_and_reported(down):
    n = plan(down)
    with open(down / "cat.jpg"):                           # Windows won't move a file that's open
        out = files.move(n)
    assert "cat.jpg (it's open in another program)" in out and (down / "cat.jpg").exists()


# ---- permission ----------------------------------------------------------------------------

def judge(name, ti):
    return risk.classify(f"mcp__chronos__{name}", ti, vault_dir="v")


def test_many_files_are_always_asked_about_and_one_is_ordinary(down):
    many, one = plan(down), plan(down, [{"files": ["cat.jpg"], "to": "Pictures"}])
    r = judge("move_files", {"plan": many})
    assert r.tier == "high" and risk.decide(r, auto=True) == "ask"
    assert judge("move_files", {"plan": one}).tier == "medium"
    assert judge("move_files", {"plan": 999}).tier == judge("move_files", {}).tier == "high"
    for ti in ({"plan": one}, {"plan": many}):
        assert approvals.kind("mcp__chronos__move_files", ti, judge("move_files", ti)) is None
    assert approvals.kind("mcp__chronos__undo_files", {}, judge("undo_files", {})) is None
    for name in ("list_folder", "plan_files"):
        assert judge(name, {}).tier == "low" and risk.outside(f"mcp__chronos__{name}", {}, "v")


def test_the_question_says_how_many_and_where_with_the_whole_list(down):
    n = plan(down)
    said, detail = gate.describe("mcp__chronos__move_files", {"plan": n})
    assert said == "move 4 files in Downloads into PDFs and Pictures"
    assert "Invoice April.PDF" in detail and "dog.png" in detail
    files.move(n)
    assert gate.describe("mcp__chronos__move_files", {"plan": n}, after=True)[0] == said      # for the record afterwards
    assert gate.refusal("mcp__chronos__move_files", {"plan": n})                               # but not again
    said, detail = gate.describe("mcp__chronos__undo_files", {})
    assert said.startswith("put 4 things back where they were") and "cat.jpg" in detail
    assert not gate.refusal("mcp__chronos__undo_files", {}) and gate.refusal("mcp__chronos__undo_files", {"move": 9})


def test_a_task_needs_leave_to_move_files(down):
    n = plan(down)
    r = judge("move_files", {"plan": n})
    ask = lambda needs, **k: tasks.judge("mcp__chronos__move_files", r, **{**dict(
        needs=needs, outside=False, auto=True, remembered=True, approved=True, at_pc=False), **k})[0]
    assert ask([]) == "deny" and ask(["computer"]) == "deny" and ask(["files"]) == "ask"
    assert tasks.need_for("mcp__chronos__list_folder", judge("list_folder", {})) == ""


def test_the_tools_themselves(down):
    call = lambda t, **ti: asyncio.run(t.handler(ti))
    text = lambda r: r["content"][0]["text"]
    assert "7 files" in text(call(tools.list_folder, folder=str(down)))
    said = text(call(tools.plan_files, folder=str(down), groups=GROUPS, title="Tidy"))
    n = int(said.split(",")[0].split()[1])
    assert "Moved all 4" in text(call(tools.move_files, plan=n))
    assert "Put 4 back" in text(call(tools.undo_files))
    assert call(tools.undo_files)["is_error"] and call(tools.plan_files, folder="nowhere", groups=[])["is_error"]
    assert call(tools.plan_files, folder=str(down), groups="everything")["is_error"]


def test_the_quick_check_says_the_same_as_the_full_one(down, tmp_path):
    home, vault = down.parent, down.parent / "Documents" / "vault"
    folders = [home, down, home / "Documents", vault, vault / "People", home / ".ssh", home / ".claude", home / ".git" / "hooks",
               home / "credentials", files.ROOT, files.ROOT / "chronos", files.ROOT / "state", home / "AppData" / "Roaming" / "x"]
    names = ["a.txt", ".claude.json", "photo.JPG", "CLAUDE.md", "claude.md", "AGENTS.md", "settings.json", ".mcp.json", ".env", ".env.example", "id_rsa",
             "server.pem", "passwords.xlsx", "secrets.txt", "token.json", "cookies", ".bashrc", "profile.ps1", ".gitconfig", "notes.md"]
    places = {}
    for d in folders:
        for n in names:
            p = d / n
            assert bool(files._guarded_file(p, str(vault), places)) == bool(files._guarded(p, str(vault))), p
    assert not files._guarded_file(home / "Documents" / "a.txt", str(vault), {})       # beside the vault is fine


def test_a_very_full_folder_is_quick(down):
    import time
    for i in range(995):
        (down / f"scan {i:04}.tif").write_text("x")
    t = [time.perf_counter()]
    lap = lambda: (t.append(time.perf_counter()), round(t[-1] - t[-2], 1))[1]
    n = plan(down, [{"files": ["*.tif"], "to": "Scans"}])
    took = [lap()]
    assert "Moved all 995" in files.move(n)
    took.append(lap())
    assert "Put 995 back" in files.undo()
    took.append(lap())
    print("plan, move, undo:", took)
    assert max(took) < 15
    (down / "a.txt").write_text("x")
    for i in range(files.MAX_FILES):
        (down / f"more {i}.dat").write_text("x")
    with pytest.raises(FilesError, match="at most 1000"):
        plan(down, [{"files": ["*"], "to": "All"}])


def test_the_record_keeps_the_last_moves_and_survives_damage(down):
    for i in range(files.KEEP_MOVES + 3):
        n = plan(down, [{"files": ["cat.jpg"], "to": "Pictures"}])
        files.move(n)
        files.undo()
    assert len(files.LOG.all()) == files.KEEP_MOVES and files.recent(3)[0]["id"] == files.KEEP_MOVES + 3
    files.move(plan(down))
    files.LOG.path.write_text("{ broken")
    assert "Put 4 back" in files.undo() and files.LOG.restored()["from_backup"]


def test_the_app_lists_moves_and_puts_them_back(down):
    from chronos.api import ApiError, DesktopApi
    api = DesktopApi(None)
    assert api.get("/api/moves", {}) == {"moves": []}
    files.move(plan(down, title="Tidy Downloads"))
    m = api.get("/api/moves", {})["moves"][0]
    assert (m["title"], m["folder"], m["n"], m["can_undo"]) == ("Tidy Downloads", "Downloads", 4, 4)
    assert ["cat.jpg", "Pictures", "moved"] in m["moves"]
    assert "Put 4 back" in api.post("/api/moves/undo", {"id": m["id"]})["said"]
    assert api.get("/api/moves", {})["moves"][0]["can_undo"] == 0
    with pytest.raises(ApiError) as e:
        api.post("/api/moves/undo", {"id": m["id"]})
    assert e.value.code == 409
    with pytest.raises(ApiError):
        api.post("/api/moves/undo", {})
