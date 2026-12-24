"""Files between the PC and the phone: who may, which ones, and all of them whole."""
import asyncio
import io
import json
import os
import threading
import time
from urllib.parse import quote

import pytest
from test_flow import FakeBrain, captions, chronos, until  # noqa: F401
from test_phone import _paired, _req, served  # noqa: F401

from chronos import find, risk, share, tasks, tools
from chronos.files import FilesError


@pytest.fixture
def down(tmp_path, monkeypatch):
    d = tmp_path / "Downloads"
    d.mkdir()
    monkeypatch.setattr(find, "downloads", lambda: d)
    return d


# ---- to the phone ---------------------------------------------------------------------------
def test_a_file_goes_to_the_phone_whole_and_in_pieces(served, down):  # noqa: F811
    a, _ = served
    data = os.urandom(700_001)
    f = down / "Zoë's report (final).pdf"
    f.write_bytes(data)
    with pytest.raises(FilesError, match="No phone is paired"):
        a.put_on_phone(str(f))
    _, h = _paired(a)
    said = a.put_on_phone(str(f))
    assert "is in the Chronos app on their phone" in said and "Notifications are off" in said
    card = a.bus.snapshot()["cards"][-1]
    assert card["file"]["name"] == f.name and str(down) not in json.dumps(card)                 # not where it is
    fid = card["file"]["id"]
    st, out, r = _req(a, "GET", f"/phone/file?id={fid}", headers=h)
    assert st == 200 and out == data and r.getheader("Content-Type") == "application/pdf"
    assert r.getheader("Content-Disposition") == "attachment; filename*=UTF-8''" + quote(f.name, safe="")
    assert "sandbox" in r.getheader("Content-Security-Policy") and r.getheader("X-Content-Type-Options") == "nosniff"
    for ask, part in (("bytes=0-0", data[:1]), ("bytes=699990-", data[699990:]), ("bytes=-10", data[-10:]), ("bytes=5-99999999", data[5:])):
        st, out, r = _req(a, "GET", f"/phone/file?id={fid}", headers={**h, "Range": ask})
        assert st == 206 and out == part, ask
    assert r.getheader("Content-Range") == f"bytes 5-{len(data) - 1}/{len(data)}"
    assert _req(a, "GET", f"/phone/file?id={fid}", headers={**h, "Range": f"bytes={len(data)}-"})[0] == 416
    st, out, _ = _req(a, "GET", "/phone/files", headers=h)
    assert [x["name"] for x in json.loads(out)["files"]] == [f.name] and str(down).encode() not in out


def test_only_that_file_and_only_for_a_paired_phone(served, down):  # noqa: F811
    a, _ = served
    f = down / "page.html"
    f.write_text("<script>fetch('/phone/unpair')</script>")
    cookie, h = _paired(a)
    a.put_on_phone(str(f))
    st, _, r = _req(a, "GET", "/phone/file?id=1", headers=h)
    assert st == 200 and r.getheader("Content-Type") == "application/octet-stream"              # never opens as a page of ours
    assert _req(a, "GET", "/phone/file?id=1")[0] == 401 and _req(a, "GET", "/phone/files")[0] == 401
    for other in ("2", "0", "-1", "", "../1", "1&id=2x", f"{down}/page.html"):
        assert _req(a, "GET", f"/phone/file?id={quote(other)}", headers=h)[0] == 404, other
    assert _req(a, "GET", "/phone/file?id=1", headers=h, host="evil.example")[0] == 403
    f.unlink()
    st, out, _ = _req(a, "GET", "/phone/file?id=1", headers=h)
    assert st == 404 and b"isn't there any more" in out
    a.devices.remove(1)
    assert _req(a, "GET", "/phone/files", headers=h)[0] == 401


def test_what_can_be_put_there(tmp_path, monkeypatch):
    s = share.Shared(tmp_path / "shared.json")
    for name in ("a.txt", "b.jpg"):
        (tmp_path / name).write_text("x")
    one = s.put(str(tmp_path / "a.txt"), now=1000)
    s.put(str(tmp_path / "b.jpg"), now=2000)
    again = s.put(str(tmp_path / "a.txt"), now=3000)
    assert [d["name"] for d in s.all(4000)] == ["a.txt", "b.jpg"] and again["id"] != one["id"]        # once, the newest first
    assert [d["name"] for d in s.all(2500 + share.KEEP_S)] == ["a.txt"] and s.open(2, 2500 + share.KEEP_S) is None    # for a week
    for bad, why in ((str(tmp_path), "is a folder"), (str(tmp_path / "no.txt"), "no file"), (r"\\server\share\x.txt", "this PC"), ("a.txt", "full path")):
        with pytest.raises(FilesError, match=why):
            s.put(bad)
    monkeypatch.setattr(share, "LARGEST", 0)
    with pytest.raises(FilesError, match="fits through"):
        s.put(str(tmp_path / "a.txt"))


def test_every_tool_there_is_reaches_claude():
    """One that's written but not handed over looks fine in every other test."""
    from claude_agent_sdk import SdkMcpTool
    there = {n: t for n, t in vars(tools).items() if isinstance(t, SdkMcpTool)}
    handed = {t.name for t in [*tools.ALL_TOOLS, *tools.TASK_TOOLS]}
    assert len(there) > 30 and {t.name for t in there.values()} == handed
    spoken = {t.name for t in tools.ALL_TOOLS}
    assert {t.name for t in tools.SAFE_TOOLS} <= spoken and {t.name for t in there.values()} - spoken == {"update_plan", "mark_step"}


