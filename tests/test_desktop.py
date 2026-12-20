"""The desktop app's data layer: API validation, vault confinement, history,
and the server's token rule for /api/ (reads included)."""
import json
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from chronos import history
from chronos.api import ApiError, DesktopApi, coerce, valid_voice, vault_path


def test_vault_path_stays_inside(tmp_path):
    (tmp_path / "a").mkdir()
    assert vault_path(tmp_path, "a/Note.md") == (tmp_path / "a" / "Note.md").resolve()
    for bad in ("../secret.md", "..\\x.md", str(tmp_path.parent / "x.md"), "a/../../x.md"):
        with pytest.raises(ApiError) as e:
            vault_path(tmp_path, bad)
        assert e.value.code == 403
    with pytest.raises(ApiError):
        vault_path(tmp_path, "a/script.py")          # notes only


def test_settings_are_validated():
    assert coerce("speed", "1.2") == 1.2
    assert coerce("mic_mode", "wake") == "wake"
    assert coerce("thinking_tick", False) is False
    for key, value in [("speed", 9), ("speed", "fast"), ("mic_mode", "always"), ("thinking_tick", "yes"),
                       ("permission_mode", "auto"), ("vault_dir", "C:/"), ("voice", "../../x")]:
        with pytest.raises(ApiError):
            coerce(key, value)


def test_permission_mode_is_not_settable_from_the_app():
    # turning permissions off stays a spoken, deliberate act
    with pytest.raises(ApiError):
        coerce("permission_mode", "auto")


def test_voice_names():
    assert valid_voice("bm_george") and valid_voice("bm_george,bm_fable")
    assert not valid_voice("bm_george,am_adam")       # one accent per blend
    assert not valid_voice("x_george") and not valid_voice("bm_george;rm") and not valid_voice("")


def test_history_roundtrip(tmp_path):
    history.record("what time is it", "Half four.", ["mcp__chronos__current_time"], directory=tmp_path)
    history.record("and tomorrow?", "", [], interrupted=True, directory=tmp_path)
    turns = history.recent(10, directory=tmp_path)
    assert [t["you"] for t in turns] == ["what time is it", "and tomorrow?"]
    assert turns[0]["tools"] == ["mcp__chronos__current_time"] and turns[1]["interrupted"]
    assert len(history.recent(1, directory=tmp_path)) == 1


def test_memory_read_and_save(tmp_path):
    vault = tmp_path / "vault"
    (vault / "02 - Projects").mkdir(parents=True)
    note = vault / "02 - Projects" / "Chronos.md"
    note.write_text("old", encoding="utf-8")
    app = SimpleNamespace(cfg={"vault_dir": str(vault)})
    api = DesktopApi(app)
    assert [n["path"] for n in api.get("/api/memory/tree", {})["notes"]] == ["02 - Projects/Chronos.md"]
    got = api.get("/api/memory/file", {"path": "02 - Projects/Chronos.md"})
    assert got["text"] == "old"
    api.post("/api/memory/file", {"path": "02 - Projects/Chronos.md", "text": "new", "mtime": got["mtime"]})
    assert note.read_text(encoding="utf-8") == "new"
    with pytest.raises(ApiError) as e:                 # stale edit: refuses to overwrite
        api.post("/api/memory/file", {"path": "02 - Projects/Chronos.md", "text": "x", "mtime": got["mtime"] - 50})
    assert e.value.code == 409


def test_memory_search_and_action_log_endpoints(tmp_path):
    from chronos import activity
    vault = tmp_path / "vault"
    (vault / "03 - People").mkdir(parents=True)
    (vault / "03 - People" / "Sam.md").write_text("# Sam\nClimbing partner.\n", encoding="utf-8")
    api = DesktopApi(SimpleNamespace(cfg={"vault_dir": str(vault)}))
    hits = api.get("/api/memory/search", {"q": "climbing"})["hits"]
    assert [h["path"] for h in hits] == ["03 - People/Sam.md"]
    assert api.get("/api/memory/search", {"q": ""}) == {"hits": []}
    assert api.get("/api/memory/stats", {})["notes"] == 1
    assert api.post("/api/memory/reindex", {})["notes"] == 1
    assert api.get("/api/memory/duplicates", {}) == {"pairs": []}
    # an edit made in the app is logged, and shows up in search straight away
    got = api.get("/api/memory/file", {"path": "03 - People/Sam.md"})
    api.post("/api/memory/file", {"path": "03 - People/Sam.md", "text": "# Sam\nNow bouldering.\n", "mtime": got["mtime"]})
    api.index._fresh_at = 0
    assert api.get("/api/memory/search", {"q": "bouldering"})["hits"]
    events = api.get("/api/actions", {})["events"]
    assert events[-1]["kind"] == "memory_edit" and events[-1]["path"] == "03 - People/Sam.md"
    activity.record("permission", tool="Bash", tier="high", decision="denied")
    assert api.get("/api/actions", {"limit": "1"})["events"][0]["decision"] == "denied"


def test_settings_show_the_tiers_and_checkpoints_are_adjustable(tmp_path):
    api = DesktopApi(SimpleNamespace(cfg={"vault_dir": str(tmp_path), "permission_mode": "ask"}))
    s = api.get("/api/settings", {})
    assert [t["tier"] for t in s["tiers"]] == ["low", "medium", "high"]
    assert "always" in s["tiers"][2]["asks"]
    assert coerce("checkpoint_idle_minutes", 0) == 0 and coerce("checkpoint_idle_minutes", "15") == 15
    with pytest.raises(ApiError):
        coerce("checkpoint_idle_minutes", 9999)


def test_api_requires_the_token_even_to_read(tmp_path):
    from chronos.bus import Bus
    from chronos.server import FaceServer
    srv = FaceServer(Bus(), 0, publish=False)
    srv.api = DesktopApi(SimpleNamespace(cfg={"vault_dir": str(tmp_path)}))
    srv.port = _free_port()
    srv.start()
    try:
        url = f"http://127.0.0.1:{srv.port}/api/memory/tree"
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(url, timeout=3)
        assert e.value.code == 403
        req = urllib.request.Request(url, headers={"X-Chronos-Token": srv.token})
        assert json.loads(urllib.request.urlopen(req, timeout=3).read()) == {"notes": []}
    finally:
        srv.stop()


def test_token_can_come_from_the_desktop_app(monkeypatch):
    from chronos.bus import Bus
    from chronos.server import FaceServer
    monkeypatch.setenv("CHRONOS_FACE_TOKEN", "fake-token-from-shell")
    assert FaceServer(Bus(), 0, publish=False).token == "fake-token-from-shell"


def test_autostart_command_points_at_the_launcher():
    from chronos import desktop
    cmd = desktop.autostart_command()
    assert cmd.endswith('Chronos.pyw" --background') and "pythonw" in cmd.lower()
    assert Path(desktop.LAUNCHER).exists()


def _free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port
