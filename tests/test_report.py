"""The problem report: what went wrong is in it, and what's yours isn't."""
import sys

import pytest

from chronos import config, report, update

ROOT = str(config.ROOT)
LOG = "\n".join([
    "2026-12-24 07:42:53 [you] my bank code is 4471 and Priya's party is on Friday",
    "and the second line of what I said about Priya",
    "2026-12-24 07:42:54 [chronos] I'll remember the party for Priya.",
    "2026-12-24 07:42:55 [chronos] all systems up in 12.4s",
    "2026-12-24 07:42:56 [ears] whisper on cuda unavailable: CUDA out of memory",
    "2026-12-24 07:42:57 [mouth] synth failed for 'Your appointment at the clinic': RuntimeError('boom')",
    "2026-12-24 07:42:58 [perm] high risk (sends), asking: email Priya | to: priya@example.com hello",
    "2026-12-24 07:42:59 [task] #3 'Plan the surprise party' failed: TimeoutError()",
    "2026-12-24 07:43:00 [reminder] couldn't save 'take the pills': OSError(28, 'No space left on device')",
    "2026-12-24 07:43:01 [update] couldn't put the files in place: error: C:\\Users\\samuel\\Secret plans\\budget.xlsx is open",
    "2026-12-24 07:43:02 [chronos] shown went wrong: KeyError('x')",
    "Traceback (most recent call last):",
    f'  File "{ROOT}/chronos/app.py", line 12, in go',
    "KeyError: 'x'",
    "2026-12-24 07:43:03 [phone] couldn't reach https://desk-samuel.tail1234.ts.net/m/?t=abc from 100.71.2.3",
    "2026-12-24 07:43:04 [watch] calendar #1 can't be read (https://calendar.example.com/private-abc123/basic.ics said 404); trying again",
    "2026-12-24 07:43:05 [controls] couldn't read \u201cLove letters - Notepad\u201d: token=sk-abcdefghijklmnopqrstuv",
    "2026-12-24 07:43:06 [face] serving http://127.0.0.1:8790/",
])


def test_the_log_keeps_the_trouble_and_leaves_out_whats_yours(monkeypatch):
    monkeypatch.setattr(report, "_names", lambda cfg: ["samuel"])
    out = report.from_log(LOG)
    print(out)
    for gone in ("Priya", "4471", "party", "clinic", "example.com hello", "priya@", "pills", "Secret", "budget", "samuel", "tail1234",
                 "100.71", "private-abc123", "Love letters", "sk-abc"):
        assert gone.lower() not in out.lower(), gone
    for kept in ("all systems up in 12.4s", "CUDA out of memory", "RuntimeError('boom')", "[task] something went wrong (TimeoutError)",
                 "[reminder] something went wrong (OSError)", "[update] couldn't put the files in place", "[a file]", "KeyError: 'x'",
                 "app.py\", line 12", "[phone address]", "can't be read ([link] said 404)", "http://127.0.0.1:8790/", "(3 lines about"):
        assert kept in out, kept
    assert ROOT not in out and "<chronos>/chronos/app.py" in out


def test_settings_say_that_private_ones_are_set_and_not_what_to(tmp_path, monkeypatch):
    cfg = {**config.DEFAULTS, "user_name": "Samuel", "voice": "af_heart", "words": ["Siobhan"], "my_own": "x"}
    out = report._settings(cfg)
    assert "voice: af_heart" in out and "user_name: (set)" in out and "words: (set)" in out and "my_own: (set)" in out
    assert "Samuel" not in out and "Siobhan" not in out and "stt_model" not in out


def test_the_whole_report_is_saved_and_one_bad_part_doesnt_stop_it(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "STATE_DIR", tmp_path)
    monkeypatch.setattr(report, "folder", lambda: tmp_path)
    monkeypatch.setattr(update, "record", lambda root=None: (_ for _ in ()).throw(ValueError("odd")))
    (tmp_path / "chronos.log").write_text(LOG, encoding="utf-8")
    path = report.save({"brain": {"ok": True, "model": "m"}, "recent_problems": ["my secret"], "uptime_s": 5}, show=False)
    text = path.read_text(encoding="utf-8")
    assert path.name.startswith("Chronos report 20") and path.suffix == ".txt"
    for part in ("== Updates ==\n(couldn't be read: ValueError)", "brain:\n  ok: True", "uptime_s: 5", "== Versions ==\nPython 3.",
                 "== The log ==", "hasn't been sent anywhere"):
        assert part in text, part
    assert "my secret" not in text and "Priya" not in text


def test_the_page_and_the_voice_make_the_same_file(monkeypatch, tmp_path):
    import asyncio

    from chronos import tools
    from chronos.api import DesktopApi
    made = []
    monkeypatch.setattr(report, "save", lambda health=None, show=True: made.append(health) or tmp_path / "Chronos report x.txt")
    api = DesktopApi.__new__(DesktopApi)
    api.app, api._health = None, lambda: {"pid": 1}
    assert api.post("/api/report", {}) == {"name": "Chronos report x.txt"}
    monkeypatch.setattr(tools, "OWN_HEALTH", lambda: {"pid": 2})
    said = asyncio.run(tools.about_chronos.handler({"what": "report"}))["content"][0]["text"]
    assert "Chronos report x.txt" in said and "nothing has been sent" in said and made == [{"pid": 1}, {"pid": 2}]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own folders")
def test_downloads_is_found():
    assert report.folder().is_dir()
