"""The desktop app's own windows, for real: where they open, what's
remembered about them, and that they don't stand in the way of a shutdown."""
import json
import os
import subprocess
import sys
import time
import venv
from pathlib import Path

import pytest

if sys.platform != "win32" or not os.environ.get("CHRONOS_REAL_DESKTOP"):
    pytest.skip("opens real windows (set CHRONOS_REAL_DESKTOP=1)", allow_module_level=True)


def _run(tmp_path, prefs):
    (tmp_path / "desktop.json").write_text(json.dumps(prefs), encoding="utf-8")
    p = subprocess.run([sys.executable, str(Path(__file__).with_name("app_windows.py")), str(tmp_path)],
                       capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
    line = next((x for x in p.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, f"{p.stdout[-2000:]}\n{p.stderr[-2000:]}"
    out = json.loads(line[7:])
    print(out)
    assert "error" not in out, out
    return out


def _inside(rect, work):
    return rect[0] >= work[0] and rect[1] >= work[1] and rect[2] <= work[2] and rect[3] <= work[3]


def test_the_windows(tmp_path):
    # the companion was last on a second screen, which is gone
    out = _run(tmp_path, {"companion_pos": [9000, 9000], "main_size": [920, 640], "on_top": True})
    work = out["work"]
    assert _inside(out["companion"], work) and _inside(out["found_again"], work)
    assert out["size_after_minimising"] in (None, [920, 640])      # it used to be saved as a stub
    assert out["comes_back"] and out["x_hides"] and out["still_maximised"]
    assert out["prefs_maximised"]["main_max"] is True
    assert out["prefs_maximised"].get("main_size") in (None, [920, 640])
    assert out["dragged_to"] == [159, 179] and not out["tmp_left"]
    assert out["asked"] and out["ask_box"]                          # two taps of the talk key: somewhere to type, in front
    assert out["may_shut_down"] == 1 and out["alive_if_called_off"]


def test_a_newer_copy_outlives_the_one_that_started_it(tmp_path):
    """Everything the app starts ends with it, also when it crashes; a newer
    copy of the app is the one exception. As installed: from a venv, whose
    python.exe starts the real one in a job of its own."""
    venv.create(tmp_path / "venv", system_site_packages=True)
    (tmp_path / "chronos").mkdir()
    (tmp_path / "chronos" / "__main__.py").write_text(
        "import os, sys, time, pathlib\n"
        "f = pathlib.Path(sys.argv[1] + '.txt')\n"
        "for i in range(120):\n"
        "    f.write_text(f'{i} {os.environ.get(\"CHRONOS_SHOW\")} {sys.argv[2:]}')\n"
        "    time.sleep(.25)\n")

    def count(who):
        try:
            return (tmp_path / f"{who}.txt").read_text()
        except OSError:
            return ""
    with open(tmp_path / "said.txt", "w") as said:      # (a pipe would stay open for as long as the newer copy lives)
        p = subprocess.run([str(tmp_path / "venv" / "Scripts" / "python.exe"), str(Path(__file__).with_name("hand_over.py")),
                            str(tmp_path)], stdout=said, stderr=said, timeout=60)
    assert p.returncode == 0, (tmp_path / "said.txt").read_text()[-2000:]
    time.sleep(1)
    engine, app = count("engine"), count("desktop")
    log = (tmp_path / "chronos.log").read_text(encoding="utf-8") if (tmp_path / "chronos.log").exists() else ""
    assert engine and app.endswith("tray ['--background']"), (engine, app, log)
    time.sleep(1.5)
    assert count("engine") == engine                        # gone with it
    assert count("desktop") != app, (app, log)              # still there
    assert "stays behind it" not in log


def test_the_first_time_the_companion_sits_in_the_corner(tmp_path):
    out = _run(tmp_path, {})
    x, y, right, bottom = out["companion"]
    assert out["work"][2] - right == 24 and out["work"][3] - bottom == 24


def test_every_page_works_and_makes_no_mistake(tmp_path):
    """The three pages, in the browser engine the app uses. A mistake in one
    used to look like "Chronos is restarting"."""
    p = subprocess.run([sys.executable, str(Path(__file__).with_name("app_pages.py")), str(tmp_path)],
                       capture_output=True, text=True, timeout=240, encoding="utf-8", errors="replace")
    line = next((x for x in p.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, f"{p.stdout[-2000:]}\n{p.stderr[-3000:]}"
    out = json.loads(line[7:])
    print(json.dumps(out, indent=1))
    assert "error" not in out
    assert all(out["ready"]) and all(out["drawn"].values()) and not any(out["ran"])
    assert out["said"] == [True, True], "what you say isn't in the conversation at once, or not once"
    assert out["brought"] == [True, True], "a briefing's words and its card aren't together, or not once"
    assert out["rang"] and all(out["chip"]) and out["cursor"] == "ask" and out["let_go"] and all(out["asked"].values())
    assert out["report"] == [True, True, False, False]
    assert len(out["views"]) >= 11 and not any(out["mistakes"].values()) and not out["log"]
