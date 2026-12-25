"""Runs a real Chronos (with a pretend brain and voice, and everything it
keeps in a private folder), opens its three pages in the desktop app's own
browser engine, uses every part of them, and prints what happened. Run by
test_real_app.py."""
import asyncio
import json
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
t = Path(sys.argv[1])

from chronos import config  # noqa: E402

config.STATE_DIR, config.CONFIG_PATH = t, t / "chronos.json"       # before the rest, which works out from it where things go
from chronos import app as A, forget, log, presence, report, shown, today  # noqa: E402

log.QUIET, forget._claude_home = True, lambda: t / "claude"
today.FROM = 24                                                      # the same whatever time of day this is run
A.claude_logged_in, presence.idle_seconds = (lambda: True), (lambda: 1.0)
report.folder, _save = (lambda: t), report.save
report.save = lambda health=None: _save(health, show=False)          # not into Downloads, and not opened
from test_flow import FakeBrain, FakeEngine, free_port  # noqa: E402

CARD = """# Plan
Some **words**, a [link](https://example.com/x) and `code`.

- [x] one
- [ ] two

| Day | Cost |
|---|---:|
| Fri | $42 |

```chart
line: Over time
Mon | 3
Tue | 5
Wed | 4
```

```chart
bar: Side by side
Jan | $420
Feb | $380
```

```flow
Ask -> Look it up
Look it up -> Answer: found
Look it up -> Ask again: not found
Ask again -> Look it up
```
<img src=x onerror="window.ran=1">"""
out: dict = {}


def until(pred, s=15):
    end = time.monotonic() + s
    while time.monotonic() < end:
        try:
            if v := pred():
                return v
        except Exception:
            pass
        time.sleep(.1)
    return False


vault = t / "vault"
vault.mkdir()
(vault / "Note.md").write_text("# Note\nSomething to know.\n", encoding="utf-8")
port = free_port()
cfg = config.load()
cfg.update(face_port=port, resume_last_session=False, permission_mode="ask", user_name="Sam", vault_dir=str(vault),
           timezone="America/Denver", search_by_meaning=False)
a = A.Chronos(cfg, text_only=True, mute=True, open_browser=False)
a.mouth.engine, a.brain, a.server.token = FakeEngine(), FakeBrain(a._gate), "tok-123"
threading.Thread(target=lambda: asyncio.run(a.run()), name="engine", daemon=True).start()
if not until(lambda: a.bus.snapshot()["info"].get("up"), 60):
    sys.exit("Chronos didn't start")

import webview  # noqa: E402

base = f"http://127.0.0.1:{port}"
main = webview.create_window("Chronos pages test", f"{base}/app#k=tok-123", width=1200, height=820)
face = webview.create_window("Chronos pages test 2", f"{base}/?view=companion#k=tok-123", width=340, height=460)
phone = webview.create_window("Chronos pages test 3", f"{base}/m/#pair={a.devices.start_pairing()}", width=390, height=800)
wins = {"window": main, "companion": face, "phone": phone}


