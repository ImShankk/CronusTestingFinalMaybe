"""Remembered approvals: a yes to a medium-risk kind of thing is kept, so it
isn't asked again; high-risk things are asked every time."""
import asyncio
import socket

import pytest

from chronos import activity, approvals, risk


def R(tier, reason=""):
    return risk.Risk(tier, reason) if reason else risk.Risk(tier, "x")


def _cmd(c):
    return approvals.kind("PowerShell", {"command": c}, R(risk.MEDIUM))


def test_only_plain_looking_commands_are_remembered():
    assert _cmd("git status") == "cmd:git status" and _cmd("git status -s") == "cmd:git status"
    assert _cmd('git commit -m "tidy the form"') == "cmd:git commit"
    assert _cmd("Get-ChildItem C:\\Users\\me\\Downloads") == "cmd:get-childitem"
    assert _cmd("dir") == "cmd:dir" and _cmd("tasklist.exe /v") == "cmd:tasklist"


@pytest.mark.parametrize("c", [
    # one yes to any of these would say nothing about what the next one does
    "python script.py", 'python -c "print(1)"', "node x.js", "npm run build", "powershell -File a.ps1",
    "cmd /c dir", "docker run x", "./tool", "C:\\evil\\dir.exe", "\"C:/evil/git.exe\" status", "robocopy a b",
    "move a b", "Set-Content a.txt x", "ping example.com",
    # a second command riding along with one that would be remembered
    "git status\nnotepad", "git status & notepad", "dir && notepad", "dir; notepad", "dir | notepad", "dir > a.txt",
    "echo $(notepad)", "echo (notepad)", "echo `notepad`", "echo {notepad}", "git status \u201d; notepad",
    # git options that run a program or write a file
    "git -c core.pager=calc log", "git log --output=a.txt", "git diff --ext-diff", "git -C /x status", "git",
    "git fetch", "git checkout main",
    "",
])
def test_everything_else_is_asked_every_time(c):
    assert _cmd(c) is None


@pytest.mark.parametrize("c, what", [
    ("Get-Process | Sort-Object CPU -Descending | Select-Object -First 5 Name, CPU", "get-process"),
    ("Get-Process | Where-Object {$_.CPU -gt 10}", "get-process"),
    ("Get-Process | Sort WS -Desc | Select -First 10 Name, @{n='MB'; e={[math]::Round($_.WS / 1MB, 1)}} | ft", "get-process"),
    ("gci C:\\Users\\me\\Downloads | ? Length", None),
    ("Get-ChildItem *.pdf | Where-Object { $_.LastWriteTime -gt (Get-Date).AddDays(-7) -and $_.Length -lt 2MB }", "get-childitem"),
    ("Get-Service | Where-Object {$_.Status -eq 'Running'} | Measure-Object", "get-service"),
    ("cat notes.md | head -20", "cat"), ("grep -n todo a.txt | sort | wc -l", "grep"), ("rg todo src", "rg"), ("ps aux | grep python", "ps"),
    ("dir | findstr pdf", "dir"), ("findstr /s budget *.txt", "findstr"), ("cat a.md | Select-String budget", "cat"), ("find . -name '*.py'", "find"),
    ("cat *.md", "cat"), ("cat docs/*.md", "cat"), ('Get-Content "C:/Users/me/My Documents/*.txt"', "get-content"),
    ("Select-String -Path notes/*.md -Pattern budget", "select-string"), ("grep -n 'to.*do' a.txt", "grep"), ("ls *.json", "ls"),
    ('dir | find "pdf"', "dir"), ("Get-Process chrome*", "get-process"), ("wc -l src/*", "wc"), ("find . -name '*.json'", "find"),
    ("nvidia-smi", "nvidia-smi"), ("nvidia-smi --query-gpu=memory.used,temperature.gpu --format=csv", "nvidia-smi"),
    ("Get-CimInstance Win32_OperatingSystem -Property Caption", "get-ciminstance"),
    ("python --version", approvals.VERSION), ("node.exe --version", approvals.VERSION)])
def test_looking_and_cutting_it_down_is_remembered(c, what):
    assert _cmd(c) == (what and f"cmd:{what}")


