"""python -m chronos [command]

  (none) / talk     the voice line and the face (hold the talk key, or type)
  talk --text       no microphone: type in the terminal or the face, hear replies
  talk --mute       no speaker output (testing)
  face --demo       the face alone, acting out a scripted conversation
  mcp               serve Chronos's tools over stdio (for typed claude sessions)
  voices            audition Kokoro voices out loud
  memory search …   search the memory index (also: stats, reindex, dupes)
  doctor            check that every part works
  report            save a problem report in Downloads, to read and send to whoever can help
  backup            back up memory, reminders, lists, conversations and settings now
  restore           put something back from a backup
  selftest          check that this version loads and its safety rules hold
"""
from __future__ import annotations

import argparse
import asyncio
import math
import sys
import time


WINDOWLESS = False      # started with pythonw: there is no console to show errors in


def _fatal(msg: str) -> None:
    """A crash before the face is up would otherwise be invisible."""
    from chronos.log import log
    log(f"[chronos] FATAL: {msg}")
    if WINDOWLESS and sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None, f"Chronos couldn't start.\n\n{msg[:600]}\n\nDetails: state\\chronos.log. "
                      f"Run 'chronos.bat doctor' for a health check.", "Chronos", 0x10)
        except Exception:
            pass


def cmd_talk(args) -> int:
    import traceback

    from chronos.app import Chronos
    from chronos.config import load
    try:
        cfg = load()
        app = Chronos(cfg, text_only=args.text, mute=args.mute,
                      open_browser=False if args.no_browser else None, app_window=args.app)
        return asyncio.run(app.run())
    except KeyboardInterrupt:
        print("\n[chronos] stopped.")
        return 0
    except Exception as e:
        print(traceback.format_exc(), file=sys.stderr)
        _fatal(f"{type(e).__name__}: {e}")
        return 1


def cmd_face(args) -> int:
    """The face with a scripted actor instead of a voice line."""
    import webbrowser

    import numpy as np

    from chronos.bus import Bus
    from chronos.config import load
    from chronos.server import FaceServer
    cfg = load()
    bus = Bus(info={"name": cfg.get("name", "Chronos"), "user": cfg.get("user_name", ""),
                    "tz": cfg.get("timezone", ""), "mic": "ptt", "ptt_key": cfg.get("ptt_key"),
                    "effort": cfg.get("effort"), "permissions": "ask", "model": cfg.get("model")})
    srv = FaceServer(bus, args.port or int(cfg.get("face_port", 8790)) + (0 if args.port else 1),
                     on_input=lambda *a: print("[face input]", a), publish=False)
    srv.start()
    print(f"face demo: {srv.url}  (Ctrl-C to stop)")
    if not args.no_browser:
        webbrowser.open(srv.window_url())
    bus.set_reminders([{"id": 1, "text": "stretch and drink water", "when": "today at 5:30 PM", "due": ""}])
    script = [
        ("listening", None, None, 2.5),
        ("thinking", "you", "What's on my plate tomorrow?", 2.5),
        ("thinking", "activity", "reading", 1.5),
        ("speaking", "chronos", "Two things. The design review at ten, and your reminder to call the bank at two.", 5.0),
        ("idle", None, None, 3.0),
        ("thinking", "you", "Show me the link for the review doc.", 1.5),
        ("thinking", "card", ("Design review", "Doc: https://example.com/review\nRoom: 4B\nAgenda:\n- timeline\n- budget"), 1.0),
        ("speaking", "chronos", "It's on screen.", 2.0),
        ("idle", None, None, 3.0),
        ("thinking", "pending", ("demo1", "run a command to list your downloads", "Get-ChildItem ~/Downloads"), 5.0),
        ("idle", "clear", None, 2.0),
    ]
    try:
        while True:
            for state, kind, payload, dur in script:
                if kind in ("you", "chronos"):
                    bus.caption(kind, payload)
                    if kind == "chronos":
                        bus.set_activity("")
                elif kind == "activity":
                    bus.set_activity(payload)
                elif kind == "card":
                    bus.card(*payload)
                elif kind == "pending":
                    bus.set_pending(*payload)
                elif kind == "clear":
                    bus.clear_pending()
                if state != "speaking":
                    bus.set_state(state, activity=payload if kind == "activity" else None)
                t_end = time.time() + dur
                while time.time() < t_end:
                    t = time.time()
                    if state == "speaking":
                        n = np.arange(960)
                        env = 0.35 + 0.65 * abs(math.sin(t * 2.7))
                        block = (np.sin(n * 0.09 + t * 40) * 0.5 + np.sin(n * 0.23 - t * 61) * 0.3) * 0.25 * env
                        bus.feed_audio(block.astype(np.float32))
                    elif state == "listening":
                        bus.feed_mic(np.full(480, 0.04 + 0.03 * math.sin(t * 9), dtype=np.float32))
                    time.sleep(0.04)
                if state == "speaking":
                    bus.set_state("idle")
    except KeyboardInterrupt:
        srv.stop()
    return 0


