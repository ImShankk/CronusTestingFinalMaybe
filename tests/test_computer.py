"""Chronos's hands on Windows: the tiers, what it says when it asks, the
Settings switches, and the parts of computer.py that can be checked without
touching the real desktop (no window is focused, typed into or clicked, and
the screen is never captured: pictures here are synthetic)."""
import asyncio
import sys

import pytest

from chronos import activity, computer, gate, risk, tools
from chronos.config import load

WIN = sys.platform == "win32"
V = "C:/vault"


def tier(name: str, ti: dict) -> risk.Risk:
    return risk.classify(f"mcp__chronos__{name}", ti, vault_dir=V)


# ---- tiers ---------------------------------------------------------------------------

@pytest.mark.parametrize("name,ti,expected", [
    ("list_windows", {}, "low"),
    ("window", {"window": "spotify", "action": "focus"}, "low"),
    ("window", {"window": "spotify", "action": "left"}, "low"),
    ("window", {"window": "notepad", "action": "close"}, "medium"),
    ("media", {"action": "play_pause"}, "low"),
    ("open_app", {"name": "spotify"}, "medium"),
    ("open", {"target": "https://example.com/a?b=c"}, "medium"),
    ("open", {"target": "mailto:someone@example.com"}, "medium"),
    ("open", {"target": "ms-settings:bluetooth"}, "medium"),
    ("open", {"target": "javascript:alert(1)"}, "high"),
    ("open", {"target": "file:///C:/x.exe"}, "high"),
    ("open", {"target": "C:/Downloads/setup.exe"}, "high"),
    ("open", {"target": "C:/Downloads/run.BAT"}, "high"),
    ("open", {"target": "C:/Users/x/Desktop/thing.lnk"}, "high"),
    ("open", {"target": "C:/Downloads/script.ps1"}, "high"),
    ("open", {"target": "C:/Docs/report.pdf"}, "medium"),
    ("open", {"target": "C:/Docs/setup.exe", "reveal": True}, "low"),
    ("open", {"target": ""}, "high"),
    ("look_at_screen", {}, "medium"),
    ("look_at_screen", {"window": "chrome"}, "medium"),
    ("type_text", {"window": "notepad", "text": "hi"}, "high"),
    ("press_keys", {"window": "notepad", "keys": "ctrl+s"}, "high"),
    ("click", {"x": 1, "y": 2, "target": "Play"}, "high"),
    ("something_new", {}, "high"),
])
def test_computer_tiers(name, ti, expected):
    assert tier(name, ti).tier == expected


def test_a_folder_opens_without_asking(tmp_path):
    assert tier("open", {"target": str(tmp_path)}).tier == "low"


def test_desktop_actions_never_run_in_background_work():
    focus = tier("window", {"window": "x", "action": "focus"})
    assert risk.decide(focus, auto=False) == "allow"
    assert risk.decide(focus, auto=True, background=True) == "deny"
    assert risk.decide(tier("media", {"action": "mute"}), auto=True, background=True) == "deny"
    # Chronos's own bookkeeping still runs in the background
    assert risk.decide(tier("current_time", {}), auto=False, background=True) == "allow"


def test_typing_and_clicking_are_asked_even_after_stop_asking():
    assert risk.decide(tier("look_at_screen", {}), auto=True) == "allow"
    assert risk.decide(tier("look_at_screen", {}), auto=False) == "ask"
    for name, ti in [("type_text", {"window": "w", "text": "x"}), ("press_keys", {"window": "w", "keys": "a"}),
                     ("click", {"x": 1, "y": 1, "target": "t"})]:
        assert risk.decide(tier(name, ti), auto=True) == "ask"


def test_every_chronos_tool_has_a_rule_and_only_safe_ones_skip_the_gate():
    samples = {"window": {"window": "w", "action": "focus"}, "open": {"target": "https://x.org"},
               "media": {"action": "mute"}, "open_app": {"name": "x"}, "type_text": {"window": "w", "text": "x"},
               "press_keys": {"window": "w", "keys": "a"}, "click": {"x": 1, "y": 1, "target": "t"}}
    for full in tools.ALL_NAMES:
        name = full.split("__")[-1]
        assert "rule for" not in tier(name, samples.get(name, {})).reason, name
    for gated in ("window", "open_app", "open", "media", "look_at_screen", "type_text", "press_keys", "click"):
        assert f"mcp__chronos__{gated}" in tools.ALL_NAMES
        assert f"mcp__chronos__{gated}" not in tools.TOOL_NAMES     # pre-approved tools never reach the gate
    for name in tools.TOOL_NAMES:
        assert tier(name.split("__")[-1], {}).tier == "low"


# ---- what Chronos says when it asks -------------------------------------------------------