@pytest.mark.parametrize("c", [
    # what comes after the | would do something
    "Get-Process | Stop-Process", "Get-ChildItem | Remove-Item", "dir | Out-File a.txt", "ls | tee a.txt", "ls | xargs rm",
    "ls | sh", "Get-Process | ForEach-Object { $_.Kill() }", "cat a.txt | python", "ls | git add", "ls |", "| ls", "ls || notepad",
    # calling something from inside the brackets
    "Get-Process | Where-Object {$_.Kill()}", "Get-Process | Where-Object {$_.Kill ()}", "Get-Process | Where-Object {notepad}",
    "Get-Process | Where-Object {$_.CPU -gt $(notepad)}", "Get-Process | Where-Object {& notepad}",
    "Get-Process | Select-Object @{n='a'; e={notepad}}", "Get-Process | Select-Object @{n='a'; e={$_.WS}; x={notepad}}",
    "Get-Process | Where-Object {$_.CPU -gt 1; notepad}", "Get-Process | Where-Object {[io.file]::Delete('a')}",
    "Get-Process | Where-Object {$_.Name -eq \"$(notepad)\"}", "Get-Process | Sort-Object {$_.CPU} ; notepad",
    "ls | where {(Get-Date).AddDays(notepad)}", "ls | where {[math]::Round(notepad)}",
    # these can write, run or change something when told to
    "find . -exec notepad {} +", "find . -name x -fprint a.txt", "rg --pre notepad x", "sort a.txt -o b.txt", "sort -uo b.txt a.txt",
    "sort --output=b.txt a.txt", "sort a.txt /o b.txt", "sort --compress-program=notepad a.txt", "date -s tomorrow",
    "date 01-01-2020", "nvidia-smi -pl 100", "nvidia-smi --gpu-reset", "nvidia-smi -i 0 -r", "ls | sort -o b.txt", "ls | uniq a b.txt",
    # the insides of a whole folder, or the environment, can hold keys
    "grep -rn key .", "grep -Rn key state", "grep --recursive key .", "rg -uu key .", "rg --hidden key", "rg --no-ignore key", "rg key -g '*'", "rg -lg '*' key", "rg --glob '*' key", "rg --iglob=* key", "rg key state",
    "findstr /s token *.json", "findstr /si token *", "Get-ChildItem -Recurse | Select-String key", "ls | sls key", "diff -r state x",
    "ps e", "ps auxe", "ps aux e", "Get-CimInstance Win32_Environment", "Get-CimInstance -Query 'select * from Win32_Environment'",
    "Get-Process | Select-Object -ExpandProperty StartInfo", "Get-Process | Where-Object {$_.StartInfo}",
    # a name that could be any file, Chronos's own keys too
    "cat st*/f*.json", "cat ./s*/*.json", "cat */*.json", "cat *", "cat ~/.s*/id_*", "type s*\\f*.json", "Get-Content */*.json", "gc *",
    'Get-Content "*.json"', "Get-Content -Path a.txt,s*/f*.json", "Select-String token */*.json", "grep token *", "grep token */*",
    "grep KEY .e*", "grep KEY .*", "sort s*/*.json", "head -5 s?ate/f?ce.json", "cat [s]tate/[f]ace.json", "diff a.txt s*/face.json",
    "ls | grep token s*/f*.json", 'find "token" s*\\f*.json', 'find /i "token" face.json', "git diff --no-index a.txt b.txt",
    "cat s*/f.txt", "rg token s*/f*.json",
    "tail -f log.txt", "python --version | python", "python --version; notepad", "python x.py --version"])
def test_what_only_seems_to_look_is_asked_every_time(c):
    assert _cmd(c) is None


def test_broad_approvals_from_before_are_dropped(tmp_path):
    s = approvals.Approvals(tmp_path / "a.json")
    for k in ("cmd:python", "cmd:git", "cmd:powershell", "tool:mcp__chronos__window",
              "read:claude_ai_Gmail", "cmd:git status", "open:spotify", "edit:c:\\notes"):
        s.add(k)
    assert s.tidy() == 4 and s.tidy() == 0
    s.add("cmd:" + approvals.VERSION)
    assert s.tidy() == 0 and approvals.describe("cmd:" + approvals.VERSION) == "running version checks"
    s.drop("cmd:" + approvals.VERSION)
    assert set(s.all()) == {"read:claude_ai_Gmail", "cmd:git status", "open:spotify", "edit:c:\\notes"}