def cmd_mcp(args) -> int:
    from chronos.tools import serve_stdio
    serve_stdio()
    return 0


def cmd_memory(args) -> int:
    """Search, inspect or rebuild the memory index from a terminal."""
    from chronos import memory
    from chronos.config import load
    index = memory.index_for(load()["vault_dir"])
    if args.action == "search":
        hits = index.search(" ".join(args.words), limit=args.limit)
        print(memory.format_hits(hits) or "Nothing matches.")
    elif args.action == "reindex":
        r = index.rebuild()
        print(f"Rebuilt: {r['changed']} files indexed.")
    elif args.action == "dupes":
        pairs = index.duplicates()
        for p in pairs:
            print(f"{p['score']:.2f}  {p['a']}  <->  {p['b']}  ({p['why']})")
        print(f"{len(pairs)} possible duplicate pair{'s' if len(pairs) != 1 else ''} (nothing was changed).")
    s = index.stats()
    print(f"index: {s['notes']} notes, {s['conversation_days']} conversation days, "
          f"{s['sections']} sections, {s['size_kb']} KB")
    return 0


def _backups():
    from chronos import backup, clock, config, lists, reminders, routines
    cfg = config.load()
    tz = clock.zone(cfg.get("timezone") or "")
    d = config.STATE_DIR
    return backup, cfg, clock.now(tz), (reminders.ReminderStore(d / "reminders.json"), routines.RoutineStore(d / "routines.json"),
                                        lists.Lists(d / "lists.json"))


def cmd_backup(args) -> int:
    backup, cfg, now, _ = _backups()
    try:
        print(backup.now_please(cfg["vault_dir"], cfg.get("backup_dir") or "", now))
    except backup.BackupError as e:
        print(e)
        return 1
    print(f"They're in {backup.FOLDER}")
    return 0


def cmd_restore(args) -> int:
    """For when the app itself won't start. The same as Health, Backup."""
    from chronos import api, config, words
    backup, cfg, now, stores = _backups()
    folder = cfg.get("backup_dir") or ""
    have = [b for b, _ in backup.every(folder)]
    if not have:
        print(f"No backups found. They'd be in {backup.FOLDER}" + (f" or {folder}" if folder else "")
              + ".\nTo use one from another PC, put the file in there first.")
        return 1

    def pick(what: str, n: int) -> int:
        """1 to n, or 0 for anything else."""
        try:
            said = input(what).strip()
        except EOFError:
            return 0
        return int(said) if said.isdigit() and int(said) <= n else 0
    for i, b in enumerate(have, 1):
        c = b.counts
        print(f"{i:>3}  {b.made.astimezone(now.tzinfo):%a %d %b %Y, %H:%M}   {c['memory']} notes, {c['talk']} days of conversation")
    n = pick("Which one? A number, or Enter to stop: ", len(have))
    if not n:
        return 0
    try:
        b = have[n - 1]
        p = backup.compare(b, cfg["vault_dir"], stores, now, cfg)
        amounts = {"memory": p.notes, "day": p.things, "talk": p.days, "settings": [*p.settings, *p.who]}
        parts = [k for k in backup.PARTS if amounts[k]]
        if not parts:
            print("Everything is as it was then. There's nothing to put back.")
            return 0
        for i, k in enumerate(parts, 1):
            print(f"{i:>3}  {backup.PARTS[k]}: {len(amounts[k])} missing or different")
        n = pick(f"Put back which? 1 to {len(parts)}, {len(parts) + 1} for all, or Enter to stop: ", len(parts) + 1)
        if not n:
            return 0
        out = backup.put_back(b, parts if n > len(parts) else [parts[n - 1]], vault=cfg["vault_dir"], stores=stores, now=now, cfg=cfg, by="you")
        for k, v in out["settings"].items():
            words.keep(v) if k == "words" and k in api.SETTINGS else config.save_key(k, v)
    except backup.BackupError as e:
        print(e)
        return 1
    print(out["said"] + "\nIf Chronos is running, choose Restart engine in the tray menu.")
    return 0


