"""Where a remembered fact came from, what's unconfirmed, and what's out of date."""
import time
from datetime import date, timedelta

import pytest

from chronos import memory, review

YESTERDAY, TOMORROW = (date.today() + timedelta(days=d) for d in (-1, 1))


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    v.mkdir()
    (v / "Work.md").write_bytes(f"# Work\r\n\r\n- Shifts at the cafe\r\n- Covering for Ana (until {YESTERDAY})\r\n"
                                f"- Evening shifts (until {TOMORROW})\r\n- Wants to be a chef (unconfirmed)\r\n".encode())
    return v


# ---- pieces ------------------------------------------------------------------------------------

def test_every_piece_knows_its_lines():
    text = ("---\ntype: x\n---\n# Title\n\nA paragraph\nover two lines.\n\n## Part\n- one\n  more of one\n  - under one\n- two\n"
            "\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```\ncode here\n```\n")
    got = memory.pieces(text)
    lines = text.splitlines()
    for p in got:
        assert "\n".join(lines[p.start:p.end]) == p.text
    assert [(p.head, p.words) for p in got] == [
        ("Title", "A paragraph over two lines."), ("Part", "one more of one"), ("Part", "under one"), ("Part", "two"),
        ("Part", "| a | b |"), ("Part", "| 1 | 2 |"), ("Part", "``` code here ```")]
    assert got[1].tail == got[2].end and got[2].tail == got[2].end


def test_end_dates_are_read_from_the_line_or_the_whole_note():
    p = memory.pieces("- a (until 2026-01-05)\n- b (valid until: 2026-02-01)\n- c (until next week)\n- d (until 2026-13-40)\n")
    assert [x.until for x in p] == ["2026-01-05", "2026-02-01", "", ""]
    assert not p[0].over("2026-01-05") and p[0].over("2026-01-06")          # its last day still counts
    assert [x.until for x in memory.pieces("---\nuntil: 2026-01-05\n---\n- a\n- b (until 2026-03-01)\n")] == ["2026-01-05", "2026-03-01"]


def test_out_of_date_is_marked_and_comes_last(vault, tmp_path):
    (vault / "Rota.md").write_text("# Rota\n\nCovering the bar with Ana on Sundays.\n")
    hits = memory.MemoryIndex(vault, db=tmp_path / "m.db", conversations=tmp_path / "c").search("covering Ana")
    assert [(h["title"], bool(h["over"])) for h in hits] == [("Rota", False), ("Work", True)]
    assert f"OUT OF DATE: it was only true until {YESTERDAY}" in memory.format_hits(hits)


def test_a_fact_goes_out_of_date_without_anyone_touching_the_note(vault, tmp_path, monkeypatch):
    ix = memory.MemoryIndex(vault, db=tmp_path / "m.db", conversations=tmp_path / "c")
    assert not ix.search("evening shifts")[0]["over"]

    class Later(date):
        @classmethod
        def today(cls):
            return date.today() + timedelta(days=3)
    monkeypatch.setattr(memory, "date", Later)
    ix._fresh_at = 0
    assert ix.search("evening shifts")[0]["over"] == TOMORROW.isoformat()


# ---- where it came from ----------------------------------------------------------------------------

def write(vault, name, text, **how):
    w = review.Watch(vault)
    ti = {"file_path": str(vault / name)}
    w.before("1", "Write", ti)
    (vault / name).write_text(text)
    w.after("1", **{"by": "conversation", "outside": "", **how})


def test_new_lines_are_remembered_with_how_they_were_learned(vault):
    write(vault, "Tom.md", "# Tom\n\n- Landlord\n")
    write(vault, "Tom.md", "# Tom\n\n- Landlord\n- New bank details: 123\n", by="checkpoint",
          outside="mcp__claude_ai_Gmail__get_thread")
    got = review.look(vault)["learned"]
    assert {(i["text"], i["by"], i["outside"]) for i in got} == {
        ("- New bank details: 123", "checkpoint", "your email"), ("- Landlord", "conversation", "")}
    assert "the conversation also read your email" in review.told(vault)      # a summary covers all of it
    write(vault, "Tom.md", "# Tom\n\n- Moves in May\n", outside="Read")
    assert "Moves in May  [" in review.told(vault) and "just after reading a file" in review.told(vault)
    assert "bank" not in review.LOG.path.read_text()                       # the words themselves aren't copied


def test_a_line_thats_gone_isnt_listed(vault):
    write(vault, "Tom.md", "- Landlord\n")
    (vault / "Tom.md").write_text("- Something you wrote yourself\n")
    assert review.look(vault)["learned"] == []


def test_only_notes_in_the_vault_count(vault, tmp_path):
    for tool, path in (("Read", vault / "Work.md"), ("Write", tmp_path / "elsewhere.md"), ("Write", vault / "x.txt"),
                       ("Edit", vault / ".." / "out.md")):
        assert review.target(tool, {"file_path": str(path)}, vault) is None
    assert review.target("Edit", {"file_path": str(vault / "Work.md")}, vault)


def test_unsure_and_out_of_date_and_saying_so(vault):
    got = review.look(vault)
    assert [i["text"] for i in got["unsure"]] == ["- Wants to be a chef (unconfirmed)"]
    assert [i["until"] for i in got["over"]] == [YESTERDAY.isoformat()]
    assert review.confirm(vault, "Work.md", got["unsure"][0]["text"], "unsure")
    assert review.confirm(vault, "Work.md", got["over"][0]["text"], "over")
    assert (vault / "Work.md").read_bytes() == (f"# Work\r\n\r\n- Shifts at the cafe\r\n- Covering for Ana\r\n"
                                                f"- Evening shifts (until {TOMORROW})\r\n- Wants to be a chef\r\n").encode()
    assert not review.confirm(vault, "Work.md", "- never there (unconfirmed)", "unsure")
    assert review.told(vault).startswith("Nothing's unconfirmed")


def test_confirming_doesnt_make_it_new(vault):
    assert review.fingerprint("- Wants to be a **chef** (unconfirmed)") == review.fingerprint("- Wants to be a chef")


def test_old_records_go(vault, monkeypatch):
    write(vault, "Tom.md", "- Landlord\n")
    review.LOG.tidy()
    assert review.LOG.between(0, time.time() + 1)
    later = time.time() + review.KEEP_S + 60
    monkeypatch.setattr(review.time, "time", lambda: later)
    review.LOG.tidy()
    assert not review.LOG.between(0, later)