def test_what_counts_as_the_same_thing(tmp_path):
    m = risk.MEDIUM
    gmail = "mcp__claude_ai_Gmail__search_threads"
    assert approvals.kind(gmail, {}, R(m, risk.ACCOUNT_READ)) == "read:claude_ai_Gmail"
    assert approvals.kind("Bash", {"command": "git status"}, R(m)) == "cmd:git status"
    assert approvals.kind("Bash", {"command": "git add . && git push"}, R(m)) is None
    assert approvals.kind("mcp__chronos__open_app", {"name": "Spotify"}, R(m)) == "open:spotify"
    assert approvals.kind("mcp__chronos__open", {"target": "https://www.youtube.com/watch?v=1"}, R(m)) \
        == "open:www.youtube.com"
    assert approvals.kind("Write", {"file_path": str(tmp_path / "a.txt")}, R(m)).startswith("edit:")
    # a window, a website: that one only
    assert approvals.kind("mcp__chronos__window", {"window": "Notepad", "action": "close"}, R(m)) == "close:notepad"
    assert approvals.kind("mcp__claude-in-chrome__navigate", {"url": "news.example/x"}, R(m)) == "browse:news.example"
    assert approvals.kind("WebFetch", {"url": "https://news.example/a?b=1"}, R(m)) == "web:news.example"
    # high and low risk are never remembered
    assert approvals.kind("Bash", {"command": "git push"}, R(risk.HIGH)) is None
    assert approvals.kind("Read", {}, R(risk.LOW)) is None


def test_the_store(tmp_path):
    s = approvals.Approvals(tmp_path / "a.json")
    assert not s.has("read:x") and not s.has(None)
    s.add("read:x", "read Gmail")
    s.add(None)
    assert s.has("read:x") and list(s.all()) == ["read:x"]
    assert approvals.Approvals(tmp_path / "a.json").has("read:x")     # survives a restart
    assert s.clear() == 1 and not s.has("read:x")


def test_a_yes_is_remembered_but_high_risk_is_always_asked(tmp_path, monkeypatch):
    from chronos import app as app_mod
    from chronos.config import load
    from test_flow import FakeEngine, until
    monkeypatch.setattr(app_mod, "STATE_DIR", tmp_path)
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    cfg = load()
    cfg.update(face_port=port, permission_mode="ask", vault_dir=str(tmp_path / "vault"))
    a = app_mod.Chronos(cfg, text_only=True, mute=True, open_browser=False)
    a.mouth.engine = FakeEngine()
    gmail = "mcp__claude_ai_Gmail__search_threads"
    assert risk.classify(gmail, {}, vault_dir=cfg["vault_dir"]).reason == risk.ACCOUNT_READ

    async def go():
        a.loop = asyncio.get_running_loop()
        task = asyncio.create_task(a._gate(gmail, {"query": "is:unread"}, None))
        await until(lambda: a.pending is not None)
        a._answer_pending("yes")
        assert (await task).behavior == "allow"
        # the next Gmail read goes ahead without asking, a Calendar read still asks
        assert (await a._gate("mcp__claude_ai_Gmail__get_thread", {"id": "1"}, None)).behavior == "allow"
        assert a.pending is None
        task = asyncio.create_task(a._gate("mcp__claude_ai_Google_Calendar__list_events", {}, None))
        await until(lambda: a.pending is not None)
        a._answer_pending(False)
        assert (await task).behavior == "deny"
        # high risk: asked again after a yes
        for _ in range(2):
            task = asyncio.create_task(a._gate("Bash", {"command": "git push"}, None))
            await until(lambda: a.pending is not None)
            a._answer_pending(True)
            assert (await task).behavior == "allow"
        assert not any(k.startswith("cmd:") for k in a.approvals.all())

    try:
        asyncio.run(go())
    finally:
        a.mouth.shutdown()
    ev = [e for e in activity.recent(20) if e["kind"] == "permission"]
    assert ("allowed", "remembered") in [(e["decision"], e["by"]) for e in ev]


def test_two_asks_at_once_become_one(tmp_path, monkeypatch):
    """Two emails read side by side: one question, and the yes covers both."""
    from chronos import app as app_mod
    from chronos.config import load
    from test_flow import FakeEngine, until
    monkeypatch.setattr(app_mod, "STATE_DIR", tmp_path)
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    cfg = load()
    cfg.update(face_port=port, permission_mode="ask", vault_dir=str(tmp_path / "vault"))
    a = app_mod.Chronos(cfg, text_only=True, mute=True, open_browser=False)
    a.mouth.engine = FakeEngine()

    async def go():
        a.loop = asyncio.get_running_loop()
        t1 = asyncio.create_task(a._gate("mcp__claude_ai_Gmail__get_message", {"id": "1"}, None))
        t2 = asyncio.create_task(a._gate("mcp__claude_ai_Gmail__get_message", {"id": "2"}, None))
        await until(lambda: a.pending is not None)
        assert a.pending["what"].startswith("read your Gmail")
        a._answer_pending(True)
        assert (await t1).behavior == "allow" and (await t2).behavior == "allow"

    try:
        asyncio.run(go())
    finally:
        a.mouth.shutdown()
    ev = [(e["decision"], e["by"]) for e in activity.recent(20) if e["kind"] == "permission"]
    assert ev[-2:] == [("approved", "click"), ("allowed", "remembered")]
