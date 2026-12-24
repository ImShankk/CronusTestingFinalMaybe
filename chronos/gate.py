"""The spoken permission gate: how Chronos describes what it wants out loud,
and what counts as a yes. How risky each call is lives in risk.py.

The model is not the security boundary; this file and risk.py are.
Read-only tools don't reach the gate (they're pre-allowed) unless they'd look
at something private or open an unfamiliar web address. Notes in the memory
vault are written silently, because remembering is Chronos's job.
Everything else is asked, and only an exact yes approves; high-risk calls
are asked even after "stop asking for permission".
"""
from __future__ import annotations

import os
import re
from urllib.parse import urlparse, urlsplit

from chronos import risk as risk_mod
from chronos.speech import normalize

# Pre-approved: looking, searching, reading the web, planning, and Chronos's
# own tools. Nothing here changes anything on the machine.
READ_ONLY = risk_mod.READ_ONLY

# Exact matches only. Prefixes turn "yesterday" and "yes or no" into consent.
YES = {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "go ahead", "do it",
       "go for it", "yes please", "yes go ahead", "approve", "approved",
       "allow", "allow it", "allowed", "granted", "permission granted",
       "you may", "confirmed", "affirmative", "proceed", "please do",
       "yes do it", "sounds good", "y"}
DETAILS = {"details", "detail", "what exactly", "show me", "tell me more",
           "more detail", "more details", "whats the command", "read it"}

_MEMORY_WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


def is_yes(text: str) -> bool:
    return _agrees(normalize(text))


def _agrees(words: str) -> bool:
    """One of the phrases above, or two in a row ("yeah, go ahead")."""
    first, _, rest = words.partition(" ")
    return words in YES or first in {"yes", "yeah", "yep", "yup", "sure", "ok", "okay"} and rest in YES


def wants_details(text: str) -> bool:
    return normalize(text) in DETAILS


# An always-on microphone hears the whole room, so "okay" said to someone else
# must not approve anything. There, only words that are plainly an answer count.
CLEAR_YES = {"yes", "yes please", "yes go ahead", "yes do it", "go ahead", "approve", "approved", "allow it",
             "permission granted", "confirmed", "proceed"}
CLEAR_NO = {"no", "nope", "no thanks", "no thank you", "dont", "dont do it", "dont do that", "deny", "denied", "cancel",
            "stop", "never mind", "nevermind", "leave it"}


def judge_overheard(text: str, tier: str, name: str = "Chronos") -> tuple[str, str]:
    """An answer from the always-on microphone: ("yes" | "no" | "details" |
    "unclear" | "ignore", the words meant for Chronos). A high-risk yes has to
    be addressed to Chronos by name ("Chronos, yes")."""
    from chronos.console import wake_split
    called, rest = wake_split(text)
    words = normalize(rest if called else text)
    own = normalize(name)
    if not called and words.endswith(" " + own):            # "yes, Chronos"
        called, words = True, words[:-len(own)].strip()
    elif not called and words.startswith(own + " "):        # a name of your own choosing
        called, words = True, words[len(own):].strip()
    if words in DETAILS:
        return "details", words
    if words in CLEAR_NO:
        return "no", words
    if called:
        # talking to Chronos: a plain yes, or anything else is an answer in words
        return ("yes", words) if _agrees(words) else ("no", rest or words) if words else ("ignore", "")
    if words in CLEAR_YES:
        return ("unclear", words) if tier == risk_mod.HIGH else ("yes", words)
    return ("unclear", words) if _agrees(words) else ("ignore", words)


# "No, leave it", "don't send that"; but not "don't forget the milk"
_REFUSAL = re.compile(r"(no|nope|nah)\b|(dont|do not)( (do|send|delete|open|run|use|change|touch|make|write|save|move"
                      r"|install|close|type|press|click))?( (it|that|this|them|anything))?$")


def plain_no(answer) -> bool:
    """No, and nothing else: not "no, use the other one"."""
    if isinstance(answer, bool):
        return not answer
    words = normalize(str(answer or ""))
    return words in CLEAR_NO or bool(re.fullmatch(r"(no|nope|nah)( thanks| thank you)?", words) or _REFUSAL.fullmatch(words))