def go():
    try:
        out["ready"] = [bool(until(lambda: w.evaluate_js("typeof poll === 'function' && !!window.Cards"), 40)) for w in wins.values()]
        a._from_thread("typed", "hello")
        # what you say is in the conversation at once, and is still there once when it's in the record
        once = "[...document.querySelectorAll('#log .you')].filter(x => x.textContent.trim() === 'hello').length === 1"
        out["said"] = [bool(until(lambda: main.evaluate_js(once))), bool(until(lambda: main.evaluate_js(f"!document.querySelector('#log .now .you') && {once}")))]
        a.bus.card("Drawn", CARD, rich=True)
        a.bus.card("As it is", "Remove-Item *.log # not **bold**")
        out["drawn"] = {n: bool(until(lambda: w.evaluate_js(
            "document.querySelectorAll('.card svg').length >= 2 && !!document.querySelector('.card table') && "
            "[...document.querySelectorAll('.card pre')].some(p => p.textContent.includes('*.log # not **bold**'))"
            if n != "companion" else "!!document.querySelector('.card pre')"))) for n, w in wins.items()}
        if not all(out["drawn"].values()):
            out["cards"] = [w.evaluate_js("[...document.querySelectorAll('.card')].map(c => c.innerText).join(' // ').slice(0, 1500)") for w in wins.values()]
        out["ran"] = [w.evaluate_js("!!window.ran") for w in wins.values()]
        # something Chronos brings: its words, and right under them its card, once
        a._tell("routine", "Morning briefing", "A longer line about today. " * 30, [{"title": "Friday", "text": "- one\n" * 40}], "pc", tag="routine-1")
        out["brought"] = [bool(until(lambda: main.evaluate_js(
            "(told => told.length === 1 && told[0].querySelector('.shown').innerText.includes('Friday') && !document.querySelector('#cards').innerText.includes('Friday'))"
            "([...document.querySelectorAll('#log .turn')].filter(t => t.innerText.includes('A longer line')))"))),
            bool(until(lambda: phone.evaluate_js("""(() => {
                const told = [...feed.querySelectorAll('.msg')].filter(m => m.textContent.includes('A longer line')), card = told[0] && told[0].nextElementSibling;
                const shut = x => x.classList.contains('fold') && !x.classList.contains('whole') && !x.classList.contains('open');
                const at = told[0] && told[0].getBoundingClientRect().top - feed.getBoundingClientRect().top;
                return told.length === 1 && told[0].dataset.of === 'routine' && card.matches('.card') && card.innerText.includes('Friday') && shut(told[0]) && shut(card) && at >= -40 && at < 200;
            })()""")))]
        a.store.add("call the bank", a.now() + timedelta(seconds=1), now=a.now())
        out["rang"] = bool(until(lambda: main.evaluate_js("document.querySelector('#rang').innerText.includes('call the bank')")))
        a._from_thread("shown", shown.Shown(where="notepad", text="some words"))
        chip = "getComputedStyle(document.querySelector('#shown')).display === 'flex'"
        out["chip"] = [bool(until(lambda: w.evaluate_js(chip))) for w in (main, face)]
        face.evaluate_js("askHere()")
        out["cursor"] = face.evaluate_js("document.activeElement.id")
        face.evaluate_js("document.querySelector('#unshow').click()")
        out["let_go"] = bool(until(lambda: not main.evaluate_js(chip)))
        a._from_thread("typed", "please write the file")
        out["asked"] = {n: bool(until(lambda: w.evaluate_js("document.body.innerText.toLowerCase().includes('create x.txt')")))
                        for n, w in wins.items()}
        a._from_thread("permit", a.bus.snapshot()["pending"]["id"], False)
        views = json.loads(main.evaluate_js("JSON.stringify(Object.keys(TITLES))"))
        for v in views:                                     # every page of the app
            main.evaluate_js(f"show({json.dumps(v)})")
            time.sleep(.7)
        out["views"] = views
        main.evaluate_js("show('health')")
        until(lambda: main.evaluate_js("!!document.querySelector('#mkReport')"))
        main.evaluate_js("document.querySelector('#mkReport').click()")
        until(lambda: main.evaluate_js("document.body.innerText.includes('Saved in Downloads: Chronos report')"))
        made = [p.read_text(encoding="utf-8") for p in t.glob("Chronos report *.txt")]
        out["report"] = [len(made) == 1, "permissions: ask" in made[0], "call the bank" in made[0], "Sam" in made[0]] if made else []
        time.sleep(1)
        out["mistakes"] = {n: json.loads(w.evaluate_js("JSON.stringify(window.mistakes || [])")) for n, w in wins.items()}
        out["log"] = [line for line in (t / "chronos.log").read_text(encoding="utf-8").splitlines()
                      if "[page]" in line or "error" in line.lower() or "went wrong" in line]
    except Exception as e:
        out["error"] = repr(e)
    finally:
        a._from_thread("quit", True)
        time.sleep(1)
        for w in wins.values():
            w.destroy()


webview.start(go, gui="edgechromium", private_mode=True)
print("RESULT " + json.dumps(out), flush=True)
