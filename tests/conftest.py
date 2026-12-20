import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def private_log(tmp_path, monkeypatch):
    """Tests log to a temp file, never into Chronos's real state/chronos.log
    (Chronos reads that log to diagnose itself)."""
    from chronos import activity, checkpoint, computer, history, log, memory
    # an app built in one test must not leave its screen hook for the next
    monkeypatch.setattr(computer, "ON_LOOK", None)
    monkeypatch.setattr(computer, "_last_view", None)
    monkeypatch.setattr(log, "_file", open(tmp_path / "test.log", "a", encoding="utf-8"))
    monkeypatch.setattr(log, "QUIET", True)
    # ...and record conversations in a temp folder, never the real history
    monkeypatch.setattr(history, "HIST_DIR", tmp_path / "conversations")
    # ...and the action log, the memory index and checkpoint state likewise
    monkeypatch.setattr(activity, "ACT_DIR", tmp_path / "activity")
    monkeypatch.setattr(memory, "DB_PATH", tmp_path / "memory.db")
    monkeypatch.setattr(memory, "_DEFAULT", {})
    monkeypatch.setattr(checkpoint, "STATE_FILE", tmp_path / "checkpoint.json")
    yield
    log._file.close()