def test_spoken_asks_name_the_action():
    say = lambda name, ti: gate.describe(f"mcp__chronos__{name}", ti)[0]
    assert say("type_text", {"window": "notepad", "text": "hello there"}) == "type \u201chello there\u201d into notepad"
    long = " ".join(["word"] * 30)
    assert say("type_text", {"window": "notepad", "text": long}) == "type 30 words into notepad"
    assert say("click", {"x": 3, "y": 4, "target": "the Play button"}) == "click the Play button"
    assert say("click", {"x": 3, "y": 4, "target": "it", "double": True}) == "double-click it"
    assert say("window", {"window": "notepad", "action": "close"}) == "close notepad"
    assert say("window", {"window": "chrome", "action": "left"}) == "put chrome on the left half"
    assert say("open", {"target": "https://www.example.com/page"}) == "open www.example.com"
    assert say("open", {"target": "C:/Docs/report.pdf"}) == "open report.pdf"
    assert say("open", {"target": "C:/Docs/report.pdf", "reveal": True}) == "show report.pdf in File Explorer"
    assert say("open", {"target": "mailto:sam@example.com?subject=hi"}) == "start an email to sam@example.com"
    assert say("look_at_screen", {}) == "look at your screen"
    assert say("look_at_screen", {"window": "spotify"}) == "look at spotify"
    assert say("press_keys", {"window": "word", "keys": "ctrl+s"}) == "press ctrl s in word"
    assert say("open_app", {"name": "Spotify"}) == "open Spotify"
    r = tier("type_text", {"window": "notepad", "text": "hi"})
    assert gate.ask_line("type \u201chi\u201d into notepad", r) == \
        "Quick check, this one types into another app: I want to type \u201chi\u201d into notepad. Okay?"


def test_the_full_text_is_shown_on_the_face():
    _, detail = gate.describe("mcp__chronos__type_text", {"window": "n", "text": "line one\nline two"})
    assert detail == "line one\nline two"


# ---- keys, windows and apps ----------------------------------------------------------------

def test_key_parsing():
    assert computer.parse_keys("ctrl+shift+t enter") == [([0x11, 0x10], ord("T")), ([], 0x0D)]
    assert computer.parse_keys("win") == [([], 0x5B)]
    assert computer.parse_keys("f5, pagedown") == [([], 0x74), ([], 0x22)]
    assert computer.parse_keys("ALT+F4") == [([0x12], 0x73)]
    for bad in ("", "ctrl+a+b", "banana", " ".join(["a"] * 21)):
        with pytest.raises(computer.ComputerError):
            computer.parse_keys(bad)


WINS = [computer.Win(1, "Spotify Premium", "Spotify", 10, minimized=True),
        computer.Win(2, "notes.txt - Notepad", "Notepad", 11, focused=True),
        computer.Win(3, "Gmail - Google Chrome", "chrome", 12),
        computer.Win(4, "Docs - Google Chrome", "chrome", 12)]


def test_window_matching_prefers_the_front_most():
    w, others = computer.find_window("chrome", WINS)
    assert w.hwnd == 3 and [o.hwnd for o in others] == [4]
    assert computer.find_window("notepad", WINS)[0].hwnd == 2
    assert computer.find_window("docs", WINS)[0].hwnd == 4
    assert computer.find_window("spotfy", WINS)[0].hwnd == 1           # a typo of an app name
    assert computer.find_window("4", WINS)[0].hwnd == 4                 # by id
    with pytest.raises(computer.ComputerError, match="Open apps: Notepad, Spotify, chrome"):
        computer.find_window("excel", WINS)
    text = computer.describe_windows(WINS)
    assert "1. Spotify: Spotify Premium (minimized)" in text and "2. Notepad: notes.txt - Notepad (in front)" in text


APPS = [{"name": n, "id": n.lower()} for n in
        ("Spotify Help", "Uninstall Spotify", "Spotify", "Visual Studio Code", "Discord", "Notepad", "Notepad++",
         "Chronos", "Microsoft Edge")]


@pytest.mark.parametrize("said,found", [
    ("spotify", "Spotify"), ("Spotify.exe", "Spotify"), ("vscode", "Visual Studio Code"),
    ("vs code", "Visual Studio Code"), ("notepad", "Notepad"), ("discrod", "Discord"), ("edge", "Microsoft Edge"),
    ("chrome", None), ("photoshop", None),
])
def test_app_matching(said, found):
    app, _ = computer.find_app(said, APPS)
    assert (app["name"] if app else None) == found


def test_links_and_paths():
    assert computer.is_url("https://example.com") and computer.is_url("mailto:a@b.c")
    assert computer.is_url("ms-settings:sound")
    assert not computer.is_url("C:\\Users\\x") and not computer.is_url("c:/x") and not computer.is_url("notes.txt")