def answer_to_task(text: str, tier: str, name: str = "Chronos", overheard: bool = False) -> tuple[str, str]:
    """A background task has asked something, and then you said this. It may be
    the answer, or you may be on to something else entirely: ("yes" | "no" |
    "details" | "unclear" | "other", the words meant for Chronos). Only
    something that sounds like an answer counts as one; "other" goes to the
    conversation, and the question waits."""
    from chronos.console import wake_split
    called, rest = wake_split(text)
    words = normalize(rest if called else text)
    if words in DETAILS:
        return "details", words
    if words in CLEAR_NO or (called or not overheard) and _REFUSAL.match(words):
        return "no", rest if called else text
    if _agrees(words):
        if overheard:
            verdict = judge_overheard(text, tier, name)[0]
            return (verdict if verdict in ("yes", "unclear") else "other"), words
        return "yes", words
    return "other", rest or text


def _inside(path: str, root: str) -> bool:
    if not path or not root:
        return False
    try:
        p = os.path.realpath(path)
        r = os.path.realpath(root)
        return os.path.commonpath([os.path.normcase(p), os.path.normcase(r)]) == os.path.normcase(r)
    except ValueError:   # different drives on Windows
        return False


def silent_allow(tool: str, tool_input: dict, vault_dir: str) -> bool:
    """Memory writes don't need a spoken yes."""
    if tool in _MEMORY_WRITE_TOOLS:
        path = (tool_input or {}).get("file_path") or (tool_input or {}).get("notebook_path") or ""
        return _inside(path, vault_dir)
    return False


def ask_line(what: str, r: "risk_mod.Risk", say: str = "") -> str:
    """The spoken question. High-risk asks say why they're high-risk, and
    `say` what to answer when only certain words will do."""
    if r.tier == risk_mod.HIGH:
        return f"Quick check, this one {r.reason}: I want to {what}. " + (f"Say \u201c{say}\u201d to allow it." if say
                                                                          else "Okay?")
    return f"Quick check: I want to {what}. Okay?"


def _name(path: str) -> str:
    return os.path.basename(str(path).rstrip("/\\")) or "a file"


def refusal(tool: str, tool_input: dict) -> str:
    """Why this call can't work, so you're never asked for a yes to something
    that would then fail (a word missing, a button that isn't there, a plan
    that's gone). "" if it can."""
    if not tool.startswith("mcp__chronos__"):
        return ""
    from chronos import controls, files, forget, howtos, tools
    name, ti = tool.split("__")[-1], tool_input or {}
    schema = next((t.input_schema for t in tools.ALL_TOOLS if t.name == name), None)
    if isinstance(schema, dict) and schema.get("type") == "object":
        import jsonschema                            # comes with the Agent SDK, which checks the same thing, but later
        wrong = next(jsonschema.Draft202012Validator(schema).iter_errors(ti), None)
        if wrong is not None:
            where = " ".join(str(p) for p in wrong.absolute_path)
            return (f"That call isn't put together right{f' ({where})' if where else ''}: {wrong.message[:300]}. Put it "
                    f"right and call it again.")
    checks = {"use_window": controls.check, "move_files": files.check, "undo_files": files.undo_check,
              "forget": forget.check, "put_back_forgotten": forget.back_check,
              "save_how_to": howtos.check,
              "read_calendar": lambda ti: "" if tools.HEADS.feeds() else tools.NO_CALENDARS}
    return checks[name](ti) if name in checks else ""