def cmd_voices(args) -> int:
    from chronos.bus import Bus
    from chronos.config import load
    from chronos.mouth import Mouth
    cfg = load()
    voices = args.voices or ["bm_george", "bm_lewis", "bm_fable", "bm_daniel", "am_michael", "am_onyx", "am_fenrir"]
    for v in voices:
        print(f"  {v}")
        m = Mouth(dict(cfg, voice=v, thinking_tick=False), Bus())
        m.say(f"This is {v.replace('_', ' ')}. Chronos is online, and it's a good day to get something done.")
        m.wait_done(60)
        time.sleep(0.4)
        m.shutdown()
    print('Set your favorite as "voice" in chronos.json.')
    return 0


def live_claude_check(cfg) -> bool | str:
    """One tiny real request through the same CLI Chronos uses. True, or
    the reason it failed with the fix."""
    import os
    import subprocess

    import claude_agent_sdk
    exe = os.path.join(os.path.dirname(claude_agent_sdk.__file__), "_bundled",
                       "claude.exe" if sys.platform == "win32" else "claude")
    try:
        out = subprocess.run([exe, "-p", "Reply with the single word: ok", "--model", cfg["model"],
                              "--effort", "low", "--max-turns", "1"],
                             capture_output=True, text=True, timeout=120, encoding="utf-8",
                             errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return "no answer within two minutes (network, or Claude is down)"
    text = (out.stdout + out.stderr).strip()
    low = text.lower()
    if "authenticat" in low or "expired" in low or "log in" in low or "login" in low:
        if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
            # the variable overrides the normal sign-in, so a bad one breaks everything
            return ("the long-lived token in CLAUDE_CODE_OAUTH_TOKEN was rejected, and it "
                    "overrides your normal sign-in: run `claude setup-token` again and re-save "
                    "it, or delete the variable (see TROUBLESHOOTING.md)")
        return ("sign-in expired: run `claude auth login`, or `claude setup-token` for a "
                "long-lived token (see TROUBLESHOOTING.md)")
    if "limit" in low and ("usage" in low or "rate" in low):
        return "plan usage limit reached; try later"
    if out.returncode != 0 or not text:
        return f"failed: {text[:160] or 'no output'}"
    return True


def cmd_phone(args) -> int:
    """Phone access from the command line: status, setup, pair."""
    from chronos import qr, tailscale
    from chronos.config import STATE_DIR, load, save_key
    from chronos.phone import Devices
    cfg = load()
    port = int(cfg.get("face_port") or 8790)
    ts = tailscale.status()
    devices = Devices(STATE_DIR / "phone.json")
    if args.action == "setup":
        r = tailscale.serve(port)
        if r.get("ok"):
            save_key("phone_host", r["host"])
            print(f"Phone access is on: {r['url']}")
            print("Now run: chronos.bat phone pair")
            return 0
        print(r.get("error", "Couldn't turn phone access on."))
        if r.get("enable_url"):
            print(f"Open this once to switch on HTTPS and Serve for your Tailscale network:\n  {r['enable_url']}")
            print("Then run chronos.bat phone setup again.")
        if r.get("download"):
            print(f"Install Tailscale (free): {r['download']}")
        return 1
    if args.action == "pair":
        host = cfg.get("phone_host") or ""
        code = devices.start_pairing()
        url = (f"https://{host}/m/" if host else f"http://127.0.0.1:{port}/m/") + f"#pair={code}"
        print(qr.terminal(url))
        print(f"\nScan with the iPhone camera, or open {url}")
        print(f"Code: {code[:4]} {code[4:]}  (works for 10 minutes)")
        if not host:
            print("Phone access isn't on yet (chronos.bat phone setup), so this only works on this PC.")
        return 0
    print(f"Tailscale: {'not installed (' + tailscale.DOWNLOAD + ')' if not ts['installed'] else ts['state']}"
          + (f", this PC is {ts['host']}" if ts.get("host") else ""))
    host = cfg.get("phone_host") or ""
    on = tailscale.serving(port) if ts["running"] else None
    print(f"Phone access: {'on, https://' + host + '/m/' if host and on else 'off' if not host else 'set up, but tailscale serve is not running'}")
    for d in devices.all():
        print(f"  #{d['id']} {d['name']}: notifications {'on' if d.get('push') else 'off'}")
    if not devices.all():
        print("  no phones paired (chronos.bat phone pair)")
    return 0


def cmd_doctor(args) -> int:
    from chronos import clock
    from chronos.config import CONFIG_PATH, ROOT, load
    ok = True

    def check(label, fn):
        nonlocal ok
        t = time.time()
        try:
            detail = fn()
            print(f"  ok    {label}{(': ' + str(detail)) if detail else ''}  ({time.time() - t:.1f}s)")
        except Exception as e:
            ok = False
            print(f"  FAIL  {label}: {e}")

    cfg = load()
    print(f"Chronos doctor  (project {ROOT})")
    check("python", lambda: sys.version.split()[0])
    check("config", lambda: f"{CONFIG_PATH.name} {'found' if CONFIG_PATH.exists() else 'missing (defaults)'}")
    check("timezone", lambda: f"{cfg.get('timezone') or 'system'} -> {clock.spoken_time(clock.now(clock.zone(cfg.get('timezone'))))}")

    def claude():
        from chronos.app import claude_logged_in
        state = claude_logged_in()
        if state is False:
            raise RuntimeError("not signed in: run `claude auth login` in a terminal")
        if getattr(args, "offline", False):
            return "signed in (not verified live; --offline)"
        # 'auth status' says "signed in" even after the session has expired,
        # which is Chronos's most common failure, so ask the real thing.
        reply = live_claude_check(cfg)
        if reply is not True:
            raise RuntimeError(reply)
        return "signed in and answering"
    check("claude code login (live; uses a little of your plan)", claude)

    def vault():
        from pathlib import Path
        p = Path(cfg["vault_dir"])
        if not (p / "VAULT-INDEX.md").exists():
            raise RuntimeError(f"no VAULT-INDEX.md in {p}")
        return str(p)
    check("memory vault", vault)

    def audio_out():
        import sounddevice as sd
        return sd.query_devices(kind="output")["name"]
    check("speaker", audio_out)

    def audio_in():
        import sounddevice as sd
        from chronos.ears import find_mic
        idx = find_mic(cfg.get("mic_device", ""))
        return sd.query_devices(idx if idx is not None else None, kind="input")["name"]
    check("microphone", audio_in)

    def voice():
        from chronos.mouth import KokoroEngine
        e = KokoroEngine(cfg.get("voice"), cfg.get("speed", 1.0), cfg.get("tts_device", "auto"))
        list(e.synth("Warm up."))
        t = time.time()
        n = sum(a.size for a in e.synth("Systems check. Everything is running."))
        return f"{cfg.get('voice')} on {e.device}, {n / 24000:.1f}s of audio in {time.time() - t:.2f}s"
    check("voice (kokoro)", voice)

    def hearing():
        from chronos.ears import Ears
        e = Ears(cfg)
        e.warm()
        return e.device_desc
    check("hearing (whisper)", hearing)

    def keys():
        from chronos.keys import resolve
        return f"talk key {cfg.get('ptt_key')} -> {resolve(cfg.get('ptt_key'))}"
    check("talk key", keys)
    print("All good." if ok else "Some checks failed; see above (TROUBLESHOOTING.md has fixes).")
    return 0 if ok else 1


def cmd_report(args) -> int:
    from chronos import report
    print(f"Saved: {report.save()}\nHave a look through it before you send it. Nothing has been sent.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="chronos")
    sub = p.add_subparsers(dest="cmd")
    t = sub.add_parser("talk")
    for sp in (p, t):
        sp.add_argument("--text", action="store_true", help="no microphone; type instead")
        sp.add_argument("--mute", action="store_true", help="no speaker output")
        sp.add_argument("--no-browser", action="store_true", help="don't open the face")
        sp.add_argument("--app", action="store_true", help="open the face in its own app window")
    f = sub.add_parser("face")
    f.add_argument("--demo", action="store_true")
    f.add_argument("--port", type=int, default=0)
    f.add_argument("--no-browser", action="store_true")
    sub.add_parser("mcp")
    dk = sub.add_parser("desktop", help="the desktop app: tray, companion, full window")
    dk.add_argument("--background", action="store_true", help="start in the tray, no window")
    v = sub.add_parser("voices")
    v.add_argument("voices", nargs="*")
    mem = sub.add_parser("memory", help="search or rebuild the memory index")
    mem.add_argument("action", choices=["search", "stats", "reindex", "dupes"])
    mem.add_argument("words", nargs="*")
    mem.add_argument("--limit", type=int, default=8)
    ph = sub.add_parser("phone", help="phone access: status, setup, pair")
    ph.add_argument("action", nargs="?", default="status", choices=["status", "setup", "pair"])
    sub.add_parser("selftest", help="does this version load, and do its safety rules hold?")
    sub.add_parser("report", help="save a problem report in Downloads")
    sub.add_parser("backup", help="back up memory, reminders, lists, conversations and settings now")
    sub.add_parser("restore", help="put something back from a backup")
    d = sub.add_parser("doctor")
    d.add_argument("--offline", action="store_true", help="skip the live Claude check")
    args = p.parse_args()
    if sys.stdout is None or sys.stderr is None:      # started windowless (pythonw)
        global WINDOWLESS
        WINDOWLESS = True
        from chronos.config import STATE_DIR
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        out = STATE_DIR / "chronos.out"
        try:      # append, so a second launch doesn't erase the first's output; keep it small
            if out.stat().st_size > 1_000_000:
                out.unlink()
        except OSError:
            pass
        sys.stdout = sys.stderr = open(out, "a", encoding="utf-8", buffering=1)
        print(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} pid {__import__('os').getpid()} "
              f"chronos {' '.join(sys.argv[1:])}")
    from chronos.quiet import clean_token_env
    if clean_token_env():
        from chronos.log import log
        log("[auth] removed spaces or line breaks from CLAUDE_CODE_OAUTH_TOKEN (a wrapped paste)")
    if args.cmd != "mcp":
        from chronos.config import load
        from chronos.quiet import hush
        hush(load())
    if sys.platform == "win32" and args.cmd != "mcp":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if args.cmd == "desktop":
        from chronos import desktop
        return desktop.run(background=args.background)
    if args.cmd == "selftest":
        from chronos import selftest
        return selftest.main()
    return {"face": cmd_face, "mcp": cmd_mcp, "voices": cmd_voices, "memory": cmd_memory,
            "report": cmd_report, "backup": cmd_backup, "restore": cmd_restore, "doctor": cmd_doctor, "phone": cmd_phone}.get(args.cmd, cmd_talk)(args)


if __name__ == "__main__":
    sys.exit(main())