def test_open_refuses_odd_links():
    if not WIN:
        pytest.skip("Windows only")
    with pytest.raises(computer.ComputerError, match="only open web"):
        computer.open_target("javascript:alert(1)")
    with pytest.raises(computer.ComputerError, match="nothing at"):
        computer.open_target("C:/definitely/not/here.txt")


# ---- the screen (synthetic pictures only) -----------------------------------------------------

@pytest.fixture
def fake_screen(monkeypatch):
    if not WIN:
        pytest.skip("Windows only")
    from PIL import Image, ImageGrab
    looks, moves = [], []
    monkeypatch.setattr(ImageGrab, "grab", lambda **kw: Image.new("RGB", (2560, 1440), (30, 60, 90)))
    monkeypatch.setattr(computer, "list_windows", lambda: [])
    monkeypatch.setattr(computer, "ON_LOOK", lambda: looks.append(1))
    monkeypatch.setattr(computer.user32, "SetCursorPos", lambda x, y: moves.append((x, y)) or 1)
    monkeypatch.setattr(computer, "_send", lambda inputs: None)
    return looks, moves


def test_a_look_is_shrunk_for_claude_and_lights_the_face(fake_screen):
    looks, _ = fake_screen
    text, data, mime = computer.look()
    v = computer._last_view
    assert looks == [1]
    assert max(v.size) <= computer.MAX_EDGE and v.size[0] * v.size[1] <= computer.MAX_PIXELS * 1.01
    assert abs(v.scale - v.size[0] / 2560) < 0.01
    assert mime == "image/png" and data[:4] == b"\x89PNG"
    assert "2560x1440 screen pixels" in text and f"{v.size[0]}x{v.size[1]}" in text


def test_clicks_map_back_to_real_screen_pixels(fake_screen):
    _, moves = fake_screen
    with pytest.raises(computer.ComputerError, match="Look at the screen first"):
        computer.click(10, 10)
    computer.look()
    v = computer._last_view
    computer.click(100, 50)
    assert moves[-1] == (v.origin[0] + round(100 / v.scale), v.origin[1] + round(50 / v.scale))
    with pytest.raises(computer.ComputerError, match="outside the last picture"):
        computer.click(v.size[0] + 5, 10)
    v.at -= 3600                                    # an hour-old picture is no guide
    with pytest.raises(computer.ComputerError, match="Look at the screen first"):
        computer.click(10, 10)


def test_a_minimized_window_is_not_looked_at(fake_screen, monkeypatch):
    looks, _ = fake_screen
    monkeypatch.setattr(computer, "find_window", lambda q: (WINS[0], []))
    with pytest.raises(computer.ComputerError, match="minimized"):
        computer.look("spotify")
    assert looks == []                              # no picture, so no sign either


def test_listing_real_windows_only_reads():
    if not WIN:
        pytest.skip("Windows only")
    wins = computer.list_windows()
    assert all(w.title and w.app for w in wins)
    assert sum(w.focused for w in wins) <= 1


# ---- the Settings switches --------------------------------------------------------------------

def test_switched_off_tools_refuse(monkeypatch):
    monkeypatch.setattr(tools, "load", lambda: {**load(), "computer_control": False, "screen_access": False})
    r = asyncio.run(tools.window.handler({"window": "notepad", "action": "focus"}))
    assert r.get("is_error") and "switched off" in r["content"][0]["text"]
    r = asyncio.run(tools.look_at_screen.handler({}))
    assert r.get("is_error") and "look at the screen" in r["content"][0]["text"]


def test_the_gate_refuses_switched_off_tools_without_asking(tmp_path, monkeypatch):
    from chronos import app as app_mod
    from test_flow import FakeEngine, until
    monkeypatch.setattr(app_mod, "STATE_DIR", tmp_path)
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    cfg = load()
    cfg.update(face_port=port, permission_mode="ask", vault_dir=str(tmp_path / "vault"), screen_access=False)
    a = app_mod.Chronos(cfg, text_only=True, mute=True, open_browser=False)
    a.mouth.engine = FakeEngine()
    assert computer.ON_LOOK == a.bus.looked          # the app lights the face for every picture

    async def go():
        a.loop = asyncio.get_running_loop()
        r = await a._gate("mcp__chronos__look_at_screen", {}, None)
        assert r.behavior == "deny" and a.pending is None and "Settings" in r.message
        # switched back on (as the Settings page does, live): now it's asked
        a.cfg["screen_access"] = True
        task = asyncio.create_task(a._gate("mcp__chronos__look_at_screen", {}, None))
        await until(lambda: a.pending is not None)
        assert a.bus.snapshot()["pending"]["what"] == "look at your screen"
        a._answer_pending("yes")
        assert (await task).behavior == "allow"
        # arranging windows is never asked, but never happens in background work
        assert (await a._gate("mcp__chronos__window", {"window": "x", "action": "focus"}, None)).behavior == "allow"
        a.background = True
        assert (await a._gate("mcp__chronos__window", {"window": "x", "action": "focus"}, None)).behavior == "deny"
        a.background = False

    try:
        asyncio.run(go())
    finally:
        a.mouth.shutdown()
    ev = [(e["tier"], e["decision"], e["by"]) for e in activity.recent(20) if e["kind"] == "permission"]
    assert ev == [("medium", "refused", "settings"), ("medium", "approved", "voice"), ("low", "allowed", "rule"),
                  ("low", "refused", "background")]
    a.bus.looked()
    assert a.bus.snapshot()["screen_at"] > 0