def describe(tool: str, tool_input: dict, after: bool = False) -> tuple[str, str]:
    """(what to SAY, the full literal detail for the face and the log).
    `after`: it has already been done."""
    ti = tool_input or {}
    if tool == "Bash" or tool == "PowerShell":
        cmd = str(ti.get("command", ""))
        desc = str(ti.get("description") or "").strip().rstrip(".")
        spoken = f"run a command to {desc[0].lower() + desc[1:]}" if desc else "run a command"
        return spoken, cmd
    if tool in ("Write",):
        return f"create {_name(ti.get('file_path', ''))}", str(ti.get("file_path", ""))
    if tool in ("Edit", "MultiEdit", "NotebookEdit"):
        p = ti.get("file_path") or ti.get("notebook_path") or ""
        return f"edit {_name(p)}", str(p)
    if tool == "mcp__chronos__watch_page" and ti.get("url"):
        host = urlsplit(str(ti["url"]) if "://" in str(ti["url"]) else "https://" + str(ti["url"])).hostname or "a page"
        return f"keep an eye on a page on {host.removeprefix('www.')}", str(ti["url"])
    if tool == "WebFetch":
        host = urlparse(str(ti.get("url", ""))).hostname or "a website"
        return f"open a page on {host}", str(ti.get("url", ""))
    if tool == "Read":
        return f"read {_name(ti.get('file_path', ''))}", str(ti.get("file_path", ""))
    if tool == "Grep":
        where = str(ti.get("path") or "")
        return (f"search inside {_name(where) if where else 'my own files'} for \u201c{_short(ti.get('pattern'), 40)}\u201d",
                f"{ti.get('pattern', '')} in {where} {ti.get('glob') or ''}".strip())
    if tool in ("Task", "Agent"):
        d = str(ti.get("description") or "a task")
        return f"send a helper agent to {d}", str(ti.get("prompt", ""))[:1500]
    if tool == "mcp__chronos__create_routine":
        return _routine_phrase(ti)
    if tool == "mcp__chronos__set_reminder":
        if ti.get("timer"):
            return f"set a timer for {_short(ti.get('when'), 30)}", repr(ti)[:1500]
        return f"set a reminder, \u201c{_short(ti.get('text'), 60)}\u201d", repr(ti)[:1500]
    if tool.startswith("mcp__chronos__"):
        said = _new_phrase(tool.split("__")[-1], ti, after) or _computer_phrase(tool.split("__")[-1], ti)
        if said:
            return said
    if tool.startswith("mcp__claude-in-chrome__"):
        return _browser_phrase(tool.split("__")[-1], ti), repr(ti)[:1500]
    if tool.startswith("mcp__"):
        parts = tool.split("__")
        server, name = (parts[1], parts[-1]) if len(parts) >= 3 else ("", tool)
        if server == "chronos":                                  # its own tools aren't an account of yours
            return name.replace("_", " "), repr(ti)[:1500]
        account = re.sub(r"^claude_ai_", "", server).replace("_", " ")
        if risk_mod.classify_mcp(tool, ti).reason == risk_mod.ACCOUNT_READ:
            return f"read your {account} ({name.replace('_', ' ')})", repr(ti)[:1500]
        return f"use {name.replace('_', ' ')} on your {account}", repr(ti)[:1500]
    return f"use the {tool} tool", repr(ti)[:1500]


_BASE_VERB = {v + ("es" if v.endswith(("ch", "sh", "ss", "x", "o")) else "s"): v for v in (
    "open", "click", "type", "send", "fill", "select", "press", "scroll", "enter", "submit", "close", "set",
    "check", "uncheck", "search", "go", "add", "remove", "upload", "download", "delete", "sign", "log", "post",
    "save", "move", "drag", "choose", "pick", "turn", "expand", "collapse", "paste", "write", "create", "start",
    "stop", "play", "pause", "accept", "decline", "confirm", "cancel", "navigate", "hover", "switch", "toggle",
    "focus", "clear", "dismiss", "zoom", "follow", "mark", "archive", "join", "book", "buy", "order", "pay")}
_BASE_VERB.update({"focuses": "focus", "copies": "copy", "replies": "reply", "applies": "apply"})


