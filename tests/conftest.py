import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def private_log(tmp_path, monkeypatch):
    """Tests log to a temp file, never into Chronos's real state/chronos.log
    (Chronos reads that log to diagnose itself)."""
    from chronos import log
    monkeypatch.setattr(log, "_file", open(tmp_path / "test.log", "a", encoding="utf-8"))
    monkeypatch.setattr(log, "QUIET", True)
    yield
    log._file.close()
