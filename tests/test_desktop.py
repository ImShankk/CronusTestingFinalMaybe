"""The desktop app's data layer: API validation, vault confinement, history,
and the server's token rule for /api/ (reads included)."""
import json
import re
import sys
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
    backslash = ("..\\x.md",) if sys.platform == "win32" else ()         # an ordinary name elsewhere
    for bad in ("../secret.md", *backslash, str(tmp_path.parent / "x.md"), "a/../../x.md"):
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


def test_every_setting_has_its_place_and_plain_words(tmp_path, monkeypatch):
    from chronos import api as mod, ears
    monkeypatch.setattr(ears, "mics", lambda: ["Headset", "Webcam"])
    placed = [k for _, keys in mod.SECTIONS for k in keys]
    assert sorted(placed) == sorted(mod.SETTINGS) and len(set(placed)) == len(placed)
    cfg = {"vault_dir": str(tmp_path), "permission_mode": "ask", "ptt_key": "f12", "voice": "bm_george,bf_emma", "mic_device": "Old mic", "stt_device": "auto"}
    s = DesktopApi(SimpleNamespace(cfg=cfg)).get("/api/settings", {})
    says = {x["key"]: x["says"] for x in s["settings"]}
    assert [name for name, _ in s["sections"]][0] == "You"
    for key, (kind, options, *_) in mod.SETTINGS.items():
        if kind == "choice":                                        # every one of them is put in words
            assert set(options) <= set(says[key]) and not any(says[key][o] == o for o in options), key
        for value in says[key]:                                     # and whatever can be picked can be saved
            if key not in ("ptt_key", "mic_device"):
                assert str(coerce(key, value)) == value
    assert says["ptt_key"]["f12"] == "f12" and says["ptt_key"]["right_ctrl"] == "Right Ctrl"      # what it is now is there, listed or not
    assert says["voice"]["bm_george,bf_emma"] == "George and Emma (British blend)" and says["voice"]["bf_lily"] == "Lily (British woman)"
    assert says["mic_device"] == {"": "The one Windows uses", "Headset": "Headset", "Webcam": "Webcam", "Old mic": "Old mic"}
    monkeypatch.setattr(ears, "mics", lambda: [])
    assert mod.offers("mic_device", "") == {} and mod.offers("user_name", "Sam") == {}             # no list: a box to type in


def test_the_activity_page_puts_every_kind_in_words():
    """What's recorded under a name the page doesn't know would only show as names and values."""
    root = Path(__file__).resolve().parents[1]
    kinds = {k for f in (root / "chronos").glob("*.py") for k in re.findall(r"""activity\.record\(\s*["']([a-z_]+)["']""", f.read_text(encoding="utf-8"))}
    page = (root / "face" / "app.html").read_text(encoding="utf-8")
    assert len(kinds) > 10 and not [k for k in kinds if f'e.kind === "{k}"' not in page]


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
    import os
    from chronos.bus import Bus
    from chronos.server import FaceServer
    monkeypatch.setenv("CHRONOS_FACE_TOKEN", "fake-token-from-shell")
    assert FaceServer(Bus(), 0, publish=False).token == "fake-token-from-shell"
    assert "CHRONOS_FACE_TOKEN" not in os.environ       # commands Chronos runs inherit the environment


# ---- who may answer Chronos's questions -------------------------------------------------
@pytest.fixture
def face(tmp_path, monkeypatch):
    from chronos import server as server_mod
    from chronos.bus import Bus
    monkeypatch.setattr(server_mod, "FACE_FILE", tmp_path / "face.json")
    monkeypatch.setattr(server_mod, "STATE_DIR", tmp_path)
    got = []
    srv = server_mod.FaceServer(Bus(info={"name": "Chronos", "user": "Zebedee"}), _free_port(), lambda *a: got.append(a))
    srv.start()
    srv.got, srv.file = got, tmp_path / "face.json"
    yield srv
    srv.stop()