def _browser_phrase(name: str, ti: dict) -> str:
    """Claude in Chrome tools. Its click/type/form tools carry a few words
    saying what the action does; that's the clearest thing to ask about."""
    summary = _short(str(ti.get("action_summary") or "").rstrip("."), 70)
    if summary:
        first, _, rest = summary.partition(" ")
        base = _BASE_VERB.get(first.lower())
        if base:                                    # "Clicks the Send button" -> "click the Send button"
            return f"{base} {rest} in your browser".replace("  ", " ")
        return "do this in your browser: " + summary[0].lower() + summary[1:]
    if name == "navigate":
        url = str(ti.get("url") or "")
        host = urlparse(url if "://" in url else "https://" + url).hostname
        return f"open {host} in your browser" if host and "." in host else "go back or forward in your browser"
    phrases = {"tabs_create_mcp": "open a new tab in your browser", "tabs_close_mcp": "close a tab in your browser",
               "get_page_text": "read the page in your browser", "read_page": "read the page in your browser",
               "find": "look for something on the page in your browser",
               "javascript_tool": "run code on the page in your browser",
               "form_input": "fill in a form field in your browser",
               "file_upload": "upload a file to a website", "upload_image": "upload a picture to a website",
               "computer": "use the mouse or keyboard in your browser"}
    return phrases.get(name, "use your browser (" + name.replace("_", " ") + ")")


def _short(text: str, n: int = 50) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + "\u2026"


def _routine_phrase(ti: dict) -> tuple[str, str]:
    """Setting up a routine: say what, when, how it runs, and any standing
    permission it would carry, so the yes is an informed one."""
    from chronos import clock, routines
    from chronos.config import load
    template = str(ti.get("template") or "")
    name = _short(ti.get("name") or routines.TEMPLATES.get(template, ("a routine",))[0], 40)
    folder, pattern = str(ti.get("folder") or ""), str(ti.get("pattern") or "")
    try:
        repeat = routines.parse_recurrence(ti.get("repeat") or None)
    except routines.RecurrenceError:
        repeat = None
    if folder:
        trig = f"whenever a new {routines.describe_pattern(pattern)} lands in {_name(folder)}"
    else:
        try:
            tz = clock.zone(load().get("timezone"))
            now = clock.now(tz)
            at = clock.parse_when(str(ti.get("when") or ""), now)
            repeat = routines.pinned(repeat, at)
            at = routines.first_time(repeat, at, now)
            if not repeat:
                trig = clock.spoken_when(at, now)
            elif routines.by_the_clock(repeat) and not repeat.startswith("every:"):
                trig = f"{routines.describe_repeat(repeat)} at {clock.spoken_time(at)}"
            else:
                trig = f"{routines.describe_repeat(repeat)}, starting {clock.spoken_when(at, now)}"
        except ValueError:
            trig = "on a schedule"
    mode = "with you there" if ti.get("attended") else "on its own"
    grant = (", and it may read your connected accounts, like your calendar and email, without asking"
             if ti.get("read_accounts") else "")
    said = f"set up a routine, \u201c{name}\u201d, that runs {trig}, {mode}{grant}"
    what = routines.TEMPLATES[template][0] + " (standard)" if template in routines.TEMPLATES else ""
    detail = "\n".join(x for x in (
        f"Routine: {name}", f"Runs: {trig}, {mode}",
        "May read your connected accounts without asking" if ti.get("read_accounts") else
        "Can't do anything that needs your yes; it will ask you instead",
        f"Does: {what}" if what else "", str(ti.get("instruction") or "").strip()) if x)
    return said, detail[:1500]


