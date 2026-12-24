"""Finding files, in a temp folder standing in for your user folder."""
import asyncio
import os
import sys
import time
from datetime import datetime, timedelta

import pytest

from chronos import config, find, risk, tools
from chronos.files import FilesError

NOW = datetime(2026, 3, 20, 12).timestamp()
DAY = 86400


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "AppData" / "home"            # (as where Windows keeps a test's files; only what's below counts)
    monkeypatch.setattr(risk, "_home", lambda: home)
    monkeypatch.setattr(find, "_known", lambda guid: None)
    monkeypatch.setattr(find, "_indexed", lambda *a: None)
    monkeypatch.setattr(find, "_changed", lambda st: st.st_mtime)       # (a file made just now would be new on Windows)
    for k in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
        monkeypatch.delenv(k, raising=False)

    def put(name, days_ago=0.0, text="x"):
        p = home / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        os.utime(p, (NOW - days_ago * DAY,) * 2)
        return p
    for name, ago in (("Downloads/Invoice ACME March.pdf", 3), ("Downloads/invoice_acme-february.pdf", 40), ("Downloads/cat.jpg", 1),
                      ("Documents/Rent/lease 2026.docx", 200), ("Documents/Rent/scan0001.pdf", 90), ("Pictures/Zoë's café.png", 2),
                      ("Projects/site/node_modules/invoice/index.pdf", 0), ("AppData/Local/invoice.pdf", 0), (".ssh/invoice", 0),
                      ("Documents/passwords.xlsx", 0), ("Projects/site/invoice template.html", 5)):
        put(name, ago)
    return home


def names(said: str) -> list[str]:
    return [os.path.basename(x.split(" | ")[0].replace("\\", "/")) for x in said.splitlines() if " | " in x]


def test_by_words_best_and_newest_first(home):
    said = find.find("ACME invoices")
    assert names(said) == ["Invoice ACME March.pdf", "invoice_acme-february.pdf"] and said.startswith("2 found") and "17 Mar 2026" in said
    assert set(names(find.find("invoice"))) == {"Invoice ACME March.pdf", "invoice_acme-february.pdf", "invoice template.html"}     # not programs' own, nor hidden
    assert names(find.find("zoe cafe")) == ["Zoë's café.png"]
    assert names(find.find("rent scan")) == ["scan0001.pdf"]             # the folder's name counts


def test_by_kind_and_date(home):
    assert names(find.find(kind="pdf", changed_after="2026-03-10")) == ["Invoice ACME March.pdf"]
    assert names(find.find(kind="photos")) == ["cat.jpg", "Zoë's café.png"]
    assert names(find.find("invoice", changed_before="2026-02-28")) == ["invoice_acme-february.pdf"]
    assert names(find.find(kind="docx")) == ["lease 2026.docx"] and names(find.find("rent", kind="folder")) == ["Rent"]
    assert names(find.find(kind="pdf", folder=str(home / "Documents"))) == ["scan0001.pdf"]


def test_what_it_never_lists(home):
    for q in ("passwords", "ssh", "index"):
        assert not names(find.find(q)), q
    said = find.find("password")                          # ...but it doesn't pretend there's nothing
    assert "left out on purpose" in said and "passwords.xlsx" not in said and "on purpose" not in find.find("invoice")


def test_nothing_like_it(home):
    said = find.find("acme contract")
    assert said.startswith("No file like that by name.") and "Closest" in said and "Invoice ACME March.pdf" in said
    assert "Closest" not in find.find("zeppelin")
    for wrong, why in (({}, "Say something"), ({"kind": "no such thing"}, "kind"), ({"words": "x", "changed_after": "Tuesday"}, "a date like"),
                       ({"words": "x", "folder": str(home / "Nowhere")}, "no folder")):
        with pytest.raises(FilesError, match=why):
            find.find(**wrong)


def test_it_stops_in_good_time_and_says_so(home, monkeypatch):
    monkeypatch.setattr(find, "LONGEST_S", -1)
    assert "but not all of it" in find.find("invoice")


def test_a_folder_that_is_somewhere_else(home, tmp_path, monkeypatch):
    """Windows may keep Documents in OneDrive or on another drive."""
    d = tmp_path / "D" / "My documents"
    d.mkdir(parents=True)
    (d / "tax return.pdf").write_text("x")
    monkeypatch.setattr(find.sys, "platform", "win32")
    monkeypatch.setattr(find, "_known", lambda guid: d if guid == find._KNOWN["Documents"] else None)
    assert find.places()[-1] == home and d in find.places()
    monkeypatch.setattr(find.sys, "platform", sys.platform)
    monkeypatch.setattr(find, "places", lambda: [d, home])
    assert names(find.find("tax")) == ["tax return.pdf"]


# ---- what's inside: Windows' own index ---------------------------------------------------------
def test_what_the_index_says_comes_after_and_by_the_same_rules(home, monkeypatch):
    asked = []
    there = [home / "Documents/Rent/lease 2026.docx", home / "Documents/passwords.xlsx", home / "AppData/Local/invoice.pdf",
             home / "gone.pdf", home / "Downloads/Invoice ACME March.pdf"]
    monkeypatch.setattr(find, "_indexed", lambda q: asked.append(q) or [str(p) for p in there])
    said = find.find("acme", kind="", changed_after="2025-01-01")
    first, _, held = said.partition("The words are in these:")
    assert names(first) == ["Invoice ACME March.pdf", "invoice_acme-february.pdf"] and names(held) == ["lease 2026.docx"]
    assert "CONTAINS(*, '\"acme*\"')" in asked[0] and "System.DateModified >= '2025-01-01'" in asked[0]


def test_nobody_can_write_the_question_for_it():
    q = find._query(find._tokens("""x' OR 1=1; DROP "TABLE" -- *"""), {".pdf"}, None, None, None)
    assert "CONTAINS(*, '\"x*\" AND \"or*\" AND \"1*\" AND \"drop*\" AND \"table*\"')" in q and q.count("'") == 6


def test_without_the_index_it_says_only_names_were_searched(home):
    assert "Only names were searched" in find.find("acme") and "Only names" not in find.find(kind="pdf")


def test_the_tool_and_its_risk(home):
    out = asyncio.run(tools.find_files.handler({"words": "acme"}))
    assert "Invoice ACME March.pdf" in out["content"][0]["text"] and not out.get("is_error")
    assert asyncio.run(tools.find_files.handler({})).get("is_error")
    r = risk.classify("mcp__chronos__find_files", {"words": "acme"}, vault_dir="")
    assert r.tier == risk.LOW and risk.outside("mcp__chronos__find_files", {}, "")
    assert not find._may_show(config.ROOT / "state" / "face.json", [config.ROOT])


def test_quick_enough(home):
    for i in range(3000):
        (home / "Documents" / f"note {i}.txt").touch()
    t = time.monotonic()
    find.find("invoice")
    assert time.monotonic() - t < 3
    assert timedelta(seconds=find.LONGEST_S) < timedelta(seconds=10)
