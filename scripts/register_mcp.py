"""Register Chronos's tools for typed `claude` sessions in this folder.

Writes .mcp.json (the server, launched with this venv's Python) and turns it
on in .claude/settings.local.json so Claude Code doesn't ask every time. If
the folder has a .codex/ config, Codex gets the same server.
Re-run after moving the folder or the venv. Existing settings are kept.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def merge_json(path: Path, update) -> None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (FileNotFoundError, ValueError):
        data = {}
    update(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def write_codex(path: Path, python: str) -> None:
    """Replace the [mcp_servers.chronos] block in Codex's config, keeping
    everything else in the file."""
    import re
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    text = re.sub(r"(?ms)^\[mcp_servers\.chronos(?:\.env)?\]\n.*?(?=^\[(?!mcp_servers\.chronos)|\Z)", "", text)
    block = (f'[mcp_servers.chronos]\ncommand = "{python}"\nargs = ["-m", "chronos", "mcp"]\n\n'
             f'[mcp_servers.chronos.env]\nPYTHONPATH = "{ROOT.as_posix()}"\n')
    text = (text.rstrip() + "\n\n" if text.strip() else "") + block
    path.write_text(text, encoding="utf-8")


def main() -> int:
    python = Path(sys.executable).as_posix()

    def mcp(data):
        data.setdefault("mcpServers", {})["chronos"] = {
            "type": "stdio",
            "command": python,
            "args": ["-m", "chronos", "mcp"],
            "env": {"PYTHONPATH": ROOT.as_posix()},
        }

    def settings(data):
        enabled = data.setdefault("enabledMcpjsonServers", [])
        if "chronos" not in enabled:
            enabled.append("chronos")
        allow = data.setdefault("permissions", {}).setdefault("allow", [])
        for name in ("mcp__chronos__current_time", "mcp__chronos__list_reminders",
                     "mcp__chronos__set_reminder", "mcp__chronos__cancel_reminder",
                     "mcp__chronos__change_reminder",
                     "mcp__chronos__show_on_screen", "mcp__chronos__memory_search",
                     "mcp__chronos__list_windows", "mcp__chronos__list_routines",
                     "mcp__chronos__pause_routine", "mcp__chronos__cancel_routine",
                     "mcp__chronos__run_routine"):
            # only tools that look or touch Chronos's own state; the hands on
            # the computer (window, open_app, type_text, click...) and setting
            # up a routine stay asked
            if name not in allow:
                allow.append(name)

    merge_json(ROOT / ".mcp.json", mcp)
    merge_json(ROOT / ".claude" / "settings.local.json", settings)
    codex = ROOT / ".codex" / "config.toml"
    if codex.parent.is_dir():
        write_codex(codex, python)
    print(f"registered chronos tools ({python})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
