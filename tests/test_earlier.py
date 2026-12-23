"""What a note said before it was changed: kept for a month, put back from the
Memory page, and gone when it's forgotten."""
import json
import os
import time

import pytest

from chronos import earlier, forget, memory, review
from test_flow import chronos  # noqa: F401


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    (v / "03 - People").mkdir(parents=True)
    (v / "Car.md").write_bytes(b"# Car\r\n\r\nMOT is due in March.\r\n")
    (v / "03 - People" / "Priya.md").write_text("# Priya\n\n- Has a parrot\n- Birthday 9 May\n")
    return v


def writes(vault, name, text, by="conversation", tool="Write"):
    w = review.Watch(vault)
    w.before("1", tool, {"file_path": str(vault / name)})
    if text is not None:
        (vault / name).write_text(text)
    w.after("1", by=by, outside="")


def test_a_careless_write_can_be_undone(vault):
    writes(vault, "Car.md", "# Car\n")
    [was] = earlier.of("Car.md")
    assert was["by"] == "conversation" and abs(was["t"] - time.time()) < 5
    assert earlier.read("Car.md", was["id"]) == "# Car\r\n\r\nMOT is due in March.\r\n"
    assert earlier.of("car.md") == [was] and earlier.of("Other.md") == []
    assert earlier.read("Other.md", was["id"]) is None and earlier.read("Car.md", "../../x") is None


def test_only_real_changes_are_kept(vault):
    writes(vault, "Car.md", None)                         # the edit failed
    writes(vault, "New.md", "hello")                      # there was nothing before
    writes(vault, "New.md", "")                           # emptied
    writes(vault, "New.md", "hello again")                # and from nothing: nothing to keep
    writes(vault, "../outside.md", "not a note of mine")
    assert not earlier.of("Car.md") and [earlier.read("New.md", x["id"]) for x in earlier.of("New.md")] == ["hello"]
    for text in ("a", "hello", "a"):                      # back and forth
        writes(vault, "New.md", text)
    assert [earlier.read("New.md", x["id"]) for x in earlier.of("New.md")] == ["hello", "a", "hello again", "hello"]


def test_not_for_ever_and_not_without_end(vault, monkeypatch):
    monkeypatch.setattr(earlier, "EACH", 5)
    for i in range(9):
        writes(vault, "Car.md", f"version {i}")
    assert [earlier.read("Car.md", x["id"]) for x in earlier.of("Car.md")] == [f"version {i}" for i in (7, 6, 5, 4, 3)]
    old = sorted(earlier.FOLDER.iterdir())[0]
    os.utime(old, (time.time() - earlier.KEEP_S - 60,) * 2)
    earlier.tidy()
    assert len(earlier.of("Car.md")) == 4


def test_a_damaged_copy_or_a_full_disk_stops_nothing(vault, monkeypatch):
    writes(vault, "Car.md", "one")
    next(earlier.FOLDER.iterdir()).write_text("{")
    assert earlier.of("Car.md") == []
    writes(vault, "Car.md", "two")
    assert [earlier.read("Car.md", x["id"]) for x in earlier.of("Car.md")] == ["one"]

    def full(*a):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(earlier, "_write_through", full)
    writes(vault, "Car.md", "three")                      # the note itself is what matters
    assert (vault / "Car.md").read_text() == "three" and len(review.LOG._read()) == 3


def test_forgetting_reaches_the_copies(vault, tmp_path):
    writes(vault, "Car.md", "# Car\n\nPriya borrowed it. The parrot came too.\n")
    writes(vault, "Car.md", "# Car\n\nMOT is done.\n")
    writes(vault, "03 - People/Priya.md", "# Priya\n\n- Birthday 9 May\n- Allergic to peanuts\n")
    writes(vault, "Boat.md", "# Boat\n")
    writes(vault, "Boat.md", "# Boat\n\nSold.\n")
    index = memory.index_for(vault)
    f = forget.find(index, "Priya")
    forget.forget(index, {"find": f.id})
    left = " ".join(p.read_text(encoding="utf-8") for p in earlier.FOLDER.iterdir())
    assert "priya" not in left.lower() and "parrot" not in left
    assert len(earlier.of("Car.md")) == 1 and len(earlier.of("Boat.md")) == 1      # the others are still there


def test_forgetting_one_line_takes_that_notes_copies(vault):
    """What it said before still has the line, however short it is."""
    writes(vault, "03 - People/Priya.md", "# Priya\n\n- Has a parrot\n- Birthday 9 May\n- 44\n")
    index = memory.index_for(vault)
    forget.forget(index, forget.pick(index, "lines", "03 - People/Priya.md", text="- Birthday 9 May"))
    assert earlier.of("03 - People/Priya.md") == []


def test_the_memory_page(chronos, vault):  # noqa: F811
    from chronos.api import ApiError
    chronos.cfg["vault_dir"] = str(vault)
    api = chronos.server.api
    note = api.get("/api/memory/file", {"path": "Car.md"})
    api.post("/api/memory/file", {"path": "Car.md", "text": "# Car\n\nSold it.\n", "mtime": note["mtime"]})
    [was] = api.get("/api/memory/earlier", {"path": "Car.md"})["earlier"]
    assert was["by"] == "you"
    assert "MOT is due" in api.get("/api/memory/earlier", {"path": "Car.md", "id": was["id"]})["text"]
    with pytest.raises(ApiError, match="gone"):
        api.get("/api/memory/earlier", {"path": "Car.md", "id": "nope"})
    with pytest.raises(ApiError, match="outside"):
        api.get("/api/memory/earlier", {"path": "../../x.md"})


def test_what_is_kept_is_whole_json(vault):
    writes(vault, "Car.md", "x")
    [p] = earlier.FOLDER.iterdir()
    assert set(json.loads(p.read_text(encoding="utf-8"))) == {"note", "t", "by", "text"} and p.suffix == ".json"