# ---- your Chrome (Claude in Chrome) -----------------------------------------------------------

def chrome(name: str, ti: dict | None = None) -> risk.Risk:
    return risk.classify(f"mcp__claude-in-chrome__{name}", ti or {}, vault_dir=V)


@pytest.mark.parametrize("name,ti,expected", [
    ("tabs_context_mcp", {}, "low"), ("list_connected_browsers", {}, "low"),
    ("navigate", {"url": "https://example.com"}, "medium"), ("tabs_create_mcp", {}, "low"), ("tabs_close_mcp", {"tabId": 1}, "low"),
    ("get_page_text", {}, "medium"), ("read_page", {}, "medium"), ("find", {"query": "x"}, "medium"),
    ("computer", {"action": "screenshot"}, "medium"), ("computer", {"action": "scroll"}, "medium"),
    ("computer", {"action": "left_click", "coordinate": [1, 2]}, "high"),
    ("computer", {"action": "type", "text": "hi"}, "high"), ("computer", {}, "high"),
    ("form_input", {"ref": "r1", "value": "x"}, "high"), ("javascript_tool", {"text": "1"}, "high"),
    ("file_upload", {}, "high"), ("browser_batch", {"actions": []}, "high"), ("shortcuts_execute", {}, "high"),
    ("something_new", {}, "high"),
])
def test_browser_tiers(name, ti, expected):
    r = chrome(name, ti)
    assert r.tier == expected and r.foreground_only       # never from background work


def test_browser_asks_read_naturally():
    say = lambda name, ti: gate.describe(f"mcp__claude-in-chrome__{name}", ti)[0]
    assert say("computer", {"action": "left_click", "action_summary": "Clicks the Send button"}) == \
        "click the Send button in your browser"
    assert say("form_input", {"action_summary": "Sets the delivery date to 29 September."}) == \
        "set the delivery date to 29 September in your browser"
    assert say("computer", {"action": "left_click", "action_summary": "Weird phrasing here"}) == \
        "do this in your browser: weird phrasing here"
    assert say("navigate", {"url": "https://news.example.org/a"}) == "open news.example.org in your browser"
    assert say("get_page_text", {}) == "read the page in your browser"
    r = chrome("computer", {"action": "left_click"})
    assert gate.ask_line("click the Send button in your browser", r) == (
        "Quick check, this one clicks or types on a website, signed in as you: "
        "I want to click the Send button in your browser. Okay?")


def test_chrome_is_off_unless_switched_on():
    from chronos.brain import Brain
    from chronos.config import BROWSER_NOTE
    off = Brain(load(), can_use_tool=None)._options(None)
    assert off.extra_args == {"no-chrome": None} and BROWSER_NOTE not in off.system_prompt["append"]
    on = Brain({**load(), "chrome_browser": True}, can_use_tool=None)._options(None)
    assert on.extra_args == {"chrome": None} and BROWSER_NOTE in on.system_prompt["append"]
    assert "mcp__chronos__type_text" not in off.allowed_tools and "mcp__chronos__list_windows" in off.allowed_tools


def test_the_gate_judges_everything_not_pre_approved():
    from chronos import brain
    ask = asyncio.run(brain._route({"tool_name": "mcp__claude-in-chrome__tabs_close_mcp"}, "t1", None))
    assert ask["hookSpecificOutput"]["permissionDecision"] == "ask"      # Claude Code can't approve it alone
    for name in ("Read", "ToolSearch", "Skill", "mcp__chronos__current_time", "mcp__chronos__list_windows"):
        assert asyncio.run(brain._route({"tool_name": name}, "t", None)) == {}
    assert asyncio.run(brain._route({"tool_name": "mcp__chronos__type_text"}, "t", None)) != {}
