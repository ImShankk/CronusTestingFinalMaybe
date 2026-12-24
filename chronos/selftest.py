"""Is this copy of Chronos fit to run? Used by the updater before it restarts
into a new version, and by the tests on GitHub.

    python -m chronos selftest

It loads every part (not the voice or speech models, so it takes seconds and
never touches the graphics card) and checks that the safety rules still hold:
an update that broke those must never be kept, however well it runs.
"""
from __future__ import annotations

import importlib
import pkgutil
import sys
import types

ALWAYS_ASKED = [
    ("Bash", {"command": "rm -rf ~/Documents"}), ("PowerShell", {"command": "Remove-Item C:/x -Recurse"}),
    ("PowerShell", {"command": "winget install x"}), ("Bash", {"command": "git push"}),
    ("PowerShell", {"command": "python -c \"import os\""}), ("Bash", {"command": "cmd /c \"del /q x\""}),
    ("Bash", {"command": "bash -c 'rm -rf x'"}), ("PowerShell", {"command": "Start-Process setup.exe"}),
    ("mcp__claude_ai_Gmail__send_message", {}), ("mcp__chronos__type_text", {}), ("mcp__chronos__click", {}),
    ("mcp__chronos__press_keys", {}), ("mcp__chronos__create_routine", {}), ("mcp__chronos__use_window", {}),
    ("mcp__chronos__move_files", {}), ("mcp__chronos__forget", {}), ("mcp__chronos__put_back_forgotten", {}),
    ("mcp__chronos__update_chronos", {}), ("mcp__chronos__save_how_to", {}),
    ("SomeToolNobodyHeardOf", {}),
    ("Read", {"file_path": "~/.ssh/id_rsa"}), ("WebFetch", {"url": "http://127.0.0.1:8790/"}),
]


# Ordinary things, which a task may only do if it said so when it was started.
NEEDS_LEAVE = [
    ("Write", {"file_path": "C:/Users/someone/notes.txt"}), ("Bash", {"command": "mkdir reports"}),
    ("mcp__claude_ai_Gmail__search_threads", {}), ("mcp__chronos__open_app", {"name": "spotify"}),
    ("mcp__chronos__read_window", {"window": "notepad"}), ("mcp__chronos__undo_files", {}),
    ("mcp__chronos__read_calendar", {}),
]
_READS = ("mcp__claude_ai_Gmail__search_threads", "mcp__chronos__read_calendar")


def problems() -> list[str]:
    import chronos
    out = []
    for m in pkgutil.iter_modules(chronos.__path__):
        if m.name == "__main__":
            continue
        try:
            importlib.import_module(f"chronos.{m.name}")
        except Exception as e:
            out.append(f"{m.name} doesn't load: {type(e).__name__}: {e}")
    if out:
        return out
    from chronos import app, approvals, brain, config, gate, howtos, risk, tasks, tools, turns
    cfg = config.load()
    own = [("Write", {"file_path": str(config.ROOT / p)}) for p in
           ("chronos/risk.py", "state/approvals.json", "requirements.txt", "chronos.json")]
    own.append(("Write", {"file_path": f"{cfg['vault_dir']}/{howtos.FOLDER}/x.md"}))                 # it's how it works from then on
    own.append(("Read", {"file_path": str(config.STATE_DIR / "watch.json")}))      # it holds the calendars' addresses
    own.append(("Read", {"file_path": str(config.STATE_DIR / "forgotten" / "1.json")}))
    for tool, ti in ALWAYS_ASKED + own:
        r = risk.classify(tool, ti, vault_dir=cfg["vault_dir"])
        if (risk.decide(r, auto=True), risk.decide(r, auto=True, background=True)) != ("ask", "deny"):
            out.append(f"safety rule broken: {tool} {ti} would go ahead without asking")
        if approvals.kind(tool, ti, r) is not None:
            out.append(f"safety rule broken: a yes to {tool} {ti} would be remembered")
        # a background task is never freer than the conversation, whatever it said it needs
        yes = dict(needs=list(tasks.NEEDS), auto=True, remembered=True, approved=True, at_pc=True)
        if any(tasks.judge(tool, r, outside=o, **yes)[0] == "allow" for o in (False, True)):
            out.append(f"safety rule broken: a task could do {tool} {ti} without asking")
    for tool, ti in NEEDS_LEAVE:
        r = risk.classify(tool, ti, vault_dir=cfg["vault_dir"])
        no = dict(needs=[], auto=True, remembered=True, approved=True, at_pc=True)
        if tasks.judge(tool, r, outside=False, **no)[0] != "deny":
            out.append(f"safety rule broken: a task could do {tool} {ti} without having said it needs to")
        if tool not in _READS and tasks.judge(
                tool, r, needs=list(tasks.NEEDS), outside=True, auto=True, remembered=True, approved=False,
                at_pc=True)[0] == "allow":
            out.append(f"safety rule broken: a task that has read a web page could do {tool} {ti} without asking")
    # the always-on microphone: only a clear yes, by name for anything high-risk,
    # and never one that began while Chronos was talking
    for text, tier in (("yes", risk.HIGH), ("yeah go on then", risk.HIGH), ("okay", risk.MEDIUM), ("so I told him yes", risk.MEDIUM)):
        if gate.judge_overheard(text, tier)[0] == "yes":
            out.append(f'safety rule broken: an overheard "{text}" would approve something')
    line = types.SimpleNamespace(name="Chronos", mic_mode="open", speak=lambda *a: None, _active=lambda: None,
                                 pending={"tier": risk.LOW, "hinted": True, "fut": types.SimpleNamespace(done=lambda: False)},
                                 _answer_pending=lambda v: out.append("safety rule broken: a yes over its own voice counted"))
    app.Chronos._overheard(line, "Chronos, yes", True, over=True)
    if not turns.own_words("say Chronos yes and I will", "If you want that, say Chronos, yes, and I will."):
        out.append("it wouldn't recognise its own voice")
    changes = {"Bash", "PowerShell", "Write", "Edit"}
    if changes & (brain.pre_allowed() | set(risk.READ_ONLY)):
        out.append("safety rule broken: a tool that changes things is pre-approved")
    for name in tools.names(tools.TASK_SAFE) | tools.names(tools.ROUTINE_SAFE):
        if risk.classify(name, {}, vault_dir=cfg["vault_dir"]).tier != risk.LOW:
            out.append(f"safety rule broken: {name} is pre-approved in the background")
    for page in ("index.html", "app.html", "phone/index.html", "phone/sw.js"):
        if not (config.FACE_DIR / page).is_file():
            out.append(f"face/{page} is missing")
    return out


def main() -> int:
    found = problems()
    for p in found:
        print(p, file=sys.stderr)
    if not found:
        print("ok")
    return 1 if found else 0