def _call(srv, path, body=None, token=None, **headers):
    req = urllib.request.Request(srv.url + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={**headers, **({"X-Chronos-Token": token} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _raw(srv, *requests):
    """Everything the server answers on one connection."""
    import socket
    with socket.create_connection(("127.0.0.1", srv.port), timeout=3) as c:
        out = b""
        try:
            c.sendall(b"".join(requests))
            c.shutdown(socket.SHUT_WR)
            while got := c.recv(65536):
                out += got
        except OSError:                             # it had hung up already, before all of it was sent
            pass
        return re.findall(rb"HTTP/1\.1 (\d+)", out)


def test_what_a_refused_request_sent_isnt_taken_for_another_one(face):
    host = f"Host: 127.0.0.1:{face.port}\r\n".encode()
    post = lambda body: b"POST /permit HTTP/1.1\r\n" + host + b"Content-Length: %d\r\n\r\n" % len(body) + body
    state = b"GET /state HTTP/1.1\r\n" + host + b"\r\n"
    assert _raw(face, state) == [b"200"]
    assert _raw(face, post(state)) == [b"403"], "one request, one answer"
    assert _raw(face, post(b'{"id": "x"}'), post(b""), state) == [b"403", b"403", b"200"], "and the next is still in step"
    assert _raw(face, post(b"x" * 64_001 + state)) in ([b"403"], []), "too much to take in: refused, and hung up on"
    assert face.got == []


def test_a_program_on_this_pc_cannot_answer_for_you(face):
    """Everything any program can get at without the key: the pages, the
    state, the file. None of it can approve something, ask, or read."""
    face.bus.caption("you", "my secret plan")
    face.bus.set_pending("abcd1234", "send an email", "to the boss", tier="high", reason="x")
    pages = b"".join(_call(face, p)[1] for p in ("", "app", "?view=companion", "state"))
    published = json.loads(face.file.read_text())
    assert face.token.encode() not in pages and face.token not in face.file.read_text()
    for private in (b"abcd1234", b"send an email", b"my secret plan", b"Zebedee"):
        assert private not in pages
    for token in (None, "wrong", published["token"]):
        assert _call(face, "permit", {"id": "abcd1234", "allow": True}, token)[0] == 403
        assert _call(face, "ask", {"text": "delete everything"}, token)[0] == 403
        assert _call(face, "interrupt", {}, token)[0] == 403
        assert _call(face, "api/history", token=token)[0] == 403
        assert _call(face, "api/settings", {"key": "speed", "value": 1}, token)[0] == 403
    assert face.got == []
    assert _call(face, "permit", {"id": "abcd1234", "allow": True}, face.token)[0] == 200
    assert face.got == [("permit", "abcd1234", True)]


def test_the_port_is_free_again_right_after_a_restart(face, tmp_path):
    """The pages are polling when the engine restarts, so connections are open."""
    import http.client
    from chronos.bus import Bus
    from chronos.server import FaceServer
    c = http.client.HTTPConnection("127.0.0.1", face.port, timeout=3)
    c.request("GET", "/state")
    c.getresponse().read()
    with pytest.raises(OSError):
        FaceServer(Bus(), face.port, publish=False).start()          # never two at once
    face.stop()
    c.close()
    again = FaceServer(Bus(), face.port, publish=False)
    again.start()
    assert _call(again, "state")[0] == 200
    again.stop()


def test_what_the_published_token_is_for(face):
    lesser = json.loads(face.file.read_text())["token"]
    assert _call(face, "card", {"title": "T", "text": "hello"}, lesser)[0] == 200
    assert _call(face, "show", {}, lesser)[0] == 200 and _call(face, "quit", {"quiet": True}, lesser)[0] == 200
    assert face.got == [("show",), ("quit", True)] and face.bus.snapshot()["cards"][0]["text"] == "hello"


def test_a_ticket_opens_one_window_once(face, monkeypatch):
    url = face.window_url()
    assert face.token not in url                         # a browser's address is in the process list
    ticket = url.split("#t=")[1]
    assert json.loads(_call(face, "unlock", {"ticket": ticket})[1]) == {"token": face.token}
    assert _call(face, "unlock", {"ticket": ticket})[0] == 403          # used
    assert _call(face, "unlock", {"ticket": ""})[0] == 403 and _call(face, "unlock", [1])[0] == 400
    from chronos import server as server_mod
    late = face.window_url().split("#t=")[1]
    now = server_mod.time.monotonic()
    monkeypatch.setattr(server_mod.time, "monotonic", lambda: now + 121)
    assert _call(face, "unlock", {"ticket": late})[0] == 403            # too late


def test_without_the_key_only_whether_its_running_and_busy(face):
    s = json.loads(_call(face, "state")[1])
    assert s["locked"] and s["state"] == "idle" and "captions" in s
    face.bus.set_activity("reading your email")
    s = json.loads(_call(face, "state")[1])
    assert s["state"] == "thinking" and "email" not in json.dumps(s)
    full = json.loads(_call(face, "state", token=face.token)[1])
    assert full["activity"] == "reading your email" and "locked" not in full


def test_autostart_command_points_at_the_launcher():
    from chronos import desktop
    cmd = desktop.autostart_command()
    assert cmd.endswith('Chronos.pyw" --background')
    assert sys.platform != "win32" or "pythonw" in cmd.lower()      # no console window
    assert Path(desktop.LAUNCHER).exists()


def _free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# ---- the windows ------------------------------------------------------------------
def test_windows_stay_where_you_can_see_them():
    from chronos.desktop import fit
    work = (0, 0, 1920, 1040)
    assert fit((100, 100, 440, 540), work) == (100, 100, 440, 540)               # fine where it is
    assert fit((1700, 100, 2040, 540), work) == (1700, 100, 2040, 540)           # half off, on purpose
    assert fit((1900, 100, 2240, 540), work) == (1580, 100, 1920, 540)           # a sliver left: pushed back in
    assert fit((9000, 9000, 9340, 9440), work) == (1580, 600, 1920, 1040)        # its screen is gone
    assert fit((100, -300, 440, 140), work) == (100, 0, 440, 440)                # can't reach the top of it
    assert fit((0, 0, 340, 440), work, corner=24) == (1556, 576, 1896, 1016)
    assert fit((50, 50, 1290, 870), (0, 0, 1024, 728)) == (0, 0, 1024, 728)      # bigger than the screen
    assert fit((-1500, 100, -1160, 540), (-1920, 0, 0, 1040)) == (-1500, 100, -1160, 540)    # a screen on the left


def test_what_the_windows_remember(tmp_path, monkeypatch):
    from chronos import desktop
    monkeypatch.setattr(desktop, "PREFS_FILE", tmp_path / "state" / "desktop.json")
    writes = []
    real = desktop.save_prefs
    monkeypatch.setattr(desktop, "save_prefs", lambda p: (writes.append(dict(p)), real(p)))
    s = desktop.Shell()
    window = lambda shape: SimpleNamespace(native=SimpleNamespace(WindowState=shape))
    s.companion, s.main = window("Normal"), window("Normal")
    for i in range(50):
        s._companion_moved(i, i)
    s._main_resized(1100, 700)
    s.main = window("Minimized")
    s._main_resized(160, 28)                              # it used to open that small the next time
    s.companion = window("Minimized")
    s._companion_moved(-32000, -32000)                    # ...and the companion off every screen
    s.main = window("Maximized")
    s._main_resized(1936, 1056)
    assert not writes                                     # not at every step of a drag
    s.quit(stop_engine=False)
    assert len(writes) == 1
    assert desktop.load_prefs() == {"companion_pos": [49, 49], "main_size": [1100, 700], "main_max": True}


def test_a_damaged_window_file_is_no_problem(tmp_path, monkeypatch):
    from chronos import desktop
    monkeypatch.setattr(desktop, "PREFS_FILE", tmp_path / "desktop.json")
    for junk in ("", "[1, 2]", "{\"companion_pos\"", "null"):
        (tmp_path / "desktop.json").write_text(junk)
        assert desktop.load_prefs() == {}
    assert desktop._pair([1.5, 2]) == [1, 2]
    assert desktop._pair("ab") is desktop._pair([1]) is desktop._pair(["1", 2]) is desktop._pair(None) is None
