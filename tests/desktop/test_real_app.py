"""The desktop app's own windows, for real: where they open, what's
remembered about them, and that they don't stand in the way of a shutdown."""
import json
import os
import subprocess
import sys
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
    assert out["may_shut_down"] == 1 and out["alive_if_called_off"]


def test_the_first_time_the_companion_sits_in_the_corner(tmp_path):
    out = _run(tmp_path, {})
    x, y, right, bottom = out["companion"]
    assert out["work"][2] - right == 24 and out["work"][3] - bottom == 24