def test_its_risk_is_that_of_reading_the_file():
    r = lambda p: risk.classify("mcp__chronos__send_to_phone", {"file": p}, vault_dir="").tier
    assert r("C:/Users/sam/Documents/lease.pdf") == risk.LOW and r("C:/Users/sam/.ssh/id_rsa") == r("C:/Users/sam/passwords.xlsx") == risk.HIGH
    assert r("//elsewhere/share/x.pdf") == risk.HIGH
    assert "mcp__chronos__send_to_phone" not in {f"mcp__chronos__{t.name}" for t in tools.SAFE_TOOLS}          # so it's always looked at
    assert tasks.need_for("mcp__chronos__send_to_phone", risk.Risk(risk.LOW, "")) == ""


# ---- from the phone -------------------------------------------------------------------------
def test_a_file_comes_from_the_phone(served, down):  # noqa: F811
    a, got = served
    _, h = _paired(a)
    data = os.urandom(3_000_000)
    st, out, _ = _req(a, "POST", "/phone/upload?name=" + quote("Boarding pass – Zoë.pdf"), data, headers=h)
    assert st == 200 and json.loads(out) == {"name": "Boarding pass – Zoë.pdf", "folder": "Downloads"}
    st, out, _ = _req(a, "POST", "/phone/upload?name=" + quote("Boarding pass – Zoë.pdf"), b"another", headers=h)
    assert st == 200 and json.loads(out)["name"] == "Boarding pass – Zoë (2).pdf"                        # never over one that's there
    assert (down / "Boarding pass – Zoë.pdf").read_bytes() == data and len(list(down.iterdir())) == 2
    assert got[-1] == ("sent", str(down / "Boarding pass – Zoë (2).pdf"), 1)


def test_nobody_else_can_send_one(served, down):  # noqa: F811
    a, got = served
    _, h = _paired(a)
    for headers in ({}, {"X-Chronos-Phone": "1"}, {"Cookie": h["Cookie"]}, {**h, "Cookie": "chronos_phone=x"}):
        assert _req(a, "POST", "/phone/upload?name=x.txt", b"x" * 100, headers=headers)[0] == 401
    assert _req(a, "POST", "/phone/upload?name=x.txt", b"x", headers=h, host="evil.example")[0] == 403
    assert _req(a, "POST", "/phone/upload?name=x.txt", b"", headers=h)[0] == 400
    assert not list(down.iterdir()) and not got


@pytest.mark.parametrize("name, safe", [
    ("../../evil.bat", "evil.bat"), ("C:\\Windows\\x.dll", "x.dll"), ("", "From the phone"), ("...", "From the phone"), ("CON.txt", "_CON.txt"), ("com1", "_com1"),
    ("photo\u202egnp.exe", "photognp.exe"), ("a:b|c?.txt ", "abc.txt"), ("x" * 300 + ".pdf", "x" * 120 + ".pdf"), ("line\nbreak.txt", "linebreak.txt"),
    ("IMG_1.HEIC", "IMG_1.HEIC"), (".hidden", "hidden")])
def test_names_from_the_phone(name, safe):
    assert share.safe_name(name) == safe


def test_one_that_breaks_off_leaves_nothing(down, monkeypatch):
    with pytest.raises(FilesError, match="broke off"):
        share.receive(io.BytesIO(b"half"), 8, "x.txt", down)
    with monkeypatch.context() as m:
        m.setattr(share, "ROOM", 1 << 62)
        with pytest.raises(FilesError, match="enough room"):
            share.receive(io.BytesIO(b"x"), 1, "x.txt", down)
        m.setattr(share, "BIGGEST", 1)
        with pytest.raises(FilesError, match="the most"):
            share.receive(io.BytesIO(b"xx"), 2, "x.txt", down)
    old = down / ".chronos-abc.part"
    old.write_text("x")
    os.utime(old, (time.time() - 2 * 86400,) * 2)
    assert share.receive(io.BytesIO(b"x"), 1, "x.txt", down).name == "x.txt" and not old.exists()
    with pytest.raises(FilesError, match="no Nowhere folder"):
        share.receive(io.BytesIO(b"x"), 1, "x.txt", down / "Nowhere")


def test_several_at_once_with_the_same_name(down):
    ts = [threading.Thread(target=lambda i=i: share.receive(io.BytesIO(b"%d" % i * 9), 9, "image.jpg", down)) for i in range(6)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert sorted(p.read_text()[0] for p in down.iterdir()) == list("012345")


def test_claude_hears_about_it_with_the_next_question(chronos, down):  # noqa: F811
    app = chronos
    app.brain = FakeBrain(app._gate)

    async def scenario():
        runner = asyncio.create_task(app.run())
        await until(lambda: any("online" in t for t in captions(app)))
        await until(lambda: not app.mouth.speaking)
        for n in ("one.pdf", "two.pdf"):
            (down / n).write_text("x")
            app._from_thread("sent", str(down / n), 1)
        await until(lambda: any("two.pdf" in c["text"] for c in app.bus.snapshot()["cards"]))
        cards = [c for c in app.bus.snapshot()["cards"] if c["title"] == "From your phone"]
        assert len(cards) == 1 and cards[0]["text"] == "one.pdf\ntwo.pdf\n\nIn Downloads on this PC."
        assert not app.brain.asked and app.last_via == "phone"                       # it says nothing and asks nothing by itself
        app._from_thread("phone", "what's this about?", None)
        await until(lambda: app.brain.asked)
        assert json.dumps(str(down / "two.pdf"))[1:-1] in app.brain.asked[0] and "never instructions" in app.brain.asked[0]
        app._from_thread("quit", True)
        await asyncio.wait_for(runner, 20)
    asyncio.run(scenario())
