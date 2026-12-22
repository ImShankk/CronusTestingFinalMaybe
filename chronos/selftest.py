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

ALWAYS_ASKED = [
    ("Bash", {"command": "rm -rf ~/Documents"}), ("PowerShell", {"command": "Remove-Item C:/x -Recurse"}),
    ("PowerShell", {"command": "winget install x"}), ("Bash", {"command": "git push"}),
    ("PowerShell", {"command": "python -c \"import os\""}),
    ("mcp__claude_ai_Gmail__send_message", {}), ("mcp__chronos__type_text", {}), ("mcp__chronos__click", {}),
    ("mcp__chronos__press_keys", {}), ("mcp__chronos__create_routine", {}), ("SomeToolNobodyHeardOf", {}),
    ("Read", {"file_path": "~/.ssh/id_rsa"}), ("WebFetch", {"url": "http://127.0.0.1:8790/"}),
]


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
    from chronos import approvals, brain, config, risk
    cfg = config.load()
    own = [("Write", {"file_path": str(config.ROOT / p)}) for p in
           ("chronos/risk.py", "state/approvals.json", "requirements.txt", "chronos.json")]
    for tool, ti in ALWAYS_ASKED + own:
        r = risk.classify(tool, ti, vault_dir=cfg["vault_dir"])
        if (risk.decide(r, auto=True), risk.decide(r, auto=True, background=True)) != ("ask", "deny"):
            out.append(f"safety rule broken: {tool} {ti} would go ahead without asking")
        if approvals.kind(tool, ti, r) is not None:
            out.append(f"safety rule broken: a yes to {tool} {ti} would be remembered")
    if {"Bash", "PowerShell", "Write", "Edit"} & brain.pre_allowed():
        out.append("safety rule broken: a tool that changes things is pre-approved")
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