def _new_phrase(name: str, ti: dict, after: bool) -> tuple[str, str] | None:
    """Tools whose question comes from what was read or planned, not from the
    model's own words for it."""
    from chronos import controls, files, forget, howtos, tools
    if name == "forget":
        return forget.phrase(ti, after)
    if name == "put_back_forgotten":
        return forget.back_phrase()
    if name == "update_chronos":
        from chronos import update
        way = update.in_the_way(update.record())
        return ("update myself now" + (", and put your own changes here on a branch" if way else ""),
                f"The newest version from GitHub, if it passed its tests. {way[:1].upper() + way[1:] + ': they are kept on a branch.' if way else ''}".strip())
    if name == "use_window":
        return controls.phrase(ti, after)
    if name == "move_files":
        return files.phrase(ti, after)
    if name == "undo_files":
        return files.undo_phrase(ti, after)
    if name == "read_window":
        win = _short(ti.get("window") or "", 40)
        return f"read what's in {win or 'the window in front'}", str(ti.get("window") or "the window in front")
    if name == "point_at":
        win = _short(ti.get("window") or "", 40) or "the window in front"
        return f"show you where to click in {win}, and read what comes up", str(ti.get("window") or "the window in front")
    if name == "read_calendar":
        return "read the calendars I watch for you", "What's coming up in the calendars added under Heads-ups"
    if name == "change_list":
        did = [f"{verb} {_short(', '.join(map(str, ti[k])) if isinstance(ti[k], list) else ti[k], 60)}" for k, verb in
               (("add", "add"), ("tick", "tick off"), ("untick", "untick"), ("remove", "take off"), ("rename", "rename it to"))
               if ti.get(k)] + [say for k, say in (("clear_ticked", "clear what's ticked"), ("delete", "delete it"),
                                                   ("put_back", "put it back")) if ti.get(k)]
        return f"{' and '.join(did) or 'open it'} on the list {_short(ti.get('list'), 40)}", repr(ti)[:1500]
    if name == "read_lists":
        return f"look at {_short(ti.get('list'), 40) + ' in ' if ti.get('list') else ''}your lists", str(ti.get("list") or "")
    if name == "quiet_time":
        return ("end quiet time" if ti.get("on") is False else "keep quiet until it's over"), repr(ti)[:300]
    if name == "save_how_to":
        return howtos.phrase(ti, tools.CFG.get("vault_dir") or "vault", after)
    if name == "back_up":
        return ("back up my memory" if ti.get("make") else "see how recent my backups are"), ""
    if name == "send_to_phone":
        return f"put {_name(ti.get('file') or '')} on your phone", str(ti.get("file") or "")
    if name == "find_files":
        return "look for files" + (f" called {_short(ti.get('words'), 40)}" if ti.get("words") else ""), repr(ti)[:300]
    if name in ("list_folder", "plan_files"):
        return f"look through {_name(ti.get('folder') or '')}", str(ti.get("folder") or "")
    return None


def _computer_phrase(name: str, ti: dict) -> tuple[str, str] | None:
    """What Chronos says when it asks to use its hands on the computer."""
    win = _short(ti.get("window") or "", 40)
    if name == "window":
        action = str(ti.get("action") or "focus")
        verb = {"focus": "bring {w} to the front", "minimize": "minimize {w}", "maximize": "maximize {w}",
                "restore": "restore {w}", "close": "close {w}", "left": "put {w} on the left half",
                "right": "put {w} on the right half"}.get(action, action + " {w}")
        return verb.format(w=win or "a window"), f"{action}: {ti.get('window', '')}"
    if name == "open_app":
        return f"open {_short(ti.get('name'), 40) or 'an app'}", str(ti.get("name", ""))
    if name == "open":
        target = str(ti.get("target") or "")
        host = urlparse(target).hostname if "://" in target else None
        if ti.get("reveal"):
            return f"show {_name(target)} in File Explorer", target
        if target.lower().startswith("mailto:"):
            return "start an email to " + _short(target[7:].split("?")[0], 40), target
        if target.lower().startswith("ms-settings:"):
            return "open a Settings page", target
        return (f"open {host}" if host else f"open {_name(target)}"), target
    if name == "look_at_screen":
        return (f"look at {win}" if win else "look at your screen"), (ti.get("window") or "the whole screen")
    if name == "type_text":
        text = str(ti.get("text") or "")
        words = len(text.split())
        said = f"type \u201c{_short(text, 60)}\u201d" if len(text) <= 60 else f"type {words} words"
        return f"{said} into {win or 'a window'}", text[:1500]
    if name == "press_keys":
        keys = str(ti.get("keys") or "").replace("+", " ")
        return f"press {_short(keys, 40)} in {win or 'a window'}", f"{ti.get('keys', '')} in {ti.get('window', '')}"
    if name == "click":
        tgt = _short(ti.get("target") or "something on screen", 60)
        how = "double-click" if ti.get("double") else ("right-click" if ti.get("button") == "right" else "click")
        return f"{how} {tgt}", f"{how} at ({ti.get('x')}, {ti.get('y')}) in the last picture: {ti.get('target', '')}"
    if name == "media":
        return f"use the media keys ({ti.get('action', '')})", repr(ti)
    return None
