"""The memory index: search over notes and conversations, kept in step with
the files, never trusted over them, and rebuilt if it breaks."""
import json
import os
import time

import pytest

from chronos import memory
from chronos.memory import MemoryIndex, chunk_note, fts_query, parse_frontmatter


def note(vault, rel, text):
    p = vault / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    note(v, "02 - Projects/Chronos.md", "---\nstatus: active\nproject: chronos\ntype: reference\n---\n"
         "# Chronos\nThe assistant.\n\n## Key decisions\n- Voice engine: Kokoro on the graphics card.\n"
         "- Permission gate asks out loud.\n\n## Open\n- Pick a British voice by ear.\n")
    note(v, "03 - People/Sam Rivera.md", "---\nstatus: active\nproject: personal\n---\n"
         "# Sam Rivera\nShank's climbing partner. Prefers early mornings.\n")
    note(v, "01 - Daily Notes/12 - December 2026/2026-12-20.md",
         "# Sunday\n## Session 1\n### Decisions\n- Decided to move reminders to the tray.\n")
    note(v, "01 - Daily Notes/Daily Note Template.md", "# Weekday\n## Session 1\n### Decisions\n- \n")
    note(v, ".obsidian/workspace.md", "secret layout climbing")
    conv = tmp_path / "conversations"
    conv.mkdir()
    lines = [{"t": time.mktime((2026, 12, 19, 21, 5, 0, 0, 0, -1)), "you": "remind me about the dentist",
              "chronos": "Set for nine tomorrow.", "tools": []},
             {"t": time.mktime((2026, 12, 19, 21, 7, 0, 0, 0, -1)), "you": "", "chronos": "", "tools": []}]
    (conv / "2026-12-19.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return v


@pytest.fixture
def index(vault, tmp_path):
    return MemoryIndex(vault, db=tmp_path / "m.db", conversations=tmp_path / "conversations")


def paths(hits):
    return [h["path"] for h in hits]


def test_finds_notes_by_body_title_and_heading(index):
    assert paths(index.search("climbing"))[0] == "03 - People/Sam Rivera.md"
    assert paths(index.search("Sam Rivera"))[0] == "03 - People/Sam Rivera.md"
    top = index.search("graphics card")[0]
    assert top["path"] == "02 - Projects/Chronos.md" and top["heading"] == "Key decisions"
    assert top["status"] == "active" and top["project"] == "chronos"
    assert "\x02" in top["snippet"]                       # the match is marked for display


def test_stemming_and_the_loose_pass(index):
    # "decide" and "decision" sit under different stems; the second pass bridges them
    hits = index.search("what did we decide about the voice")
    assert "02 - Projects/Chronos.md" in paths(hits)
    assert paths(index.search("reminder", scope="notes"))[0].endswith("2026-12-20.md")   # reminders -> reminder


def test_conversations_are_searchable_and_scoped(index):
    hits = index.search("dentist")
    assert hits and hits[0]["source"] == "conversation" and hits[0]["path"] == "2026-12-19.jsonl"
    assert hits[0]["heading"] == "9:05 PM"
    assert index.search("dentist", scope="notes") == []
    assert all(h["source"] == "conversation" for h in index.search("nine", scope="conversations"))


def test_hidden_folders_and_templates_are_not_memories(index):
    assert index.search("secret layout") == []
    assert not any("Template" in p for p in paths(index.search("decisions")))


def test_edits_and_deletions_show_up_on_the_next_search(index, vault):
    assert index.search("bouldering") == []
    p = vault / "03 - People" / "Sam Rivera.md"
    p.write_text(p.read_text(encoding="utf-8") + "\nNow into bouldering.\n", encoding="utf-8")
    os.utime(p, (time.time() + 5, time.time() + 5))
    index._fresh_at = 0                                   # skip the 1.5 s debounce
    assert paths(index.search("bouldering")) == ["03 - People/Sam Rivera.md"]
    p.unlink()
    index._fresh_at = 0
    assert index.search("bouldering") == [] and index.search("climbing") == []


def test_hostile_queries_find_nothing_instead_of_crashing(index):
    for q in ('"unclosed', "AND OR NOT", "*", "NEAR(a b)", "col:x", "'; DROP TABLE docs; --", "   "):
        assert isinstance(index.search(q), list)


def test_a_broken_cache_rebuilds_itself(index, tmp_path):
    assert index.search("climbing")
    index.db.write_bytes(b"this is not a database" * 100)
    for s in ("-wal", "-shm"):
        try:
            os.remove(str(index.db) + s)
        except OSError:
            pass
    index._fresh_at = 0
    assert paths(index.search("climbing")) == ["03 - People/Sam Rivera.md"]


def test_rebuild_and_stats(index):
    r = index.rebuild()
    assert r["changed"] == 4                        # 3 notes + 1 conversation day
    s = index.stats()
    assert s["notes"] == 3 and s["conversation_days"] == 1 and s["sections"] >= 5


def test_duplicates_are_reported_not_merged(index, vault):
    body = "\n".join(f"- point number {i} about the climbing trip to the mountains" for i in range(12))
    note(vault, "00 - Inbox/Trip plan.md", body)
    note(vault, "02 - Projects/Trip plan.md", body + "\n- one more thing")
    note(vault, "01 - Daily Notes/12 - December 2026/2026-12-21.md", "# Monday\nNothing alike.\n")
    pairs = index.duplicates()
    assert len(pairs) == 1
    assert {pairs[0]["a"], pairs[0]["b"]} == {"00 - Inbox/Trip plan.md", "02 - Projects/Trip plan.md"}
    assert "same name" in pairs[0]["why"] and "same text" in pairs[0]["why"]
    assert (vault / "00 - Inbox" / "Trip plan.md").exists()          # nothing touched


def test_query_building():
    assert fts_query("what did we decide about the voice") == '"decide"* AND "voice"*'
    assert fts_query('the "permission gate" rules', "OR") == '"permission gate" OR "rules"*'
    assert fts_query("the") == '"the"'                 # all filler: keep it rather than search nothing
    assert fts_query("   ") is None
    assert fts_query("decisions about voice", loose=True) == '"deci"* AND "voice"*'


def test_chunking():
    fm, body = parse_frontmatter("---\nstatus: active # comment\ntype: log\n---\n# T\nx")
    assert fm == {"status": "active", "type": "log"} and body == "# T\nx"
    parts = chunk_note("# Title\nintro\n## A\none\n```\n# not a heading\n```\n### A1\ndeep\n## B\n" + "word " * 700)
    heads = [h for h, _ in parts]
    assert heads[:3] == ["Title", "A", "A \u203a A1"]
    assert "# not a heading" in parts[1][1]
    assert sum(1 for h in heads if h == "B") >= 2      # a long section is split
    assert all(len(t) <= memory.CHUNK_CHARS for _, t in parts)


def test_results_say_where_they_came_from(index):
    out = memory.format_hits(index.search("climbing"))
    assert out.startswith("1. Sam Rivera") and "file:" in out and "**climbing**" in out
